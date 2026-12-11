"""Operations Centre – ONE real view of everything JARVIS is doing or has done.

Nothing here keeps its own state: each item is read live from the system that owns it (running tool calls, background shell jobs, downloads, module
install jobs, agent-network tasks, workflow runs, automation runs, remote commands, pending approvals) and normalised to
running | pending | completed | failed | paused | cancelled. Controls are routed to the owner of the item and only offered where that system
really supports them (downloads: pause/resume/cancel/retry; shell jobs: stop; agent tasks: stop/retry; workflow runs: pause/resume/stop;
remote commands: cancel). Logs are the real log of the item (job log file, module job log, agent log lines, workflow trace ...).
"""
from __future__ import annotations

import json
import time

from database.db import db

OK_STATES = ("running", "pending", "completed", "failed", "paused", "cancelled")


class OpsError(ValueError):
    pass


def _item(kind: str, ref, title: str, status: str, **kw) -> dict:
    return {"id": f"{kind}:{ref}", "kind": kind, "ref": ref, "title": title[:140], "status": status, "progress": kw.pop("progress", None), "started": kw.pop("started", None),
            "finished": kw.pop("finished", None), "detail": kw.pop("detail", None), "controls": kw.pop("controls", []), **kw}


def items(limit_per_source: int = 25) -> list[dict]:
    out: list[dict] = []
    from core.orchestration.registry import registry
    for i, r in enumerate(registry.running()):
        out.append(_item("tool", f"{r['agent']}.{r['tool']}.{int(r['since'])}", f"{r['agent']}: {r['tool'].replace('_', ' ')}", "running", started=r["since"], detail="tool call in progress"))
    from core.computer_control import jobs
    for j in jobs.recent(limit_per_source):
        st = {"running": "running", "finished": "completed" if j["exit_code"] == 0 else "failed", "stopped": "cancelled"}.get(j["status"], "failed")
        out.append(_item("job", j["id"], j["command"], st, started=j["started_at"], finished=j["ended_at"], detail=f"exit {j['exit_code']}" if j["exit_code"] is not None else None,
                         controls=["stop"] if st == "running" else []))
    from core import downloads
    for d in downloads.recent(limit_per_source):
        st = {"queued": "pending", "downloading": "running", "paused": "paused", "completed": "completed", "failed": "failed", "cancelled": "cancelled"}.get(d["status"], "pending")
        pct = round(100 * (d["downloaded_bytes"] or 0) / d["total_bytes"], 1) if d.get("total_bytes") else None
        ctl = {"running": ["pause", "cancel"], "paused": ["resume", "cancel"], "pending": ["cancel"], "failed": ["retry"], "cancelled": ["retry"]}.get(st, [])
        out.append(_item("download", d["id"], f"Download {d['filename']}", st, progress=pct, started=d["started_at"], finished=d["finished_at"], detail=d.get("error") or (f"{int(d['speed_bps'] or 0)//1024} KB/s" if st == "running" else None), controls=ctl))
    from modules.manager import manager
    for j in sorted(manager.jobs.values(), key=lambda x: -x["started"])[:limit_per_source]:
        st = {"running": "running", "queued": "pending", "error": "failed"}.get(j["status"], "completed")
        out.append(_item("module", j["id"], f"{j['action']} {j['module']}", st, started=j["started"], finished=j.get("finished"), detail=(j.get("log") or [""])[-1][:140] if j.get("log") else j.get("error")))
    for t in db.query("SELECT * FROM agent_tasks WHERE kind!='plan' ORDER BY id DESC LIMIT ?", (limit_per_source,)):
        st = {"queued": "pending", "running": "running", "done": "completed", "failed": "failed", "cancelled": "cancelled", "interrupted": "failed"}.get(t["status"], "pending")
        out.append(_item("agent", t["id"], f"[{t['role']}] {t['title']}", st, started=t["started_at"] or t["created_at"], finished=t["finished_at"], detail=t["error"] or (t["result"] or "")[:140],
                         controls={"running": ["stop"], "pending": ["stop"], "failed": ["retry"], "cancelled": ["retry"]}.get(st, []), role=t["role"], raw_status=t["status"]))
    for r in db.query("SELECT r.*, w.name FROM workflow_runs r LEFT JOIN workflows w ON w.id=r.workflow_id ORDER BY r.id DESC LIMIT ?", (limit_per_source,)):
        s = r["status"]
        st = ("running" if s == "running" else "paused" if s == "paused" else "pending" if s.startswith("waiting") else "completed" if s == "ok" else "cancelled" if s == "stopped" else "failed")
        out.append(_item("workflow", r["id"], f"Workflow: {r['name']}", st, started=r["started_at"], finished=r["finished_at"], detail=r["error"] or (r["current_node"] and f"at step {r['current_node']}") or s,
                         controls={"running": ["pause", "stop"], "paused": ["resume", "stop"], "pending": ["stop"]}.get(st, []), raw_status=s))
    for r in db.query("SELECT * FROM automation_runs ORDER BY id DESC LIMIT ?", (limit_per_source,)):
        s = r["status"] or ""
        out.append(_item("automation", r["id"], f"Automation #{r['automation_id']}: {r['reason'] or ''}", "completed" if s == "ok" else "pending" if s.startswith("waiting") else "failed", started=r["ts"], detail=s))
    for r in db.query("SELECT * FROM remote_commands ORDER BY id DESC LIMIT ?", (limit_per_source,)):
        s = r["status"]
        st = "running" if s == "running" else "pending" if s.startswith("waiting") else "completed" if s == "done" else "cancelled" if s == "cancelled" else "failed"
        out.append(_item("remote", r["id"], f"Remote {r['kind']}: {r['command']}", st, started=r["started_at"], finished=r["finished_at"], detail=r["error"] or s, controls=["cancel"] if st in ("running", "pending") else [], device=r["device"]))
    for a in registry.pending():
        out.append(_item("approval", a["id"], f"Approval needed: {a['action']}", "pending", started=a["created_at"], detail=a.get("reason") or a.get("agent")))
    out.sort(key=lambda x: (x["finished"] or x["started"] or 0), reverse=True)
    return out


def snapshot() -> dict:
    its = items()
    groups = {s: [i for i in its if i["status"] == s] for s in OK_STATES}
    return {"ts": time.time(), "counts": {s: len(v) for s, v in groups.items()}, "items": its,
            "activity": activity(25), "sources": sorted({i["kind"] for i in its})}


def activity(limit: int = 30) -> list[dict]:
    """Live system activity: the audit trail of tool calls (what JARVIS and its agents actually did)."""
    return db.query("SELECT id, actor, agent, action, status, risk, created_at FROM operations ORDER BY id DESC LIMIT ?", (limit,))


def history(limit: int = 100, status: str | None = None) -> list[dict]:
    q = "SELECT id, actor, source, agent, action, params, status, result, risk, created_at FROM operations"
    rows = db.query(q + (" WHERE status=?" if status else "") + " ORDER BY id DESC LIMIT ?", ((status, int(limit)) if status else (int(limit),)))
    for r in rows:
        r["result"] = (r["result"] or "")[:600]
    return rows


def logs(kind: str, ref) -> dict:
    if kind == "job":
        from core.computer_control import jobs
        j = jobs.get(int(ref), 300)
        return {"title": j["command"], "text": j["output_tail"] or "(no output yet)", "status": j["status"]}
    if kind == "agent":
        from core import agent_network as an
        t = an.get(int(ref))
        lines = [f"{time.strftime('%H:%M:%S', time.localtime(l['ts']))} [{l['level']}] {l['message']}" for l in an.logs(int(ref))]
        return {"title": t["title"], "text": "\n".join(lines) + (f"\n\nRESULT:\n{t['result']}" if t["result"] else "") + (f"\n\nERROR: {t['error']}" if t["error"] else ""), "status": t["status"], "actions": t["actions"]}
    if kind == "workflow":
        from core import workflows as wf
        r = wf.get_run(int(ref))
        return {"title": f"Workflow run #{ref}", "text": "\n".join(f"{e['node']} ({e['type']}) {'ok' if e.get('ok') else 'FAILED'} {e.get('ms', 0)} ms – {e.get('detail', '')}" for e in r["trace"]) or "(no steps yet)" + (f"\n\nERROR: {r['error']}" if r["error"] else ""), "status": r["status"]}
    if kind == "module":
        from modules.manager import manager
        j = manager.jobs.get(str(ref))
        if not j:
            raise OpsError("That module job is no longer in memory")
        return {"title": f"{j['action']} {j['module']}", "text": "\n".join(j.get("log") or []) + (f"\n\nERROR: {j['error']}" if j.get("error") else ""), "status": j["status"]}
    if kind == "download":
        from core import downloads
        d = downloads.get(int(ref))
        return {"title": d["filename"], "text": json.dumps({k: d[k] for k in ("url", "dest", "status", "total_bytes", "downloaded_bytes", "error", "sha256_actual", "verified")}, indent=2, default=str), "status": d["status"]}
    if kind == "remote":
        from core import remote
        c = remote.get(int(ref))
        return {"title": c["command"], "text": json.dumps(c["result"], indent=2, default=str) if c["result"] is not None else (c["error"] or c["status"]), "status": c["status"]}
    if kind == "automation":
        r = db.one("SELECT * FROM automation_runs WHERE id=?", (int(ref),))
        if not r:
            raise OpsError("No such automation run")
        return {"title": f"Automation run #{ref}", "text": json.dumps(json.loads(r["steps"] or "[]"), indent=2), "status": r["status"]}
    if kind == "approval":
        from core.orchestration.registry import registry
        a = registry.get_approval(int(ref))
        return {"title": a["action"], "text": json.dumps(a["params"], indent=2, default=str), "status": a["status"]}
    raise OpsError(f"No logs for '{kind}' items")


def control(kind: str, ref, action: str) -> dict:
    if kind == "download":
        from core import downloads
        fn = {"pause": downloads.pause, "resume": downloads.resume, "cancel": downloads.cancel, "retry": downloads.retry}.get(action)
        if not fn:
            raise OpsError(f"Downloads support pause, resume, cancel and retry – not '{action}'")
        return fn(int(ref))
    if kind == "job":
        if action != "stop":
            raise OpsError("Shell jobs can be stopped (they cannot be paused)")
        from core.computer_control import jobs
        return jobs.stop(int(ref))
    if kind == "agent":
        from core import agent_network as an
        if action == "stop":
            return an.cancel(int(ref))
        if action == "retry":
            return an.retry(int(ref))
        raise OpsError("Agent tasks support stop and retry (a model call cannot be paused)")
    if kind == "workflow":
        from core import workflows as wf
        return wf.control(int(ref), action)
    if kind == "remote":
        from core import remote
        if action != "cancel":
            raise OpsError("Remote commands can be cancelled")
        return remote.cancel(int(ref))
    raise OpsError(f"'{kind}' items have no controls")
