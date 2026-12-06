"""Automation Studio – owner-defined "when X, do Y" rules.

A trigger (time of day, interval, CPU/RAM/disk threshold, new file in a folder, or manual) runs a short list of tool
steps. Every step goes through registry.execute – the same risk policy and approvals as chat:
* safe steps run; moderate steps run if the automation was created at the desktop (from a remote device each run asks);
* dangerous steps always create an approval and the run pauses there – an automation never approves anything itself.
Automations can't create, change or run other automations, and the tables are protected from SQL edits
(see core/dbmanager.JARVIS_WRITABLE), so nothing can plant a rule behind the owner's back.
"""
from __future__ import annotations

import fnmatch
import json
import logging
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from database.db import db
from security.auth import Principal

log = logging.getLogger("jarvis.automations")

MAX_STEPS = 10
MIN_INTERVAL_MIN = 5
BLOCKED_TOOLS_PREFIX = ("automation_",)          # no automation may create, change or start automations
BLOCKED_TOOLS = {"open_jarvis_app", "close_jarvis_app", "jarvis_navigation",   # UI-only: meaningless unattended
                 "mobile_sign_out_device"}                                       # never lock the owner out unattended
TRIGGERS = ("daily", "interval", "metric", "file", "manual")
METRICS = ("cpu", "mem", "disk")
_running: set[int] = set()
_lock = threading.Lock()


class AutomationError(ValueError):
    pass


# ------------------------------------------------------------------ validation
def _registry():
    from core.orchestration.registry import registry
    return registry


def validate_trigger(t: dict) -> dict:
    if not isinstance(t, dict) or t.get("type") not in TRIGGERS:
        raise AutomationError(f"Trigger type must be one of: {', '.join(TRIGGERS)}")
    kind = t["type"]
    if kind == "daily":
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(t.get("at", ""))):
            raise AutomationError("Daily trigger needs 'at' as HH:MM (24-hour)")
        days = t.get("days") or list(range(7))
        if not all(isinstance(d, int) and 0 <= d <= 6 for d in days):
            raise AutomationError("'days' are 0 (Monday) … 6 (Sunday)")
        return {"type": kind, "at": t["at"], "days": sorted(set(days))}
    if kind == "interval":
        m = int(t.get("minutes") or 0)
        if m < MIN_INTERVAL_MIN:
            raise AutomationError(f"Interval must be at least {MIN_INTERVAL_MIN} minutes")
        return {"type": kind, "minutes": m}
    if kind == "metric":
        if t.get("metric") not in METRICS:
            raise AutomationError("Metric must be cpu, mem or disk")
        above = float(t.get("above") or 0)
        if not 1 <= above <= 100:
            raise AutomationError("'above' is a percentage 1–100")
        return {"type": kind, "metric": t["metric"], "above": above, "cooldown_minutes": max(5, int(t.get("cooldown_minutes") or 30))}
    if kind == "file":
        folder = Path(os.path.expanduser(str(t.get("folder") or ""))).resolve()
        home = Path.home().resolve()
        if not folder.is_dir():
            raise AutomationError(f"Folder not found: {folder}")
        if folder != home and home not in folder.parents:
            raise AutomationError("Watched folders must be inside your home folder")
        pattern = str(t.get("pattern") or "*")[:60]
        return {"type": kind, "folder": str(folder), "pattern": pattern}
    return {"type": "manual"}


def validate_steps(steps: list) -> list[dict]:
    reg = _registry()
    if not isinstance(steps, list) or not steps:
        raise AutomationError("Add at least one step")
    if len(steps) > MAX_STEPS:
        raise AutomationError(f"At most {MAX_STEPS} steps")
    out = []
    for i, s in enumerate(steps, 1):
        name = (s or {}).get("tool")
        if name not in reg.tools:
            raise AutomationError(f"Step {i}: unknown tool '{name}'")
        if name.startswith(BLOCKED_TOOLS_PREFIX) or name in BLOCKED_TOOLS:
            raise AutomationError(f"Step {i}: '{name}' can't be used inside an automation")
        args = s.get("args") or {}
        if not isinstance(args, dict):
            raise AutomationError(f"Step {i}: args must be an object")
        missing = [r for r in reg.tools[name].parameters.get("required", []) if r not in args]
        if missing:
            raise AutomationError(f"Step {i} ({name}): missing {', '.join(missing)}")
        out.append({"tool": name, "args": args})
    return out


def step_risks(steps: list[dict]) -> list[dict]:
    """Each step's risk as the policy sees it (placeholders filled with samples) – shown before saving."""
    reg = _registry()
    res = []
    for s in steps:
        try:
            risk, reason = reg.tools[s["tool"]].assess(_fill(s["args"], _sample_ctx()))
        except Exception as exc:                 # risk callables may inspect paths that only exist at run time
            risk, reason = "dangerous", f"Risk decided at run time ({exc})"
        res.append({"tool": s["tool"], "risk": risk, "reason": reason})
    return res


def overall_risk(steps: list[dict]) -> str:
    rank = {"safe": 0, "moderate": 1, "dangerous": 2, "forbidden": 3}
    return max((r["risk"] for r in step_risks(steps)), key=lambda r: rank.get(r, 2), default="safe")


# ------------------------------------------------------------------ storage
def _row(r: dict) -> dict:
    r = dict(r)
    r["trigger"] = json.loads(r.pop("trig"))
    r["steps"] = json.loads(r["steps"])
    r["state"] = json.loads(r["state"] or "{}")
    r["enabled"] = bool(r["enabled"])
    r["describe"] = describe(r["trigger"])
    return r


def get(aid: int) -> dict:
    r = db.one("SELECT * FROM automations WHERE id=?", (int(aid),))
    if not r:
        raise AutomationError(f"No automation #{aid}")
    return _row(r)


def list_all() -> list[dict]:
    return [_row(r) for r in db.query("SELECT * FROM automations ORDER BY id")]


def _initial_state(trigger: dict) -> dict:
    if trigger["type"] == "file":                 # existing files are the baseline: only new ones fire
        return {"seen": _scan(trigger)}
    return {}


def create(name: str, trigger: dict, steps: list, created_via: str = "desktop", enabled: bool = True) -> dict:
    name = (name or "").strip()[:80]
    if not name:
        raise AutomationError("Give the automation a name")
    trigger, steps = validate_trigger(trigger), validate_steps(steps)
    t = time.time()
    aid = db.insert("automations", name=name, enabled=int(enabled), trig=json.dumps(trigger), steps=json.dumps(steps),
                    created_via="desktop" if created_via in ("desktop", "system") else "remote", created_at=t, updated_at=t,
                    state=json.dumps(_initial_state(trigger)))
    return {**get(aid), "risks": step_risks(steps)}


def update(aid: int, name: str | None = None, trigger: dict | None = None, steps: list | None = None,
           edited_via: str = "desktop") -> dict:
    cur = get(aid)
    vals: dict = {"updated_at": time.time()}
    if name is not None:
        if not name.strip():
            raise AutomationError("Give the automation a name")
        vals["name"] = name.strip()[:80]
    if trigger is not None:
        trigger = validate_trigger(trigger)
        vals["trig"] = json.dumps(trigger)
        vals["state"] = json.dumps(_initial_state(trigger))
    if steps is not None:
        vals["steps"] = json.dumps(validate_steps(steps))
    if edited_via not in ("desktop", "system"):   # edited remotely: it loses desktop trust for moderate steps
        vals["created_via"] = "remote"
    db.update("automations", int(aid), **vals)
    out = get(aid)
    return {**out, "risks": step_risks(out["steps"]), "was": cur["name"]}


def set_enabled(aid: int, enabled: bool) -> dict:
    get(aid)
    db.update("automations", int(aid), enabled=int(bool(enabled)), updated_at=time.time())
    return get(aid)


def delete(aid: int) -> dict:
    a = get(aid)
    db.execute("DELETE FROM automation_runs WHERE automation_id=?", (int(aid),))
    db.execute("DELETE FROM automations WHERE id=?", (int(aid),))
    return {"deleted": aid, "name": a["name"]}


def runs(aid: int | None = None, limit: int = 50) -> list[dict]:
    q = "SELECT r.*, a.name FROM automation_runs r LEFT JOIN automations a ON a.id=r.automation_id"
    rows = db.query(q + (" WHERE r.automation_id=?" if aid else "") + " ORDER BY r.id DESC LIMIT ?",
                    ((int(aid), int(limit)) if aid else (int(limit),)))
    for r in rows:
        r["steps"] = json.loads(r["steps"] or "[]")
    return rows


# ------------------------------------------------------------------ description
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def describe(t: dict) -> str:
    k = t.get("type")
    if k == "daily":
        d = t.get("days") or list(range(7))
        days = "every day" if len(d) == 7 else "weekdays" if d == [0, 1, 2, 3, 4] else "weekends" if d == [5, 6] else ", ".join(DAYS[i] for i in d)
        return f"{days} at {t['at']}"
    if k == "interval":
        m = t["minutes"]
        return f"every {m // 60} h" if m % 60 == 0 else f"every {m} min"
    if k == "metric":
        return f"when {({'cpu': 'CPU', 'mem': 'memory', 'disk': 'disk'})[t['metric']]} is above {t['above']:g}%"
    if k == "file":
        return f"when a new {t['pattern']} file appears in {t['folder'].replace(str(Path.home()), '~')}"
    return "only when run by hand"


# ------------------------------------------------------------------ triggers
def _scan(t: dict) -> list[str]:
    try:
        names = [e.name for e in os.scandir(t["folder"]) if e.is_file() and not e.name.startswith(".")
                 and not e.name.endswith((".part", ".crdownload", ".tmp"))]
    except OSError:
        return []
    return sorted(n for n in names if fnmatch.fnmatch(n.lower(), t["pattern"].lower()))[:5000]


def _metric(name: str) -> float:
    import psutil
    if name == "cpu":
        return psutil.cpu_percent(interval=None)
    if name == "mem":
        return psutil.virtual_memory().percent
    return psutil.disk_usage("/").percent


def due(a: dict, now: float | None = None) -> list[dict]:
    """Contexts (one per firing) for an automation whose trigger has happened; updates its trigger state."""
    now = now or time.time()
    t, st = a["trigger"], a["state"]
    k = t["type"]
    if k == "daily":
        dt = datetime.fromtimestamp(now)
        h, m = (int(x) for x in t["at"].split(":"))
        today = dt.strftime("%Y-%m-%d")
        mins = dt.hour * 60 + dt.minute - (h * 60 + m)
        if dt.weekday() in t["days"] and 0 <= mins < 60 and st.get("fired") != today:
            st["fired"] = today
            return [{"reason": f"scheduled {t['at']}"}]
    elif k == "interval":
        if now - (st.get("last") or a["created_at"]) >= t["minutes"] * 60:
            st["last"] = now
            return [{"reason": describe(t)}]
    elif k == "metric":
        v = _metric(t["metric"])
        if v >= t["above"] and now - (st.get("last") or 0) >= t["cooldown_minutes"] * 60:
            st["last"] = now
            return [{"reason": f"{t['metric']} at {v:.0f}%", "value": f"{v:.0f}"}]
    elif k == "file":
        cur = _scan(t)
        seen = set(st.get("seen") or [])
        new = [n for n in cur if n not in seen]
        st["seen"] = cur
        return [{"reason": f"new file {n}", "file": str(Path(t["folder"]) / n), "name": n} for n in new[:20]]
    return []


def _sample_ctx() -> dict:
    return {"file": str(Path.home() / "Downloads" / "example.pdf"), "name": "example.pdf", "value": "95",
            "time": "07:30", "date": "2026-01-01"}


def _fill(v, ctx: dict):
    """Replace {file} {name} {value} {time} {date} in step arguments."""
    if isinstance(v, str):
        return re.sub(r"\{(file|name|value|time|date)\}", lambda m: str(ctx.get(m.group(1), m.group(0))), v)
    if isinstance(v, dict):
        return {k: _fill(x, ctx) for k, x in v.items()}
    if isinstance(v, list):
        return [_fill(x, ctx) for x in v]
    return v


# ------------------------------------------------------------------ running
def run(aid: int, ctx: dict | None = None, reason: str = "run by hand") -> dict:
    a = get(aid)
    with _lock:
        if aid in _running:
            return {"automation": aid, "status": "skipped", "note": "Already running"}
        _running.add(aid)
    t0 = time.time()
    ctx = {**(ctx or {}), "time": datetime.now().strftime("%H:%M"), "date": datetime.now().strftime("%Y-%m-%d")}
    if a["trigger"]["type"] == "metric" and "value" not in ctx:          # run by hand: use the current reading
        try:
            ctx["value"] = f"{_metric(a['trigger']['metric']):.0f}"
        except Exception:
            ctx["value"] = "?"
    ctx.setdefault("file", "(no file – run by hand)")
    ctx.setdefault("name", "(no file – run by hand)")
    ctx.setdefault("value", "?")
    principal = Principal(username=f"automation #{aid}", client=a["created_via"])
    reg = _registry()
    results, status = [], "ok"
    try:
        for i, s in enumerate(a["steps"], 1):
            if s["tool"].startswith(BLOCKED_TOOLS_PREFIX) or s["tool"] in BLOCKED_TOOLS:   # re-checked at run time
                results.append({"tool": s["tool"], "status": "refused"}); status = "failed"; break
            r = reg.execute(s["tool"], _fill(s["args"], ctx), principal)
            brief = json.dumps(r.get("result") if r.get("ok") else r.get("error") or r.get("message"), default=str)[:400]
            if r.get("pending_approval"):
                results.append({"tool": s["tool"], "status": "awaiting approval", "approval_id": r["approval_id"]})
                status = f"waiting for approval #{r['approval_id']}"
                break
            results.append({"tool": s["tool"], "status": "ok" if r.get("ok") else "failed", "detail": brief})
            if not r.get("ok"):
                status = f"step {i} failed"
                break
    finally:
        with _lock:
            _running.discard(aid)
    ms = int((time.time() - t0) * 1000)
    db.insert("automation_runs", automation_id=aid, ts=t0, reason=reason, status=status, steps=json.dumps(results), ms=ms)
    db.execute("UPDATE automations SET last_run=?, last_status=?, run_count=run_count+1 WHERE id=?", (t0, status, aid))
    db.execute("DELETE FROM automation_runs WHERE automation_id=? AND id NOT IN "
               "(SELECT id FROM automation_runs WHERE automation_id=? ORDER BY id DESC LIMIT 200)", (aid, aid))
    if status != "ok":
        from backend.services.notifications import notify
        notify(f"Automation: {a['name']}", f"{status} ({reason})", level="warning", category="automation")
    return {"automation": aid, "name": a["name"], "status": status, "steps": results, "ms": ms}


def tick(now: float | None = None) -> list[dict]:
    """Called by the scheduler every few seconds: fire every enabled automation whose trigger happened."""
    fired = []
    for a in list_all():
        if not a["enabled"] or a["trigger"]["type"] == "manual":
            continue
        try:
            before = json.dumps(a["state"], sort_keys=True)
            contexts = due(a, now)
            if json.dumps(a["state"], sort_keys=True) != before:
                db.update("automations", a["id"], state=json.dumps(a["state"]))
            for c in contexts:
                fired.append(run(a["id"], c, c.get("reason", "triggered")))
        except Exception:
            log.exception("automation #%s failed", a["id"])
    return fired


def usable_tools() -> list[dict]:
    """Tools an automation step may use, with their risk – for the editor."""
    reg = _registry()
    out = []
    for t in list(reg.tools.values()):
        if t.name.startswith(BLOCKED_TOOLS_PREFIX) or t.name in BLOCKED_TOOLS or not t.is_available()[0]:
            continue
        out.append({"name": t.name, "agent": t.agent, "description": t.description,
                    "risk": t.risk if isinstance(t.risk, str) else "depends", "parameters": t.parameters})
    return sorted(out, key=lambda x: (x["agent"], x["name"]))
