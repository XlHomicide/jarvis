"""/api/evolution/* – Evolution Centre API (desktop + authenticated remote clients).

* Every state-changing action that the AI could also perform goes through
  ``registry.execute`` so the same risk policy, approvals and audit log apply.
* Long-running work (code generation, validation, analysis) runs in background
  threads; progress is broadcast on the event bus (``evolution.job`` / ``evolution.task``).
* Owner decisions (proposal approval, autonomy mode, update policy, repositories) are
  authenticated and audited; security-relevant escalations are desktop-only.
"""
from __future__ import annotations

import threading
import time
import traceback
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.api.app import local_only, principal
from backend.services import kv
from core.events import bus
from core.orchestration.registry import registry
from database.db import db
from evolution import autonomy, capabilities, development, extensions, history, improvement, sandbox, testing
from security.auth import Principal
from security.policy import audit

router = APIRouter(prefix="/api/evolution")
Auth = Depends(principal)
jobs: dict[str, dict] = {}


def _bg(kind: str, title: str, fn, *args) -> dict:
    jid = uuid.uuid4().hex[:10]
    job = {"id": jid, "kind": kind, "title": title, "status": "running", "started": time.time(), "result": None, "error": None}
    jobs[jid] = job
    bus.publish("evolution.job", job)

    def run():
        try:
            job["result"] = fn(*args)
            job["status"] = "done"
        except Exception as exc:
            job["status"], job["error"] = "error", f"{type(exc).__name__}: {exc}"
            traceback.print_exc()
        job["finished"] = time.time()
        bus.publish("evolution.job", {k: v for k, v in job.items() if k != "result"} |
                    {"ok": job["status"] == "done" and (not isinstance(job["result"], dict) or job["result"].get("ok", True) is not False)})
    threading.Thread(target=run, name=f"evo-{kind}-{jid}", daemon=True).start()
    while len(jobs) > 100:
        jobs.pop(next(iter(jobs)))
    return {"job_id": jid, "status": "running"}


def _tool(name: str, args: dict, p: Principal, background: bool = False, title: str = ""):
    if background:
        return _bg(name, title or name, registry.execute, name, args, p)
    return registry.execute(name, args, p)


def _guard_develop():
    try:
        autonomy.require("develop")
    except autonomy.NotAllowed as exc:
        raise HTTPException(409, str(exc))


# ------------------------------------------------------------------ overview / jobs
@router.get("/overview")
def overview(p: Principal = Auth):
    rep = capabilities.report()
    props = {r["status"]: r["n"] for r in db.query("SELECT status, COUNT(*) AS n FROM proposals GROUP BY status")}
    last_runs = db.query("SELECT id, target, target_kind, passed, duration_ms, created_at FROM test_runs ORDER BY id DESC LIMIT 8")
    return {"autonomy": autonomy.policy(), "capabilities": rep, "proposals": props,
            "tasks": [{k: t[k] for k in ("id", "kind", "title", "status", "branch", "target", "updated_at")} for t in development.tasks(8)],
            "extensions": [{k: e[k] for k in ("id", "name", "version", "status", "integrity_ok", "loaded")} for e in extensions.installed()],
            "test_runs": last_runs, "sandbox": sandbox.backend(), "history": history.recent(10),
            "jobs": [{k: v for k, v in j.items() if k != "result"} for j in list(jobs.values())[-10:]],
            "pending_approvals": [a for a in registry.pending() if a["agent"] == "evolution"]}


@router.get("/jobs/{jid}")
def job(jid: str, p: Principal = Auth):
    if jid not in jobs:
        raise HTTPException(404, "Job not found")
    return jobs[jid]


# ------------------------------------------------------------------ capabilities / discovery
@router.get("/capabilities")
def caps(kind: str | None = None, include_removed: bool = False, p: Principal = Auth):
    return capabilities.listing(kind, include_removed)


@router.post("/discover")
def discover(p: Principal = Auth):
    return {"discovery": capabilities.discover(), "report": capabilities.report()}


@router.get("/evidence")
def evidence(p: Principal = Auth):
    return improvement.collect_evidence(include_dependencies=False)


class AnalyseIn(BaseModel):
    count: int = 5
    focus: str = ""


@router.post("/analyse")
def analyse(body: AnalyseIn, p: Principal = Auth):
    return _tool("analyse_self", body.model_dump(), p, background=True, title="Self-analysis")


# ------------------------------------------------------------------ roadmap / proposals
@router.get("/proposals")
def proposals(status: str | None = None, p: Principal = Auth):
    return improvement.proposals(status)


@router.get("/roadmap")
def roadmap(p: Principal = Auth):
    return improvement.roadmap()


class ProposalIn(BaseModel):
    title: str
    description: str
    reason: str = ""
    benefit: str = ""
    plan: str = ""
    complexity: str = "low"
    risk: str = "low"
    priority: int = 3
    delivery: str = "core_change"


@router.post("/proposals")
def create_proposal(body: ProposalIn, p: Principal = Auth):
    return improvement.create_proposal(body.model_dump(), source=f"owner:{p.client}")


class DecisionIn(BaseModel):
    decision: str
    revisit_days: int | None = None


@router.post("/proposals/{pid}/decision")
def decide(pid: int, body: DecisionIn, p: Principal = Auth):
    try:
        res = improvement.decide(pid, body.decision, f"{p.username}@{p.client}", body.revisit_days)
    except KeyError:
        raise HTTPException(404, "Proposal not found")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(p, "proposal_decision", {"proposal": pid, "decision": body.decision}, "ok", None, "evolution", "moderate")
    return res


@router.post("/proposals/{pid}/implement")
def implement(pid: int, p: Principal = Auth):
    _guard_develop()
    return _tool("implement_proposal", {"proposal_id": pid}, p, background=True, title=f"Implement proposal #{pid}")


# ------------------------------------------------------------------ development tasks
@router.get("/tasks")
def tasks(p: Principal = Auth):
    return development.tasks(60)


@router.get("/tasks/{tid}")
def task(tid: int, p: Principal = Auth):
    try:
        t = development.get_task(tid)
    except KeyError:
        raise HTTPException(404, "Task not found")
    return {**t, "diff": development.task_diff(tid) if t.get("branch") else None}


@router.post("/tasks/{tid}/deploy")
def deploy(tid: int, p: Principal = Auth):
    return _tool("deploy_upgrade", {"task_id": tid}, p)


@router.post("/tasks/{tid}/install")
def install_task(tid: int, p: Principal = Auth):
    return _tool("install_extension", {"task_id": tid}, p)


@router.post("/tasks/{tid}/tests")
def task_tests(tid: int, p: Principal = Auth):
    _guard_develop()
    return _tool("generate_extension_tests", {"task_id": tid}, p, background=True, title=f"Generate tests for task #{tid}")


@router.post("/tasks/{tid}/validate")
def task_validate(tid: int, p: Principal = Auth):
    return _tool("validate_extension", {"task_id": tid}, p, background=True, title=f"Validate task #{tid}")


@router.delete("/tasks/{tid}/workspace")
def task_cleanup(tid: int, p: Principal = Auth):
    development.cleanup_workspace(tid)
    return {"removed": tid}


class GoalIn(BaseModel):
    goal: str
    files: list[str] | None = None


@router.post("/upgrade")
def upgrade(body: GoalIn, p: Principal = Auth):
    _guard_develop()
    return _tool("prepare_upgrade", body.model_dump(exclude_none=True), p, background=True, title=f"Upgrade: {body.goal[:60]}")


class BuildIn(BaseModel):
    request: str
    category: str | None = None
    proposal_id: int | None = None


@router.post("/extensions/create")
def create_extension(body: BuildIn, p: Principal = Auth):
    _guard_develop()
    return _tool("create_extension", body.model_dump(exclude_none=True, exclude={"proposal_id"}), p, background=True,
                 title=f"Build extension: {body.request[:60]}")


@router.post("/agents/design")
def design_agent(body: BuildIn, p: Principal = Auth):
    return _tool("propose_agent", {"request": body.request}, p, background=True, title=f"Design agent: {body.request[:60]}")


@router.post("/agents/create")
def create_agent(body: BuildIn, p: Principal = Auth):
    _guard_develop()
    return _tool("create_agent", body.model_dump(exclude_none=True, exclude={"category"}), p, background=True,
                 title=f"Build agent: {body.request[:60]}")


@router.get("/agents")
def agent_list(p: Principal = Auth):
    out = []
    for key, a in registry.agents.items():
        prof = extensions.agent_profiles.get(key)
        out.append({"key": key, "name": a.name, "description": a.description, "tools": a.tools,
                    "origin": f"extension:{prof['extension']}" if prof else ("extension" if key.startswith("ext:") else "core"),
                    "version": prof.get("version") if prof else None, "memory_access": prof.get("memory_access") if prof else None})
    return out


class DelegateIn(BaseModel):
    task: str
    agents: list[str]


@router.post("/agents/coordinate")
def coordinate(body: DelegateIn, p: Principal = Auth):
    if len(body.agents) == 1:
        return _tool("delegate_to_agent", {"agent": body.agents[0], "task": body.task}, p, background=True,
                     title=f"{body.agents[0]}: {body.task[:50]}")
    return _tool("coordinate_agents", body.model_dump(), p, background=True, title=f"Coordinate {', '.join(body.agents)}")


# ------------------------------------------------------------------ extensions & marketplace
@router.get("/extensions")
def ext_list(p: Principal = Auth):
    return extensions.installed()


@router.get("/marketplace")
def marketplace(q: str = "", category: str | None = None, p: Principal = Auth):
    return extensions.search(q, category)


class InstallIn(BaseModel):
    extension_id: str
    source: str = "library"


@router.post("/extensions/install")
def ext_install(body: InstallIn, p: Principal = Auth):
    return _tool("install_extension", body.model_dump(), p, background=True, title=f"Install {body.extension_id}")


@router.post("/extensions/{eid}/update")
def ext_update(eid: str, source: str = "library", p: Principal = Auth):
    return _tool("update_extension", {"extension_id": eid, "source": source}, p, background=True, title=f"Update {eid}")


@router.post("/extensions/{eid}/remove")
def ext_remove(eid: str, p: Principal = Auth):
    return _tool("remove_extension", {"extension_id": eid}, p)


@router.post("/extensions/{eid}/rollback")
def ext_rollback(eid: str, p: Principal = Auth):
    return _tool("rollback_extension", {"extension_id": eid}, p)


@router.post("/extensions/{eid}/validate")
def ext_validate(eid: str, p: Principal = Auth):
    return _tool("validate_extension", {"extension_id": eid}, p, background=True, title=f"Validate {eid}")


class EnableIn(BaseModel):
    enabled: bool


@router.post("/extensions/{eid}/enabled")
def ext_enable(eid: str, body: EnableIn, p: Principal = Auth):
    if body.enabled:   # re-enabling runs code again → same approval rules as installing
        ext = next((e for e in extensions.installed() if e["id"] == eid), None)
        if not ext:
            raise HTTPException(404, "Extension not installed")
        if not ext["integrity_ok"]:
            raise HTTPException(409, "Integrity check failed – files changed since installation. Reinstall instead.")
        risk, _ = extensions.install_risk(ext["manifest"])
        if risk == "dangerous" and not p.is_local:
            raise HTTPException(403, "Enabling an extension with sensitive permissions is only possible from the desktop.")
    try:
        res = extensions.set_enabled(eid, body.enabled)
    except KeyError:
        raise HTTPException(404, "Extension not found")
    audit(p, "extension_enabled", {"id": eid, "enabled": body.enabled}, "ok", None, "evolution", "moderate")
    return res


@router.get("/repositories")
def repos(p: Principal = Auth):
    return {"repositories": extensions.repositories(), "library": str(extensions.LIBRARY)}


class ReposIn(BaseModel):
    repositories: list[str]


@router.put("/repositories")
def repos_put(body: ReposIn, p: Principal = Depends(local_only)):
    bad = [u for u in body.repositories if not u.startswith("https://")]
    if bad:
        raise HTTPException(400, f"Repository index URLs must use https: {bad}")
    kv.set("extension_repositories", body.repositories)
    audit(p, "extension_repositories", {"repositories": body.repositories}, "ok", None, "evolution", "dangerous")
    return {"repositories": body.repositories}


# ------------------------------------------------------------------ testing
@router.get("/tests")
def test_runs(target: str | None = None, limit: int = 40, p: Principal = Auth):
    return testing.runs(min(limit, 200), target)


@router.post("/tests/core")
def run_core(p: Principal = Auth):
    def run():
        t0 = time.time()
        stages = [testing.check_syntax(testing.ROOT_DIR), testing.run_core_suite()]
        return testing.record_run("jarvis-core", "core", stages, t0)
    return _bg("tests", "Core regression suite", run)


# ------------------------------------------------------------------ self-repair
@router.get("/errors")
def errors(p: Principal = Auth):
    return __import__("evolution.repair", fromlist=["x"]).recent_errors()


class ErrorIn(BaseModel):
    error: str


@router.post("/errors/investigate")
def investigate(body: ErrorIn, p: Principal = Auth):
    return _tool("investigate_error", body.model_dump(), p, background=True, title="Investigate error")


@router.post("/errors/repair")
def repair(body: ErrorIn, p: Principal = Auth):
    _guard_develop()
    return _tool("repair_error", body.model_dump(), p, background=True, title="Self-repair")


# ------------------------------------------------------------------ history
@router.get("/history")
def dev_history(kind: str | None = None, limit: int = 100, p: Principal = Auth):
    return history.recent(min(limit, 500), kind)


# ------------------------------------------------------------------ autonomy (owner only, no AI tool)
@router.get("/autonomy")
def autonomy_get(p: Principal = Auth):
    return {**autonomy.policy(), "modes": {k: {**v, "description": autonomy.DESCRIPTIONS[k]} for k, v in autonomy.MODES.items()},
            "protected_paths": autonomy.PROTECTED_PATHS}


class ModeIn(BaseModel):
    mode: int


@router.put("/autonomy")
def autonomy_put(body: ModeIn, p: Principal = Auth):
    cur = autonomy.mode()
    granting_more = (body.mode == 3 and cur != 3) or (body.mode in (2, 4) and cur == 1)
    if granting_more and not p.is_local:
        raise HTTPException(403, "Increasing JARVIS's autonomy can only be done from the desktop app.")
    try:
        res = autonomy.set_mode(body.mode)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(p, "autonomy_mode", {"from": cur, "to": body.mode}, "ok", None, "evolution", "dangerous")
    return res


# ------------------------------------------------------------------ updates (channels & policy)
@router.get("/updates")
def updates(channel: str | None = None, refresh: bool = False, p: Principal = Auth):
    from updater.manager import updater
    return {**updater.status(refresh=refresh or bool(channel), channel=channel), "history": updater.history()[:20]}


class UpdateSettingsIn(BaseModel):
    channel: str | None = None
    policy: str | None = None


@router.put("/updates/settings")
def updates_settings(body: UpdateSettingsIn, p: Principal = Auth):
    from updater import manager
    if body.channel:
        if body.channel not in manager.CHANNELS:
            raise HTTPException(400, f"channel must be one of {list(manager.CHANNELS)}")
        if body.channel != "stable" and not p.is_local:
            raise HTTPException(403, "Switching to a less-tested channel is only possible from the desktop.")
        kv.set("update_channel", body.channel)
    if body.policy:
        if body.policy not in manager.POLICIES:
            raise HTTPException(400, f"policy must be one of {list(manager.POLICIES)}")
        if body.policy == "auto" and not p.is_local:
            raise HTTPException(403, "Automatic updates can only be enabled from the desktop.")
        kv.set("update_policy", body.policy)
    audit(p, "update_settings", body.model_dump(exclude_none=True), "ok", None, "evolution", "moderate")
    history.record("decision", f"Update settings changed: {body.model_dump(exclude_none=True)}", outcome="applied")
    return {"channel": manager.channel(), "policy": manager.policy()}


# ------------------------------------------------------------------ security view
@router.get("/security")
def security(p: Principal = Auth):
    exts = extensions.installed()
    evo_ops = db.query("SELECT id, action, status, risk, actor, source, created_at FROM operations "
                       "WHERE agent='evolution' ORDER BY id DESC LIMIT 40")
    return {"sandbox": {"backend": sandbox.backend(), "network_isolated": sandbox.backend() != "none"},
            "autonomy": autonomy.policy(), "protected_paths": autonomy.PROTECTED_PATHS,
            "permissions": {"known": testing.KNOWN_PERMISSIONS, "sensitive": sorted(testing.SENSITIVE_PERMISSIONS)},
            "extensions": [{"id": e["id"], "version": e["version"], "status": e["status"], "integrity_ok": e["integrity_ok"],
                            "permissions": e["permissions_granted"], "source": e["source"], "sha256": e["sha256"]} for e in exts],
            "blocked_for_extensions": sorted(extensions.BLOCKED_TOOLS_FOR_EXTENSIONS),
            "always_require_approval": ["privilege escalation", "security-policy changes", "destructive operations",
                                        "external communications", "financial operations", "authentication changes",
                                        "update-system changes", "major architectural changes",
                                        "extensions with sensitive permissions", "deploying code changes"],
            "recent_operations": evo_ops}


# ------------------------------------------------------------------ maintenance window (owner only, no AI tool)
class WindowIn(BaseModel):
    start: str | None = None
    end: str | None = None


@router.get("/maintenance-window")
def maintenance_window_get(p: Principal = Auth):
    return autonomy.maintenance_window()


@router.put("/maintenance-window")
def maintenance_window_put(body: WindowIn, p: Principal = Auth):
    try:
        w = autonomy.set_maintenance_window(body.start, body.end)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(p, "maintenance_window", w, "ok", None, "evolution", "moderate")
    history.record("decision", f"Maintenance window set to {w['start'] or '(none)'}-{w['end'] or '(none)'}", outcome="applied")
    return w


# ------------------------------------------------------------------ overnight error hunt
@router.get("/hunt")
def hunt_get(p: Principal = Auth):
    from evolution import overnight
    return {"current": overnight.status() or {"status": "none"}, "history": overnight.history_list(10)}


class HuntStartIn(BaseModel):
    hours: float = 8.0


@router.post("/hunt/start")
def hunt_start(body: HuntStartIn, p: Principal = Auth):
    return _tool("start_overnight_hunt", {"hours": body.hours}, p)


@router.post("/hunt/stop")
def hunt_stop(p: Principal = Auth):
    return _tool("stop_hunt", {}, p)


# ------------------------------------------------------------------ live security & performance audits
@router.post("/security/audit")
def security_audit_run(p: Principal = Auth):
    from evolution import security_audit as sa
    return _bg("security_audit", "Security audit", sa.run)


@router.post("/performance/audit")
def performance_audit_run(p: Principal = Auth):
    from evolution import performance_audit as pa
    return _bg("performance_audit", "Performance audit", pa.run)
