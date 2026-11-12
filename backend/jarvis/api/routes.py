"""REST API. Every mutating endpoint goes through the tool registry (permissions + audit)."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from fastapi import APIRouter, Body, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from jarvis.api.deps import client_ip, get_app, origin_for, owner_only, principal, require, run_tool
from jarvis.app_context import AppContext
from jarvis.core.config import Settings
from jarvis.core.logging import tail_log
from jarvis.security.auth import Principal

router = APIRouter(prefix="/api")


# ------------------------------------------------------------------ health
@router.get("/health")
async def health(app: AppContext = Depends(get_app)) -> dict[str, Any]:
    return {"status": "ok", "name": "JARVIS", "version": app.version}


@router.get("/status")
async def status(app: AppContext = Depends(get_app), p: Principal = Depends(require("status"))) -> dict[str, Any]:
    data = app.health()
    data["principal"] = {"kind": p.kind, "name": p.name, "scopes": sorted(p.scopes)}
    data["ai"] = {"configured": app.llm.configured(), "model": app.llm.model(), "last_error": app.llm.last_error,
                  "api_mode": app.settings.current.ai.api_mode}
    data["desktop"] = app.desktop.info.to_dict()
    data["voice"] = {"state": app.voice.state, "enabled": app.settings.current.voice.enabled}
    data["counts"] = {"tools": len(app.tools.names()), "agents": len(app.orchestrator.agents),
                      "projects": len(app.projects.list()), "bots": len(app.bots.list()),
                      "memories": app.memory.stats()["total"], "unread_notifications": app.notifications.unread_count()}
    return data


@router.get("/auth/check")
async def auth_check(p: Principal = Depends(principal)) -> dict[str, Any]:
    return {"ok": True, "kind": p.kind, "name": p.name, "scopes": sorted(p.scopes)}


# -------------------------------------------------------------- pairing
class PairComplete(BaseModel):
    code: str
    device_name: str = "iPhone"


@router.post("/auth/pair/start")
async def pair_start(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    res = app.auth.create_pairing_code(app.settings.current.remote.pairing_code_ttl_s)
    app.audit.record("auth.pairing_code_created", actor="owner")
    return res


@router.post("/auth/pair/complete")
async def pair_complete(body: PairComplete, request: Request, app: AppContext = Depends(get_app)) -> dict[str, Any]:
    ip = client_ip(request)
    if not app.auth_limiter.allow(f"pair:{ip}"):
        app.audit.record("auth.pairing_rate_limited", actor=ip, origin="remote", outcome="denied")
        raise HTTPException(429, "too many pairing attempts; wait a minute")
    res = app.auth.complete_pairing(body.code, body.device_name, app.settings.current.remote.default_scopes,
                                    request.headers.get("user-agent", ""))
    if not res:
        app.audit.record("auth.pairing_failed", actor=ip, origin="remote", outcome="denied")
        raise HTTPException(400, "invalid or expired pairing code")
    app.audit.record("auth.device_paired", actor=res["name"], origin="remote", outcome="ok",
                     detail={"device_id": res["device_id"], "scopes": res["scopes"], "ip": ip})
    app.notifications.notify("New device paired", f"{res['name']} can now connect to JARVIS.", level="warning", category="security")
    return res


@router.get("/devices")
async def devices(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> list[dict[str, Any]]:
    return app.auth.list_devices()


@router.post("/devices/{device_id}/revoke")
async def revoke_device(device_id: str, app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    ok = app.auth.revoke_device(device_id)
    app.audit.record("auth.device_revoked", actor="owner", target=device_id, outcome="ok" if ok else "not_found")
    return {"ok": ok}


@router.post("/devices/{device_id}/scopes")
async def device_scopes(device_id: str, scopes: list[str] = Body(..., embed=True), app: AppContext = Depends(get_app),
                        p: Principal = Depends(owner_only)) -> dict[str, Any]:
    ok = app.auth.update_device_scopes(device_id, scopes)
    app.audit.record("auth.device_scopes", actor="owner", target=device_id, detail={"scopes": scopes})
    return {"ok": ok}


# ------------------------------------------------------------------ chat
class ChatIn(BaseModel):
    message: str = Field(..., min_length=1, max_length=20000)
    conversation_id: str | None = Field(None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    wait: bool = False
    images: list[str] | None = None


@router.post("/chat")
async def chat(body: ChatIn, app: AppContext = Depends(get_app), p: Principal = Depends(require("chat"))) -> dict[str, Any]:
    import uuid

    request_id = uuid.uuid4().hex[:12]
    images = [i for i in (body.images or []) if isinstance(i, str) and i.startswith("data:image/") and len(i) < 15_000_000][:4]
    conv = app.orchestrator.ensure_conversation(body.conversation_id, origin_for(p), body.message)
    kwargs = dict(conversation_id=conv["id"], origin=origin_for(p), device_id=None if p.is_owner else p.id,
                  device_scopes=None if p.is_owner else set(p.scopes), images=images or None, request_id=request_id)
    if body.wait:
        return await app.orchestrator.handle_message(body.message, **kwargs)
    asyncio.create_task(app.orchestrator.handle_message(body.message, **kwargs))
    return {"conversation_id": conv["id"], "request_id": request_id, "status": "processing"}


@router.post("/chat/{request_id}/cancel")
async def chat_cancel(request_id: str, app: AppContext = Depends(get_app), p: Principal = Depends(require("chat"))) -> dict[str, Any]:
    return {"ok": app.orchestrator.cancel(request_id)}


@router.get("/conversations")
async def conversations(app: AppContext = Depends(get_app), p: Principal = Depends(require("chat")),
                        limit: int = 50) -> list[dict[str, Any]]:
    return app.db.query("SELECT c.id, c.title, c.source, c.created_at, c.updated_at, "
                        "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id=c.id) AS messages "
                        "FROM conversations c ORDER BY updated_at DESC LIMIT ?", (min(limit, 500),))


@router.get("/conversations/{cid}/messages")
async def conversation_messages(cid: str, app: AppContext = Depends(get_app), p: Principal = Depends(require("chat")),
                                limit: int = 200) -> list[dict[str, Any]]:
    rows = app.db.query("SELECT * FROM (SELECT * FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT ?) ORDER BY id",
                        (cid, min(limit, 1000)))
    for r in rows:
        try:
            r["meta"] = json.loads(r["meta"]) if r.get("meta") else {}
        except ValueError:
            r["meta"] = {}
    return rows


@router.delete("/conversations/{cid}")
async def delete_conversation(cid: str, app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    n = app.db.execute("DELETE FROM conversations WHERE id=?", (cid,)).rowcount
    return {"ok": n > 0}


# ----------------------------------------------------------- tasks/agents
class TaskIn(BaseModel):
    goal: str = Field(..., min_length=3, max_length=5000)
    title: str | None = None


@router.get("/tasks")
async def tasks(app: AppContext = Depends(get_app), p: Principal = Depends(require("status")), limit: int = 50) -> list[dict[str, Any]]:
    return app.tasks.list(min(limit, 200))


@router.post("/tasks")
async def create_task(body: TaskIn, app: AppContext = Depends(get_app), p: Principal = Depends(require("control"))) -> dict[str, Any]:
    t = app.tasks.create(body.goal, title=body.title, origin=origin_for(p))
    return t.to_dict()


@router.get("/tasks/{task_id}")
async def get_task(task_id: str, app: AppContext = Depends(get_app), p: Principal = Depends(require("status"))) -> dict[str, Any]:
    t = app.tasks.get(task_id)
    if not t:
        raise HTTPException(404, "task not found")
    return t.to_dict()


@router.post("/tasks/{task_id}/cancel")
async def cancel_task(task_id: str, app: AppContext = Depends(get_app), p: Principal = Depends(require("control"))) -> dict[str, Any]:
    return {"ok": await app.tasks.cancel(task_id)}


@router.get("/agents")
async def agents(app: AppContext = Depends(get_app), p: Principal = Depends(require("status"))) -> list[dict[str, Any]]:
    return app.orchestrator.describe_agents()


@router.get("/agents/activity")
async def agent_activity(app: AppContext = Depends(get_app), p: Principal = Depends(require("status")),
                         limit: int = 100) -> list[dict[str, Any]]:
    return app.db.query("SELECT * FROM agent_activity ORDER BY id DESC LIMIT ?", (min(limit, 1000),))


@router.get("/tools")
async def tools(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> list[dict[str, Any]]:
    return app.tools.describe()


class ToolRun(BaseModel):
    args: dict[str, Any] = Field(default_factory=dict)


@router.post("/tools/{name}")
async def tool_run(name: str, body: ToolRun, app: AppContext = Depends(get_app), p: Principal = Depends(require("control"))) -> dict[str, Any]:
    """Generic endpoint used by HUD controls. Permission checks still apply."""
    if not app.tools.get(name):
        raise HTTPException(404, f"unknown tool {name}")
    return await run_tool(app, p, name, body.args)


# -------------------------------------------------------------- approvals
class ApprovalIn(BaseModel):
    approved: bool
    remember: str | None = Field(None, pattern="^(task|request|global)$")
    reason: str = ""


@router.get("/approvals")
async def approvals(app: AppContext = Depends(get_app), p: Principal = Depends(require("status"))) -> list[dict[str, Any]]:
    return app.permissions.pending()


@router.get("/approvals/history")
async def approvals_history(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only), limit: int = 100) -> list[dict[str, Any]]:
    return app.db.query("SELECT * FROM approvals ORDER BY created_at DESC LIMIT ?", (min(limit, 1000),))


@router.post("/approvals/{approval_id}")
async def decide(approval_id: str, body: ApprovalIn, app: AppContext = Depends(get_app),
                 p: Principal = Depends(require("status"))) -> dict[str, Any]:
    if not p.is_owner and "approve" not in p.scopes:
        raise HTTPException(403, "this device cannot approve actions")
    ok = app.permissions.resolve(approval_id, body.approved, by=p.name, remember=body.remember, reason=body.reason,
                                 device_scopes=None if p.is_owner else set(p.scopes))
    if not ok:
        raise HTTPException(409, "approval not pending, or this device may not approve it (high-risk approvals are laptop-only)")
    return {"ok": True}


@router.get("/permissions/grants")
async def grants(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> list[dict[str, Any]]:
    return app.permissions.list_grants()


@router.delete("/permissions/grants/{grant_id}")
async def revoke_grant(grant_id: int, app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    app.permissions.revoke_grant(grant_id)
    return {"ok": True}


# -------------------------------------------------------------- security
@router.post("/security/emergency-stop")
async def emergency_stop(app: AppContext = Depends(get_app), p: Principal = Depends(require("status"))) -> dict[str, Any]:
    # any authenticated principal may STOP; only the owner may resume
    return await app.emergency_stop("emergency stop button", by=p.name)


@router.post("/security/resume")
async def resume(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    return app.resume(by=p.name)


@router.post("/security/automation")
async def automation(enabled: bool = Body(..., embed=True), app: AppContext = Depends(get_app),
                     p: Principal = Depends(owner_only)) -> dict[str, Any]:
    app.settings.update({"security": {"automation_enabled": enabled}})
    app.audit.record("security.automation_switch", actor="owner", risk="medium", outcome="enabled" if enabled else "disabled")
    app.bus.publish("system.automation", {"enabled": enabled})
    return {"automation_enabled": enabled}


@router.get("/security/audit")
async def audit(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only), limit: int = 200, offset: int = 0,
                action: str = "", risk: str = "") -> list[dict[str, Any]]:
    return app.audit.list(min(limit, 1000), offset, action, risk)


@router.post("/security/analyze-command")
async def analyze_command(command: str = Body(..., embed=True), app: AppContext = Depends(get_app),
                          p: Principal = Depends(principal)) -> dict[str, Any]:
    return app.command_policy.analyze(command).to_dict()


@router.post("/security/rotate-owner-token")
async def rotate_token(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    tok = app.auth.rotate_owner_token()
    app.audit.record("auth.owner_token_rotated", actor="owner", risk="high")
    return {"token": tok}


# -------------------------------------------------------------- settings
@router.get("/settings")
async def get_settings(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    return {"settings": app.settings.as_dict(), "schema": Settings.model_json_schema()}


@router.patch("/settings")
async def patch_settings(patch: dict[str, Any] = Body(...), app: AppContext = Depends(get_app),
                         p: Principal = Depends(owner_only)) -> dict[str, Any]:
    try:
        new = app.settings.update(patch)
    except Exception as exc:
        raise HTTPException(422, f"invalid settings: {exc}")
    app.audit.record("settings.update", actor="owner", risk="medium", detail={"sections": list(patch)})
    return {"settings": new.model_dump(mode="json")}


class SecretIn(BaseModel):
    name: str = Field(..., pattern=r"^[A-Za-z0-9_.\-]{1,100}$")
    value: str = Field(..., min_length=1, max_length=10000)


@router.get("/secrets")
async def list_secrets(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    return {"secrets": app.credentials.list(), "available": app.credentials.available, "error": app.credentials.error}


@router.post("/secrets")
async def set_secret(body: SecretIn, app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    app.credentials.set(body.name, body.value.strip())
    app.audit.record("secrets.set", actor="owner", target=body.name, risk="high")
    if body.name == "OPENAI_API_KEY":
        app.state.set_status("ai", "ok", f"model {app.llm.model()} (key updated)")
    return {"ok": True}


@router.delete("/secrets/{name}")
async def delete_secret(name: str, app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    ok = app.credentials.delete(name)
    app.audit.record("secrets.delete", actor="owner", target=name, risk="high")
    return {"ok": ok}


@router.get("/ai/models")
async def ai_models(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    from jarvis.ai.provider import AIUnavailable

    try:
        return {"models": await app.llm.list_models(), "current": app.llm.model()}
    except AIUnavailable as exc:
        raise HTTPException(503, exc.message)


@router.post("/ai/test")
async def ai_test(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    from jarvis.ai.provider import AIUnavailable

    try:
        res = await app.llm.test_connection()
        app.state.set_status("ai", "ok", f"model {res['model']} responding ({res['latency_ms']} ms)")
        return res
    except AIUnavailable as exc:
        app.state.set_status("ai", "error", exc.message)
        return {"ok": False, "error": exc.message, "kind": exc.kind}


@router.get("/ai/usage")
async def ai_usage(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    return app.llm.usage_summary()


# --------------------------------------------------------- notifications
@router.get("/notifications")
async def notifications(app: AppContext = Depends(get_app), p: Principal = Depends(require("status")), limit: int = 100,
                        unread: bool = False) -> list[dict[str, Any]]:
    return app.notifications.list(min(limit, 500), unread)


@router.post("/notifications/read")
async def notifications_read(ids: list[int] | None = Body(None, embed=True), app: AppContext = Depends(get_app),
                             p: Principal = Depends(require("status"))) -> dict[str, Any]:
    return {"updated": app.notifications.mark_read(ids)}


@router.delete("/notifications")
async def notifications_clear(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    return {"deleted": app.notifications.clear()}


# ---------------------------------------------------------------- system
@router.get("/system/metrics")
async def metrics(app: AppContext = Depends(get_app), p: Principal = Depends(require("status"))) -> dict[str, Any]:
    return app.monitor.snapshot()


@router.get("/system/processes")
async def processes(sort: str = "memory", limit: int = 25, app: AppContext = Depends(get_app),
                    p: Principal = Depends(require("status"))) -> list[dict[str, Any]]:
    return await app.monitor.top_processes(sort, min(limit, 200))


@router.get("/system/services")
async def services(scope: str = "user", state: str = "", app: AppContext = Depends(get_app),
                   p: Principal = Depends(require("status"))) -> dict[str, Any]:
    return {"services": await app.monitor.list_services(user=scope == "user", state=state),
            "failed": await app.monitor.systemd_failed()}


@router.get("/system/docker")
async def docker(app: AppContext = Depends(get_app), p: Principal = Depends(require("status"))) -> dict[str, Any]:
    return await app.monitor.docker()


@router.get("/system/usb")
async def usb(app: AppContext = Depends(get_app), p: Principal = Depends(require("status"))) -> dict[str, Any]:
    return await app.monitor.usb_storage()


@router.get("/system/network")
async def network(app: AppContext = Depends(get_app), p: Principal = Depends(require("status"))) -> dict[str, Any]:
    return {"interfaces": await app.monitor.network_interfaces(), "listening": await app.monitor.listening_ports()}


@router.get("/system/history")
async def history(key: str = "cpu", hours: float = 24, app: AppContext = Depends(get_app),
                  p: Principal = Depends(require("status"))) -> list[dict[str, Any]]:
    return app.db.query("SELECT ts, value FROM metrics WHERE key=? AND ts>? ORDER BY ts", (key, time.time() - hours * 3600))


@router.get("/system/logs")
async def jarvis_logs(lines: int = 200, app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> list[str]:
    return tail_log(app.paths.logs / "jarvis.log", min(lines, 2000))


@router.post("/system/shutdown")
async def shutdown(request: Request, app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    app.audit.record("system.shutdown_requested", actor="owner")
    server = getattr(request.app.state, "server_controller", None)
    if server:
        asyncio.get_running_loop().call_later(1.5, server.request_stop)
    return {"ok": True, "message": "JARVIS is shutting down"}


# -------------------------------------------------------------- desktop
@router.get("/desktop/info")
async def desktop_info(app: AppContext = Depends(get_app), p: Principal = Depends(require("status"))) -> dict[str, Any]:
    return {**app.desktop.redetect().to_dict(), "atspi": app.atspi.status()}


@router.get("/desktop/apps")
async def desktop_apps(q: str = "", app: AppContext = Depends(get_app), p: Principal = Depends(require("status"))) -> list[dict[str, Any]]:
    if q:
        return [a.to_dict() for _, a in app.desktop.apps.search(q, 30)]
    return [a.to_dict() for a in app.desktop.apps.all()]


@router.get("/desktop/screenshot/{name}")
async def screenshot_file(name: str, app: AppContext = Depends(get_app), p: Principal = Depends(require("status"))) -> FileResponse:
    path = (app.paths.screenshots / name).resolve()
    if path.parent != app.paths.screenshots.resolve() or not path.exists() or path.suffix != ".png":
        raise HTTPException(404, "not found")
    return FileResponse(path, media_type="image/png")


# ------------------------------------------------------------- terminal
@router.get("/terminal/running")
async def term_running(app: AppContext = Depends(get_app), p: Principal = Depends(require("status"))) -> dict[str, Any]:
    return {"running": app.terminal.list_running(), "history": app.terminal.history[-50:]}


@router.post("/terminal/{run_id}/cancel")
async def term_cancel(run_id: str, app: AppContext = Depends(get_app), p: Principal = Depends(require("control"))) -> dict[str, Any]:
    return {"ok": await app.terminal.cancel(run_id)}


# ---------------------------------------------------------------- files
@router.get("/files/list")
async def files_list(path: str = "~", hidden: bool = False, app: AppContext = Depends(get_app),
                     p: Principal = Depends(owner_only)) -> dict[str, Any]:
    try:
        return app.files.list_dir(path, show_hidden=hidden)
    except (FileNotFoundError, NotADirectoryError, PermissionError, ValueError) as exc:
        raise HTTPException(400, str(exc))


@router.get("/files/cleanup-reports")
async def cleanup_reports(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> list[dict[str, Any]]:
    return app.files.list_reports()


@router.get("/files/cleanup-reports/{report_id}")
async def cleanup_report(report_id: str, app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    r = app.files.get_report(report_id)
    if not r:
        raise HTTPException(404, "report not found")
    return r


# -------------------------------------------------------------- projects
@router.get("/projects")
async def projects(app: AppContext = Depends(get_app), p: Principal = Depends(require("status"))) -> list[dict[str, Any]]:
    return app.projects.list()


@router.get("/projects/{ident}")
async def project(ident: str, app: AppContext = Depends(get_app), p: Principal = Depends(require("status"))) -> dict[str, Any]:
    try:
        ov = app.projects.overview(ident)
    except KeyError as exc:
        raise HTTPException(404, str(exc))
    ov["git"] = await app.projects.git_status(ov["project"]["path"])
    return ov


@router.delete("/projects/{ident}")
async def remove_project(ident: str, app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    ok = app.projects.remove(ident)
    app.refresh_protected_projects()
    return {"ok": ok}


# ------------------------------------------------------------------ bots
@router.get("/bots")
async def bots(app: AppContext = Depends(get_app), p: Principal = Depends(require("status"))) -> list[dict[str, Any]]:
    return await app.bots.status_all()


@router.get("/bots/{ident}/logs")
async def bot_logs(ident: str, lines: int = 200, app: AppContext = Depends(get_app),
                   p: Principal = Depends(require("status"))) -> dict[str, Any]:
    try:
        return await app.bots.logs(ident, min(lines, 2000))
    except KeyError as exc:
        raise HTTPException(404, str(exc))


@router.get("/bots/{ident}/events")
async def bot_events(ident: str, app: AppContext = Depends(get_app), p: Principal = Depends(require("status"))) -> list[dict[str, Any]]:
    try:
        return app.bots.events(ident, 100)
    except KeyError as exc:
        raise HTTPException(404, str(exc))


@router.delete("/bots/{ident}")
async def remove_bot(ident: str, app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    return {"ok": app.bots.remove(ident)}


# ---------------------------------------------------------------- memory
class MemoryIn(BaseModel):
    content: str
    kind: str = "fact"
    project: str = ""
    tags: list[str] = Field(default_factory=list)
    importance: int = 3
    pinned: bool = False


@router.get("/memory")
async def memory_list(q: str = "", kind: str = "", project: str = "", limit: int = 200, app: AppContext = Depends(get_app),
                      p: Principal = Depends(owner_only)) -> dict[str, Any]:
    return {"items": app.memory.list(kind=kind, project=project, limit=min(limit, 1000), q=q), "stats": app.memory.stats()}


@router.post("/memory")
async def memory_add(body: MemoryIn, app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    from jarvis.services.memory import SecretRefused

    try:
        return app.memory.add(body.content, body.kind, body.project, body.tags, body.importance, "user", body.pinned)
    except (SecretRefused, ValueError) as exc:
        raise HTTPException(422, str(exc))


@router.patch("/memory/{mid}")
async def memory_update(mid: int, body: dict[str, Any] = Body(...), app: AppContext = Depends(get_app),
                        p: Principal = Depends(owner_only)) -> dict[str, Any]:
    try:
        return app.memory.update(mid, **body)
    except (KeyError, ValueError) as exc:
        raise HTTPException(422, str(exc))


@router.delete("/memory/{mid}")
async def memory_delete(mid: int, app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    return {"ok": app.memory.delete(mid)}


@router.get("/memory/export")
async def memory_export(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> JSONResponse:
    return JSONResponse(app.memory.export(), headers={"Content-Disposition": "attachment; filename=jarvis-memory.json"})


@router.post("/memory/import")
async def memory_import(data: dict[str, Any] = Body(...), app: AppContext = Depends(get_app),
                        p: Principal = Depends(owner_only)) -> dict[str, Any]:
    return app.memory.import_(data)


# ----------------------------------------------------------------- voice
@router.get("/voice/status")
async def voice_status(app: AppContext = Depends(get_app), p: Principal = Depends(require("status"))) -> dict[str, Any]:
    return app.voice.status()


@router.get("/voice/devices")
async def voice_devices(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    from jarvis.services.voice import audio

    return await asyncio.to_thread(audio.list_input_devices)


@router.get("/voice/diagnostics")
async def voice_diag(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    from jarvis.services.voice import audio

    return await asyncio.to_thread(audio.diagnostics)


@router.post("/voice/test-mic")
async def voice_test(seconds: float = Body(3.0, embed=True), app: AppContext = Depends(get_app),
                     p: Principal = Depends(owner_only)) -> dict[str, Any]:
    return await app.voice.test_microphone(max(1.0, min(seconds, 10.0)))


@router.get("/voice/test-mic/sample")
async def voice_sample(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> FileResponse:
    f = app.paths.tmp / "mic-test.wav"
    if not f.exists():
        raise HTTPException(404, "no sample recorded yet")
    return FileResponse(f, media_type="audio/wav")


@router.post("/voice/start")
async def voice_start(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    if not app.settings.current.voice.enabled:
        app.settings.update({"voice": {"enabled": True}})
        await asyncio.sleep(0.2)
    return await app.voice.restart()


@router.post("/voice/stop")
async def voice_stop(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    await app.voice.stop()
    return app.voice.status()


@router.post("/voice/ptt/{action}")
async def voice_ptt(action: str, app: AppContext = Depends(get_app), p: Principal = Depends(require("voice"))) -> dict[str, Any]:
    if action == "start":
        return app.voice.ptt_start()
    if action == "stop":
        return app.voice.ptt_stop()
    if action == "toggle":
        return app.voice.toggle_listen()
    raise HTTPException(404, "unknown action")


@router.post("/voice/interrupt")
async def voice_interrupt(app: AppContext = Depends(get_app), p: Principal = Depends(require("voice"))) -> dict[str, Any]:
    return {"interrupted": app.voice.interrupt_speech()}


@router.post("/voice/speak")
async def voice_speak(text: str = Body(..., embed=True), app: AppContext = Depends(get_app),
                      p: Principal = Depends(owner_only)) -> dict[str, Any]:
    return await app.voice.speak(text)


@router.post("/voice/tts")
async def voice_tts(text: str = Body(..., embed=True), app: AppContext = Depends(get_app),
                    p: Principal = Depends(require("voice"))) -> Response:
    """Synthesize speech and return audio (used by remote/iPhone clients)."""
    try:
        data, mime = await app.voice.synthesize_bytes(text[:3000])
    except Exception as exc:
        raise HTTPException(503, str(exc))
    return Response(data, media_type=mime)


@router.post("/voice/transcribe")
async def voice_transcribe(file: UploadFile = File(...), app: AppContext = Depends(get_app),
                           p: Principal = Depends(require("voice"))) -> dict[str, Any]:
    data = await file.read()
    if len(data) > 25 * 1024 * 1024:
        raise HTTPException(413, "audio too large")
    try:
        text = await app.voice.transcribe_bytes(data, file.filename or "audio.webm")
    except Exception as exc:
        raise HTTPException(503, str(exc))
    return {"text": text}


# --------------------------------------------------------------- plugins
@router.get("/plugins")
async def plugins(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> list[dict[str, Any]]:
    return await app.plugins.list()


@router.post("/plugins/{name}/enabled")
async def plugin_enable(name: str, enabled: bool = Body(..., embed=True), app: AppContext = Depends(get_app),
                        p: Principal = Depends(owner_only)) -> dict[str, Any]:
    try:
        pl = app.plugins.set_enabled(name, enabled)
    except KeyError as exc:
        raise HTTPException(404, str(exc))
    app.audit.record("plugin.toggle", actor="owner", target=name, outcome="enabled" if enabled else "disabled")
    return await app.plugins.health(pl.manifest.name)


@router.post("/plugins/{name}/config")
async def plugin_config(name: str, config: dict[str, Any] = Body(...), app: AppContext = Depends(get_app),
                        p: Principal = Depends(owner_only)) -> dict[str, Any]:
    if name not in app.plugins.plugins:
        raise HTTPException(404, "unknown plugin")
    return {"config": app.plugins.set_config(name, config)}


# --------------------------------------------------------------- updates
@router.get("/updates")
async def updates(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    return {"version": await app.updater.version_info(), "updates": app.updater.list()}


@router.get("/updates/check")
async def updates_check(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    return await app.updater.check_updates()


@router.get("/updates/{uid}")
async def update_get(uid: str, app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    u = app.updater.get(uid)
    if not u:
        raise HTTPException(404, "not found")
    return u


@router.post("/updates/{uid}/reject")
async def update_reject(uid: str, app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    return {"ok": app.updater.reject(uid)}


# --------------------------------------------------------------- backups
@router.get("/backups")
async def backups(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> list[dict[str, Any]]:
    return app.backups.list()


@router.post("/backups/{name}/validate")
async def backup_validate(name: str, app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(app.backups.validate, name)
    except FileNotFoundError:
        raise HTTPException(404, "backup not found")


@router.delete("/backups/{name}")
async def backup_delete(name: str, app: AppContext = Depends(get_app), p: Principal = Depends(owner_only)) -> dict[str, Any]:
    try:
        app.backups.delete(name)
    except (FileNotFoundError, PermissionError) as exc:
        raise HTTPException(400, str(exc))
    app.audit.record("backup.delete", actor="owner", target=name, risk="medium")
    return {"ok": True}


@router.get("/errors")
async def errors(app: AppContext = Depends(get_app), p: Principal = Depends(owner_only), limit: int = 100) -> list[dict[str, Any]]:
    return app.db.query("SELECT * FROM errors ORDER BY ts DESC LIMIT ?", (min(limit, 1000),))
