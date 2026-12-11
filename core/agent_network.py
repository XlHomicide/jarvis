"""AI Agent Network – six specialist roles working through ONE persistent shared task system.

Roles (each with its own responsibility, system prompt and tool permissions, built on the registry's existing agents/tools):
main, coding, research, cyber, sysadmin, automation. A task is a row in ``agent_tasks``; tasks can depend on other tasks (their results are passed
to the dependant as context), agents talk to each other through ``agent_messages`` and by creating sub-tasks for another role. JARVIS (the main
agent) can plan a goal into role-assigned tasks and combine the results. Every model call goes through the existing provider configuration
(``providers.agent_selection``), every tool call through ``registry.execute`` – so risk policy and approvals are unchanged.

Nothing here is simulated: a task is "running" only while a worker thread is really inside the model/tool loop.
Reliability: de-duplication of active identical tasks, one running task per role, cooperative cancel, interrupted tasks are marked on start-up.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from core.events import bus
from database.db import db
from security.auth import Principal

log = logging.getLogger("jarvis.agent_network")

MAX_ROUNDS = 6
MAX_DEPTH = 2
ACTIVE = ("queued", "running")
ROLES: dict[str, dict] = {
    "main": {"name": "Main JARVIS Agent", "icon": "◎", "registry": ["personal", "interface"], "primary": "personal",
             "does": "Plans work, delegates to specialists, remembers context and combines results into one answer.",
             "prompt": "You are the Main JARVIS Agent: the coordinator. You plan, remember and decide who should do what."},
    "coding": {"name": "Coding Agent", "icon": "⌨", "registry": ["developer", "aidev", "files", "repos"], "primary": "developer",
               "does": "Reads, writes and reviews code, analyses projects, manages files and repositories.",
               "prompt": "You are the Coding Agent of JARVIS: a careful senior engineer. Inspect before changing anything and report exactly what you changed."},
    "research": {"name": "Research Agent", "icon": "❖", "registry": ["research", "market"], "primary": "research",
                 "does": "Researches topics, gathers sourced findings, analyses data and market information.",
                 "prompt": "You are the Research Agent of JARVIS. Find facts, cite where they came from and say clearly what you could not verify."},
    "cyber": {"name": "Cybersecurity Agent", "icon": "⚔", "registry": ["cyber", "osint", "forensics", "threat", "security"], "primary": "security",
              "does": "Authorised security assessment, threat intelligence, forensics and hardening advice.",
              "prompt": "You are the Cybersecurity Agent of JARVIS. Work only on systems the owner has authorised, prefer read-only checks, and report findings with evidence."},
    "sysadmin": {"name": "System Administration Agent", "icon": "⌁", "registry": ["system", "network", "vpn", "database"], "primary": "system",
                 "does": "Monitors and maintains this machine: processes, services, network, VPN and databases.",
                 "prompt": "You are the System Administration Agent of JARVIS. Diagnose before acting, prefer reversible actions and explain any change."},
    "automation": {"name": "Automation Agent", "icon": "⟲", "registry": ["automation"], "primary": "automation",
                   "does": "Designs, inspects and manages automations and scheduled work.",
                   "prompt": "You are the Automation Agent of JARVIS. Build reliable, minimal automations and explain their triggers and risks."},
}
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="agent-net")
_lock = threading.RLock()
_cancel: dict[int, threading.Event] = {}
_running_role: dict[str, int] = {}      # role -> task id


class AgentNetError(ValueError):
    pass


# ------------------------------------------------------------------ helpers
def _registry():
    from core.orchestration.registry import registry
    return registry


def role_tools(role: str) -> list[str]:
    reg = _registry()
    names: list[str] = []
    for a in ROLES[role]["registry"]:
        if a in reg.agents:
            names += [t for t in reg.agents[a].tools if t in reg.tools]
    return sorted(set(names))


def log_line(task_id: int, message: str, level: str = "info") -> None:
    db.insert("op_logs", kind="agent", ref=int(task_id), level=level, message=str(message)[:2000], ts=time.time())


def _row(r: dict) -> dict:
    r = dict(r)
    for k in ("depends_on", "actions"):
        r[k] = json.loads(r[k]) if r.get(k) else []
    return r


def get(tid: int) -> dict:
    r = db.one("SELECT * FROM agent_tasks WHERE id=?", (int(tid),))
    if not r:
        raise AgentNetError(f"No task #{tid}")
    return _row(r)


def list_tasks(status: str | None = None, limit: int = 100) -> list[dict]:
    if status:
        rows = db.query("SELECT * FROM agent_tasks WHERE status=? ORDER BY id DESC LIMIT ?", (status, int(limit)))
    else:
        rows = db.query("SELECT * FROM agent_tasks ORDER BY id DESC LIMIT ?", (int(limit),))
    return [_row(r) for r in rows]


def logs(tid: int, limit: int = 200) -> list[dict]:
    return db.query("SELECT id, level, message, ts FROM op_logs WHERE kind='agent' AND ref=? ORDER BY id LIMIT ?", (int(tid), int(limit)))


def messages(limit: int = 100, task_id: int | None = None) -> list[dict]:
    if task_id:
        return db.query("SELECT * FROM agent_messages WHERE task_id=? ORDER BY id DESC LIMIT ?", (int(task_id), int(limit)))
    return db.query("SELECT * FROM agent_messages ORDER BY id DESC LIMIT ?", (int(limit),))


def _emit(tid: int) -> None:
    try:
        t = get(tid)
        bus.publish("agent.task", {"id": tid, "role": t["role"], "status": t["status"], "title": t["title"]})
    except Exception:
        pass


# ------------------------------------------------------------------ creating tasks
def create(instruction: str, role: str = "main", title: str | None = None, depends_on: list[int] | None = None, parent_id: int | None = None,
           project_id: int | None = None, created_by: str = "owner", created_via: str = "desktop", kind: str = "task", depth: int = 0) -> dict:
    instruction = (instruction or "").strip()
    if not instruction:
        raise AgentNetError("Give the task an instruction")
    if role not in ROLES:
        raise AgentNetError(f"Unknown role '{role}'. Roles: {', '.join(ROLES)}")
    deps = [int(d) for d in (depends_on or [])]
    for d in deps:
        get(d)
    key = hashlib.sha1(f"{role}|{kind}|{instruction}|{parent_id}".encode()).hexdigest()[:16]
    with _lock:
        dup = db.one("SELECT id FROM agent_tasks WHERE dedupe_key=? AND status IN ('queued','running')", (key,))
        if dup:
            return {**get(dup["id"]), "duplicate": True}
        tid = db.insert("agent_tasks", kind=kind, title=(title or instruction)[:100], instruction=instruction[:6000], role=role, status="queued",
                        depends_on=json.dumps(deps), parent_id=parent_id, project_id=project_id, created_by=created_by,
                        created_via="desktop" if created_via in ("desktop", "system") else "remote", dedupe_key=key, depth=depth, created_at=time.time())
    log_line(tid, f"queued for {ROLES[role]['name']}" + (f", waiting for tasks {deps}" if deps else ""))
    _emit(tid)
    pump()
    return {**get(tid), "duplicate": False}


def post_message(from_role: str, to_role: str, content: str, task_id: int | None = None) -> dict:
    if to_role not in ROLES and to_role != "owner":
        raise AgentNetError(f"Unknown recipient '{to_role}'")
    mid = db.insert("agent_messages", task_id=task_id, from_role=from_role, to_role=to_role, content=str(content)[:3000], delivered=0, created_at=time.time())
    bus.publish("agent.message", {"id": mid, "from": from_role, "to": to_role})
    return {"id": mid}


# ------------------------------------------------------------------ scheduling
def pump() -> None:
    """Start every queued task whose dependencies are finished and whose role is free."""
    with _lock:
        for t in [_row(r) for r in db.query("SELECT * FROM agent_tasks WHERE status='queued' ORDER BY id")]:
            deps = [get(d) for d in t["depends_on"]]
            if any(d["status"] in ("failed", "cancelled", "interrupted") for d in deps):
                bad = next(d for d in deps if d["status"] in ("failed", "cancelled", "interrupted"))
                db.update("agent_tasks", t["id"], status="failed", error=f"Dependency task #{bad['id']} {bad['status']}", finished_at=time.time())
                log_line(t["id"], f"not started: dependency #{bad['id']} is {bad['status']}", "error")
                _emit(t["id"])
                continue
            if any(d["status"] != "done" for d in deps) or t["role"] in _running_role:
                continue
            _running_role[t["role"]] = t["id"]
            _cancel[t["id"]] = threading.Event()
            db.update("agent_tasks", t["id"], status="running", started_at=time.time())
            _emit(t["id"])
            _pool.submit(_worker, t["id"])


def cancel(tid: int) -> dict:
    t = get(tid)
    if t["status"] == "queued":
        db.update("agent_tasks", tid, status="cancelled", finished_at=time.time(), error="Cancelled before it started")
        log_line(tid, "cancelled while queued")
    elif t["status"] == "running":
        ev = _cancel.get(tid)
        if ev:
            ev.set()
        log_line(tid, "stop requested – the agent stops before its next step", "warning")
    else:
        raise AgentNetError(f"Task #{tid} is already {t['status']}")
    _emit(tid)
    return get(tid)


def retry(tid: int) -> dict:
    t = get(tid)
    if t["status"] not in ("failed", "cancelled", "interrupted"):
        raise AgentNetError(f"Only failed, cancelled or interrupted tasks can be retried (this one is {t['status']})")
    db.update("agent_tasks", tid, status="queued", error=None, result=None, started_at=None, finished_at=None)
    log_line(tid, "re-queued by retry")
    _emit(tid)
    pump()
    return get(tid)


def recover_marking_only() -> int:
    """Mark tasks that were running when JARVIS stopped as interrupted (never silently re-run); queued tasks are left for pump()."""
    n = 0
    for r in db.query("SELECT id FROM agent_tasks WHERE status='running'"):
        db.update("agent_tasks", r["id"], status="interrupted", error="JARVIS restarted while this task was running", finished_at=time.time())
        log_line(r["id"], "interrupted by a JARVIS restart – use Retry to run it again", "warning")
        n += 1
    if n:
        log.warning("marked %d agent task(s) interrupted", n)
    return n


def recover() -> int:
    """Start-up: mark interrupted tasks, then let queued tasks continue."""
    n = recover_marking_only()
    pump()
    return n


# ------------------------------------------------------------------ running one task
def _context_for(t: dict) -> str:
    parts = []
    for d in t["depends_on"]:
        dt = get(d)
        parts.append(f"[result of task #{d} by {ROLES[dt['role']]['name']}] {(dt['result'] or '')[:3000]}")
    msgs = db.query("SELECT * FROM agent_messages WHERE to_role=? AND delivered=0 ORDER BY id LIMIT 20", (t["role"],))
    for m in msgs:
        parts.append(f"[message from {ROLES.get(m['from_role'], {}).get('name', m['from_role'])}] {m['content']}")
        db.update("agent_messages", m["id"], delivered=1)
    try:
        from core import intelligence_memory as im
        ctx = im.context_for(t["instruction"], project_id=t.get("project_id"))
        if ctx:
            parts.append("[relevant memory and project context]\n" + ctx)
    except Exception as exc:
        log.debug("context retrieval failed: %s", exc)
    return "\n\n".join(parts)


def _net_tools(role: str, depth: int) -> list[dict]:
    t = [{"type": "function", "function": {"name": "message_agent", "description": "Send a message to another agent (shared task system). Roles: " + ", ".join(ROLES),
          "parameters": {"type": "object", "properties": {"to": {"type": "string"}, "content": {"type": "string"}}, "required": ["to", "content"]}}}]
    if depth < MAX_DEPTH:
        t.append({"type": "function", "function": {"name": "create_subtask", "description": "Queue a task for a specialist agent; its result comes back to you via the task list.",
                  "parameters": {"type": "object", "properties": {"role": {"type": "string"}, "instruction": {"type": "string"}}, "required": ["role", "instruction"]}}})
    return t


def run_role(role: str, instruction: str, context: str, principal: Principal, task_id: int, cancel_ev: threading.Event, depth: int = 0) -> dict:
    from core.intelligence import providers
    reg = _registry()
    spec = ROLES[role]
    allowed = set(role_tools(role))
    tools = [reg.tools[n].openai_schema() for n in sorted(allowed)] + _net_tools(role, depth)
    sysmsg = (spec["prompt"] + f"\nYour responsibility: {spec['does']}\nWork only within your tools. Be concise and factual; report exactly what you did and found. "
              "You can ask another specialist with message_agent or create_subtask. Never invent results.")
    messages_ = [{"role": "system", "content": sysmsg}, {"role": "user", "content": (f"Context:\n{context}\n\n" if context else "") + f"Task: {instruction}"}]
    pid, m = providers.agent_selection(spec["primary"])
    prov = providers.get(pid)
    log_line(task_id, f"model {pid}:{m}; {len(allowed)} tools available")
    actions, native = [], {}
    for rnd in range(MAX_ROUNDS):
        if cancel_ev.is_set():
            return {"cancelled": True, "result": "Stopped by the owner.", "actions": actions, "model": f"{pid}:{m}"}
        r = prov.round(m, messages_, tools, native=native, purpose=f"agent-net:{role}")
        if not r.calls:
            return {"result": r.content or "", "actions": actions, "model": f"{pid}:{m}"}
        if r.native is not None:
            native[r.calls[0]["id"]] = r.native
        messages_.append({"role": "assistant", "content": r.content or None, "tool_calls": [{"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}} for c in r.calls]})
        for tc in r.calls:
            try:
                args = json.loads(tc["arguments"] or "{}")
            except ValueError:
                args = {}
            name = tc["name"]
            if name == "message_agent":
                try:
                    post_message(role, str(args.get("to")), str(args.get("content")), task_id)
                    res = {"ok": True, "result": "message queued"}
                    log_line(task_id, f"message to {args.get('to')}: {str(args.get('content'))[:200]}")
                except AgentNetError as exc:
                    res = {"ok": False, "error": str(exc)}
            elif name == "create_subtask" and depth < MAX_DEPTH:
                try:
                    st = create(str(args.get("instruction")), str(args.get("role")), parent_id=task_id, created_by=f"agent:{role}", created_via=principal.client, depth=depth + 1)
                    res = {"ok": True, "result": f"sub-task #{st['id']} queued for {st['role']}" + (" (already active)" if st.get("duplicate") else "")}
                    log_line(task_id, f"created sub-task #{st['id']} for {st['role']}")
                except AgentNetError as exc:
                    res = {"ok": False, "error": str(exc)}
            elif name not in allowed:
                res = {"ok": False, "error": f"{name} is outside the {spec['name']}'s permissions"}
            else:
                log_line(task_id, f"tool {name} {json.dumps(args, default=str)[:160]}")
                res = reg.execute(name, args, principal, None, tc["id"])
                log_line(task_id, f"  -> {'ok' if res.get('ok') else 'failed' if not res.get('pending_approval') else 'needs approval #' + str(res.get('approval_id'))}", "info" if res.get("ok") else "warning")
            actions.append({"tool": name, "ok": res.get("ok"), "pending_approval": res.get("pending_approval", False)})
            messages_.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(res, default=str)[:10000]})
    return {"result": "Stopped after the maximum number of steps.", "actions": actions, "model": f"{pid}:{m}"}


def _worker(tid: int) -> None:
    ev = _cancel.get(tid) or threading.Event()
    try:
        t = get(tid)
        principal = Principal(username=f"agent-network:{t['role']}", client=t["created_via"] or "desktop")
        ctx = _context_for(t)
        log_line(tid, f"started by {ROLES[t['role']]['name']}")
        if t["kind"] == "combine":
            from core.intelligence.engine import complete
            out = {"result": complete("Combine these specialist agent results into one clear, honest answer for the owner. Say where results conflict or are missing.\n\n"
                                       f"Goal: {t['instruction']}\n\n{ctx}", purpose="agent-combine", max_tokens=1200), "actions": [], "model": "background"}
        else:
            out = run_role(t["role"], t["instruction"], ctx, principal, tid, ev, t["depth"])
        if out.get("cancelled") or ev.is_set():
            db.update("agent_tasks", tid, status="cancelled", result=out.get("result"), actions=json.dumps(out.get("actions", [])), finished_at=time.time(), error="Stopped by the owner")
            log_line(tid, "cancelled", "warning")
        else:
            db.update("agent_tasks", tid, status="done", result=out.get("result"), actions=json.dumps(out.get("actions", [])), model=out.get("model"), finished_at=time.time())
            log_line(tid, "finished")
            post_message(t["role"], "main" if t["role"] != "main" else "owner", f"Task #{tid} finished: {(out.get('result') or '')[:400]}", tid)
    except Exception as exc:                  # a provider outage, a bad key ...: recorded honestly, never swallowed
        log.exception("agent task %s failed", tid)
        db.update("agent_tasks", tid, status="failed", error=f"{type(exc).__name__}: {str(exc)[:400]}", finished_at=time.time())
        log_line(tid, f"failed: {type(exc).__name__}: {str(exc)[:400]}", "error")
    finally:
        with _lock:
            _running_role.pop(get(tid)["role"], None)
            _cancel.pop(tid, None)
        _emit(tid)
        pump()


# ------------------------------------------------------------------ planning and combining (JARVIS delegates and merges)
def plan(goal: str, created_via: str = "desktop", project_id: int | None = None) -> dict:
    """JARVIS (the model) splits a goal into role-assigned tasks; a final 'combine' task merges all results."""
    from core.intelligence.engine import complete
    roles = "\n".join(f"- {k}: {v['does']}" for k, v in ROLES.items() if k != "main")
    raw = complete(f"Split this goal into at most 5 tasks for specialist agents. Roles:\n{roles}\nReply with ONLY a JSON list of objects "
                   f'{{"role": "...", "instruction": "...", "depends_on": [indexes of earlier tasks]}}.\nGoal: {goal}', purpose="agent-plan", max_tokens=700)
    try:
        s = raw[raw.index("["): raw.rindex("]") + 1]
        items = json.loads(s)
        assert isinstance(items, list) and items
    except Exception:
        raise AgentNetError(f"The planner did not return a usable plan (it said: {raw[:160]!r}). Create tasks by hand instead.")
    now = time.time()                       # the plan record is bookkeeping, never a task for a worker to run
    pid_ = db.insert("agent_tasks", kind="plan", title=f"Plan: {goal[:80]}", instruction=goal[:6000], role="main", status="done", depends_on="[]", project_id=project_id,
                     created_by="owner", created_via="desktop" if created_via in ("desktop", "system") else "remote", created_at=now, started_at=now, finished_at=now)
    parent = {"id": pid_}
    ids: list[int] = []
    for it in items[:5]:
        role = it.get("role") if it.get("role") in ROLES and it.get("role") != "main" else "research"
        deps = [ids[i] for i in (it.get("depends_on") or []) if isinstance(i, int) and 0 <= i < len(ids)]
        ids.append(create(str(it.get("instruction") or goal), role, parent_id=parent["id"], depends_on=deps, created_via=created_via, project_id=project_id)["id"])
    comb = create(goal, "main", title=f"Combine: {goal[:80]}", kind="combine", depends_on=ids, parent_id=parent["id"], created_via=created_via, project_id=project_id)
    db.update("agent_tasks", parent["id"], result=f"Planned {len(ids)} task(s): {ids}; combine task #{comb['id']}")
    return {"plan": parent["id"], "tasks": ids, "combine": comb["id"]}


def status() -> dict:
    """Per-role live status and current assignment (from the database and the worker table – not simulated)."""
    out = []
    for k, v in ROLES.items():
        cur = _running_role.get(k)
        cur_t = get(cur) if cur else None
        counts = {r["status"]: r["n"] for r in db.query("SELECT status, COUNT(*) AS n FROM agent_tasks WHERE role=? GROUP BY status", (k,))}
        last = db.one("SELECT id, title, status, finished_at FROM agent_tasks WHERE role=? AND status IN ('done','failed') ORDER BY finished_at DESC LIMIT 1", (k,))
        out.append({"role": k, "name": v["name"], "icon": v["icon"], "does": v["does"], "tools": len(role_tools(k)), "registry_agents": v["registry"],
                    "status": "working" if cur else ("queued" if counts.get("queued") else "idle"),
                    "current": ({"id": cur_t["id"], "title": cur_t["title"], "started_at": cur_t["started_at"]} if cur_t else None),
                    "counts": counts, "last": last})
    return {"agents": out, "messages": messages(30)}
