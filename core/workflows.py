"""Automation Studio workflows – a saved graph of connected steps that really runs on the JARVIS backend.

Node types: ``action`` (any registry tool, through the normal risk policy and approvals – a dangerous step creates an approval request and the run
WAITS for the owner's decision, then continues), ``condition`` (compares values and follows the ``true`` or ``false`` connection), ``delay`` and
``notify``. Connections (edges) carry a label: "" = next, "true"/"false" for conditions, "error" = where to go when an action fails.
Step outputs are available to later steps as ``{steps.<node>.result}`` / ``{steps.<node>.ok}`` and the trigger context as ``{ctx.file}`` etc.
Runs are stored with a per-node trace; a run can be paused, resumed or stopped; a workflow never runs twice at once; runs that were live when JARVIS
stopped are marked interrupted. Triggers (daily / interval / metric / file / manual) reuse the Automation Studio trigger engine.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime

from core import automations as auto
from core.events import bus
from database.db import db
from security.auth import Principal

log = logging.getLogger("jarvis.workflows")
MAX_NODES = 30
MAX_EXEC = 60
MAX_DELAY = 300
NODE_TYPES = ("action", "condition", "delay", "notify")
OPS = ("==", "!=", ">", "<", ">=", "<=", "contains", "truthy")
_running: dict[int, int] = {}          # workflow id -> run id
_lock = threading.RLock()


class WorkflowError(ValueError):
    pass


# ------------------------------------------------------------------ validation / storage
def validate_graph(graph: dict) -> dict:
    reg = auto._registry()
    if not isinstance(graph, dict):
        raise WorkflowError("The workflow needs a graph")
    nodes, edges = graph.get("nodes") or [], graph.get("edges") or []
    if not nodes:
        raise WorkflowError("Add at least one step")
    if len(nodes) > MAX_NODES:
        raise WorkflowError(f"At most {MAX_NODES} steps")
    ids, outn = set(), []
    for n in nodes:
        nid, typ = str(n.get("id") or ""), n.get("type")
        if not re.fullmatch(r"[A-Za-z0-9_\-]{1,20}", nid) or nid in ids:
            raise WorkflowError(f"Step id '{nid}' is missing or duplicated")
        if typ not in NODE_TYPES:
            raise WorkflowError(f"Step {nid}: type must be one of {', '.join(NODE_TYPES)}")
        p = dict(n.get("params") or {})
        if typ == "action":
            tool = p.get("tool")
            if tool not in reg.tools:
                raise WorkflowError(f"Step {nid}: unknown tool '{tool}'")
            if tool.startswith(auto.BLOCKED_TOOLS_PREFIX) or tool in auto.BLOCKED_TOOLS:
                raise WorkflowError(f"Step {nid}: '{tool}' can't be used inside a workflow")
            if not isinstance(p.get("args") or {}, dict):
                raise WorkflowError(f"Step {nid}: arguments must be an object")
            p["args"] = p.get("args") or {}
            missing = [r for r in reg.tools[tool].parameters.get("required", []) if r not in p["args"]]
            if missing:
                raise WorkflowError(f"Step {nid} ({tool}): missing {', '.join(missing)}")
            p["on_error"] = p.get("on_error") if p.get("on_error") in ("stop", "continue", "retry") else "stop"
            p["retries"] = max(0, min(3, int(p.get("retries") or 0)))
        elif typ == "condition":
            if p.get("op") not in OPS:
                raise WorkflowError(f"Step {nid}: condition operator must be one of {', '.join(OPS)}")
            p["left"], p["right"] = str(p.get("left", ""))[:300], str(p.get("right", ""))[:300]
        elif typ == "delay":
            p["seconds"] = max(1, min(MAX_DELAY, int(p.get("seconds") or 1)))
        else:
            p["message"] = str(p.get("message") or "")[:500]
            if not p["message"]:
                raise WorkflowError(f"Step {nid}: write the notification message")
        ids.add(nid)
        outn.append({"id": nid, "type": typ, "x": float(n.get("x") or 0), "y": float(n.get("y") or 0), "label": str(n.get("label") or "")[:40], "params": p})
    oute, seen = [], set()
    for e in edges:
        a, b, lab = str(e.get("from")), str(e.get("to")), str(e.get("label") or "")
        if a not in ids or b not in ids:
            raise WorkflowError(f"A connection points at a step that doesn't exist ({a} → {b})")
        if lab not in ("", "true", "false", "error"):
            raise WorkflowError("Connection label must be empty, true, false or error")
        if (a, lab) in seen:
            raise WorkflowError(f"Step {a} has two '{lab or 'next'}' connections")
        seen.add((a, lab))
        oute.append({"from": a, "to": b, "label": lab})
    kinds = {n["id"]: n["type"] for n in outn}
    for e in oute:
        if e["label"] in ("true", "false") and kinds[e["from"]] != "condition":
            raise WorkflowError(f"Only condition steps can have true/false connections ({e['from']})")
    entries = [n["id"] for n in outn if n["id"] not in {e["to"] for e in oute}]
    if len(entries) != 1:
        raise WorkflowError("The workflow needs exactly one starting step (a step nothing connects into)" + (f"; found {entries}" if entries else " – there is a loop with no start"))
    return {"nodes": outn, "edges": oute}


def _row(r: dict) -> dict:
    r = dict(r)
    r["graph"] = json.loads(r["graph"])
    r["trigger"] = json.loads(r.pop("trig"))
    r["state"] = json.loads(r["state"] or "{}")
    r["enabled"] = bool(r["enabled"])
    r["describe"] = auto.describe(r["trigger"])
    r["running_run"] = _running.get(r["id"])
    return r


def get(wid: int) -> dict:
    r = db.one("SELECT * FROM workflows WHERE id=?", (int(wid),))
    if not r:
        raise WorkflowError(f"No workflow #{wid}")
    return _row(r)


def list_all() -> list[dict]:
    return [_row(r) for r in db.query("SELECT * FROM workflows ORDER BY id")]


def risks(graph: dict) -> list[dict]:
    steps = [{"tool": n["params"]["tool"], "args": n["params"]["args"]} for n in graph["nodes"] if n["type"] == "action"]
    return [{**r, "node": n["id"]} for r, n in zip(auto.step_risks(steps), [n for n in graph["nodes"] if n["type"] == "action"])]


def save(name: str, graph: dict, trigger: dict | None = None, description: str = "", wid: int | None = None, via: str = "desktop") -> dict:
    name = (name or "").strip()[:80]
    if not name:
        raise WorkflowError("Give the workflow a name")
    g, t = validate_graph(graph), auto.validate_trigger(trigger or {"type": "manual"})
    now = time.time()
    via = "desktop" if via in ("desktop", "system") else "remote"
    if wid:
        get(wid)
        db.update("workflows", int(wid), name=name, description=description[:500], graph=json.dumps(g), trig=json.dumps(t), state=json.dumps(auto._initial_state(t)), updated_at=now,
                  **({"created_via": "remote"} if via == "remote" else {}))
    else:
        wid = db.insert("workflows", name=name, description=description[:500], graph=json.dumps(g), trig=json.dumps(t), enabled=1, created_via=via,
                        state=json.dumps(auto._initial_state(t)), created_at=now, updated_at=now)
    return {**get(wid), "risks": risks(g)}


def set_enabled(wid: int, on: bool) -> dict:
    get(wid)
    db.update("workflows", int(wid), enabled=int(bool(on)), updated_at=time.time())
    return get(wid)


def delete(wid: int) -> dict:
    w = get(wid)
    if _running.get(int(wid)):
        raise WorkflowError("Stop the running workflow first")
    db.execute("DELETE FROM workflow_runs WHERE workflow_id=?", (int(wid),))
    db.execute("DELETE FROM workflows WHERE id=?", (int(wid),))
    return {"deleted": wid, "name": w["name"]}


def runs(wid: int | None = None, limit: int = 50) -> list[dict]:
    q = "SELECT r.*, w.name FROM workflow_runs r LEFT JOIN workflows w ON w.id=r.workflow_id"
    rows = db.query(q + (" WHERE r.workflow_id=?" if wid else "") + " ORDER BY r.id DESC LIMIT ?", ((int(wid), int(limit)) if wid else (int(limit),)))
    for r in rows:
        r["trace"] = json.loads(r["trace"] or "[]")
    return rows


def get_run(rid: int) -> dict:
    r = db.one("SELECT r.*, w.name FROM workflow_runs r LEFT JOIN workflows w ON w.id=r.workflow_id WHERE r.id=?", (int(rid),))
    if not r:
        raise WorkflowError(f"No run #{rid}")
    r["trace"] = json.loads(r["trace"] or "[]")
    return r


# ------------------------------------------------------------------ templating / conditions
def _resolve(path: str, ctx: dict):
    cur = ctx
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def fill(v, ctx: dict):
    if isinstance(v, str):
        def sub(m):
            r = _resolve(m.group(1), ctx)
            return m.group(0) if r is None else (r if isinstance(r, str) else json.dumps(r, default=str))
        return re.sub(r"\{((?:ctx|steps)(?:\.[A-Za-z0-9_\-]+)+)\}", sub, v)
    if isinstance(v, dict):
        return {k: fill(x, ctx) for k, x in v.items()}
    if isinstance(v, list):
        return [fill(x, ctx) for x in v]
    return v


def _num(x):
    try:
        return float(str(x).strip().rstrip("%"))
    except ValueError:
        return None


def evaluate(p: dict, ctx: dict) -> bool:
    left, right, op = fill(p["left"], ctx), fill(p["right"], ctx), p["op"]
    if op == "truthy":
        return str(left).strip().lower() not in ("", "0", "false", "none", "null", "no")
    if op == "contains":
        return str(right).lower() in str(left).lower()
    a, b = _num(left), _num(right)
    if a is not None and b is not None:
        return {"==": a == b, "!=": a != b, ">": a > b, "<": a < b, ">=": a >= b, "<=": a <= b}[op]
    if op in ("==", "!="):
        return (str(left) == str(right)) == (op == "==")
    raise WorkflowError(f"Can't compare '{left}' {op} '{right}' (not numbers)")


# ------------------------------------------------------------------ running
def start(wid: int, ctx: dict | None = None, reason: str = "run by hand", via: str = "desktop") -> dict:
    w = get(wid)
    with _lock:
        if wid in _running:
            return {"workflow": wid, "status": "skipped", "note": "Already running", "run": _running[wid]}
        rid = db.insert("workflow_runs", workflow_id=int(wid), status="running", reason=reason[:200], trace="[]", ctx=json.dumps(ctx or {}), started_at=time.time())
        _running[wid] = rid
    threading.Thread(target=_execute, args=(wid, rid, w, ctx or {}, via), daemon=True, name=f"workflow-{wid}").start()
    return {"workflow": wid, "run": rid, "status": "running"}


def _set(rid: int, **f) -> None:
    db.update("workflow_runs", int(rid), **f)


def _flags(rid: int) -> tuple[bool, bool]:
    r = db.one("SELECT cancel, paused FROM workflow_runs WHERE id=?", (int(rid),))
    return bool(r and r["cancel"]), bool(r and r["paused"])


def _checkpoint(rid: int) -> bool:
    """True to stop. Blocks while the run is paused."""
    while True:
        cancel, paused = _flags(rid)
        if cancel:
            return True
        if not paused:
            return False
        _set(rid, status="paused")
        time.sleep(0.5)


def _run_action(p: dict, ctx: dict, principal: Principal, rid: int) -> dict:
    reg = auto._registry()
    args = fill(p["args"], ctx)
    attempts = 1 + (p["retries"] if p["on_error"] == "retry" else 0)
    last: dict = {}
    for i in range(attempts):
        r = reg.execute(p["tool"], args, principal)
        if r.get("pending_approval"):
            aid = r["approval_id"]
            _set(rid, status=f"waiting for approval #{aid}")
            while True:                                               # the run waits for the owner's decision, then continues
                if _flags(rid)[0]:
                    return {"ok": False, "error": f"stopped while waiting for approval #{aid}", "approval_id": aid}
                ap = reg.get_approval(aid)
                if ap["status"] != "pending":
                    break
                time.sleep(1.5)
            _set(rid, status="running")
            res = json.loads(ap["result"] or "{}") if ap.get("result") else {}
            if ap["status"] == "completed":
                return {"ok": True, "result": res.get("result"), "approval_id": aid}
            return {"ok": False, "error": "rejected by the owner" if ap["status"] == "rejected" else (res.get("error") or "the approved action failed"), "approval_id": aid}
        last = {"ok": bool(r.get("ok")), "result": r.get("result"), "error": r.get("error") or r.get("message")}
        if last["ok"]:
            return last
        if i + 1 < attempts:
            time.sleep(1 + i)
    return last


def _execute(wid: int, rid: int, w: dict, ctx0: dict, via: str) -> None:
    g = w["graph"]
    nodes = {n["id"]: n for n in g["nodes"]}
    out = {}
    for e in g["edges"]:
        out[(e["from"], e["label"])] = e["to"]
    entry = next(n["id"] for n in g["nodes"] if n["id"] not in {e["to"] for e in g["edges"]})
    ctx = {"ctx": {**ctx0, "time": datetime.now().strftime("%H:%M"), "date": datetime.now().strftime("%Y-%m-%d")}, "steps": {}}
    ctx["ctx"].setdefault("value", "?"); ctx["ctx"].setdefault("file", "(none)"); ctx["ctx"].setdefault("name", "(none)")
    principal = Principal(username=f"workflow #{wid}", client=w["created_via"])
    trace, status, error, cur = [], "ok", None, entry
    try:
        for _ in range(MAX_EXEC):
            if _checkpoint(rid):
                status = "stopped"
                break
            n = nodes[cur]
            t0 = time.time()
            _set(rid, current_node=cur)
            ent = {"node": cur, "type": n["type"], "label": n["label"] or n["params"].get("tool") or n["type"], "started": t0}
            nxt = None
            try:
                if n["type"] == "action":
                    r = _run_action(n["params"], ctx, principal, rid)
                    ctx["steps"][cur] = {"ok": r["ok"], "result": r.get("result"), "error": r.get("error")}
                    ent.update(ok=r["ok"], detail=json.dumps(r.get("result") if r["ok"] else r.get("error"), default=str)[:500], approval_id=r.get("approval_id"))
                    if r["ok"]:
                        nxt = out.get((cur, ""))
                    elif (cur, "error") in out:
                        nxt = out[(cur, "error")]
                    elif n["params"]["on_error"] == "continue":
                        nxt = out.get((cur, ""))
                    else:
                        status, error = "failed", f"step {cur} ({n['params']['tool']}) failed: {r.get('error')}"
                elif n["type"] == "condition":
                    res = evaluate(n["params"], ctx)
                    ctx["steps"][cur] = {"ok": True, "result": res}
                    ent.update(ok=True, detail=f"{fill(n['params']['left'], ctx)} {n['params']['op']} {fill(n['params']['right'], ctx)} → {res}")
                    nxt = out.get((cur, "true" if res else "false"))
                elif n["type"] == "delay":
                    secs = n["params"]["seconds"]
                    ent.update(ok=True, detail=f"waited {secs}s")
                    end = time.time() + secs
                    while time.time() < end and not _flags(rid)[0]:
                        time.sleep(min(0.5, max(0.01, end - time.time())))
                    ctx["steps"][cur] = {"ok": True, "result": secs}
                    nxt = out.get((cur, ""))
                else:
                    from backend.services.notifications import notify
                    msg = fill(n["params"]["message"], ctx)
                    notify(f"Workflow: {w['name']}", msg, "info", "workflow")
                    ctx["steps"][cur] = {"ok": True, "result": msg}
                    ent.update(ok=True, detail=msg[:300])
                    nxt = out.get((cur, ""))
            except Exception as exc:
                ent.update(ok=False, detail=f"{type(exc).__name__}: {str(exc)[:300]}")
                status, error = "failed", f"step {cur}: {type(exc).__name__}: {str(exc)[:300]}"
            ent["ms"] = int((time.time() - t0) * 1000)
            trace.append(ent)
            _set(rid, trace=json.dumps(trace, default=str))
            if status != "ok" or nxt is None:
                break
            cur = nxt
        else:
            status, error = "failed", f"stopped after {MAX_EXEC} steps (a loop?)"
    except Exception as exc:
        log.exception("workflow %s crashed", wid)
        status, error = "failed", f"{type(exc).__name__}: {str(exc)[:300]}"
    finally:
        _set(rid, status=status, error=error, finished_at=time.time(), current_node=None, trace=json.dumps(trace, default=str))
        db.update("workflows", int(wid), last_run=time.time(), last_status=status, run_count=w["run_count"] + 1)
        with _lock:
            _running.pop(wid, None)
        bus.publish("workflow.run", {"workflow": wid, "run": rid, "status": status})
        if status == "failed":
            try:
                from backend.services.notifications import notify
                notify(f"Workflow '{w['name']}' failed", error or "", "warning", "workflow")
            except Exception:
                pass


def control(rid: int, action: str) -> dict:
    r = get_run(rid)
    if r["finished_at"]:
        raise WorkflowError(f"Run #{rid} already finished ({r['status']})")
    if action == "stop":
        db.update("workflow_runs", int(rid), cancel=1)
    elif action == "pause":
        db.update("workflow_runs", int(rid), paused=1)
    elif action == "resume":
        db.update("workflow_runs", int(rid), paused=0, status="running")
    else:
        raise WorkflowError("action must be stop, pause or resume")
    return get_run(rid)


def recover() -> int:
    n = 0
    for r in db.query("SELECT id, workflow_id FROM workflow_runs WHERE finished_at IS NULL"):
        db.update("workflow_runs", r["id"], status="interrupted", error="JARVIS restarted while this run was active", finished_at=time.time())
        n += 1
    return n


def tick(now: float | None = None) -> int:
    """Scheduler hook: start every enabled workflow whose trigger has fired."""
    started = 0
    for w in list_all():
        if not w["enabled"] or w["trigger"]["type"] == "manual" or w["id"] in _running:
            continue
        a = {"trigger": w["trigger"], "state": w["state"], "created_at": w["created_at"]}
        try:
            fires = auto.due(a, now)
        except Exception as exc:
            log.warning("workflow %s trigger check failed: %s", w["id"], exc)
            continue
        db.update("workflows", w["id"], state=json.dumps(a["state"]))
        for ctx in fires[:1]:
            start(w["id"], ctx, ctx.get("reason", "trigger"), w["created_via"])
            started += 1
    return started
