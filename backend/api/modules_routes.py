"""/api/modules – status, configuration, lifecycle and per-module management for the Modules section.

Security: every route needs authentication. Remote (iPhone) clients may view status, run checks, change ordinary
settings and disable modules; enabling a module, changing credentials or permission settings (desktop_only
fields), revealing generated passwords and installing/updating software require the desktop. Install/update and
service actions go through the tool registry, so approvals and the audit log apply exactly as for the AI.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.api.app import local_only, principal
from core.orchestration.registry import registry
from modules import manager
from security.auth import Principal
from security.policy import audit

router = APIRouter(prefix="/api/modules")
Auth = Depends(principal)


def _mod(mid: str):
    try:
        return manager.get(mid)
    except KeyError as exc:
        raise HTTPException(404, str(exc))


@router.get("")
async def list_modules(refresh: bool = False, p: Principal = Auth):
    return {"modules": await asyncio.to_thread(manager.summary, refresh),
            "jobs": [{k: v for k, v in j.items() if k not in ("log", "result")} for j in list(manager.jobs.values())[-20:]]}


@router.get("/status")
def cached_status(p: Principal = Auth):
    """Lightweight module states for live displays (HUD): cached health only – never runs a health check
    (some checks launch a browser or a sandbox). Modules not checked yet report 'unchecked'."""
    out = []
    for mid, m in manager.modules.items():
        h = manager._health.get(mid) or {}
        out.append({"id": mid, "name": m.name, "enabled": m.enabled,
                    "status": h.get("status") or ("disabled" if not m.enabled else "unchecked"),
                    "operational": bool(h.get("operational")), "checked_at": h.get("checked_at")})
    return out


@router.get("/resources")
def resources(p: Principal = Auth):
    """Memory headroom and heavy-module state (resource guard, see modules/resources.py)."""
    from modules.resources import snapshot
    return {**snapshot(), "running_heavy": manager.running_heavy()}


@router.get("/jobs/{jid}")
def job(jid: str, p: Principal = Auth):
    j = manager.jobs.get(jid)
    if not j:
        raise HTTPException(404, "no such job")
    return j


@router.get("/{mid}")
async def get_module(mid: str, refresh: bool = False, p: Principal = Auth):
    _mod(mid)
    return next(m for m in await asyncio.to_thread(manager.summary, False) if m["id"] == mid) if not refresh else \
        {**next(m for m in manager.summary(False) if m["id"] == mid), "health": await asyncio.to_thread(manager.health, mid, True)}


@router.post("/{mid}/check")
async def check(mid: str, p: Principal = Auth):
    _mod(mid)
    return await asyncio.to_thread(manager.health, mid, True)


class EnableIn(BaseModel):
    enabled: bool


@router.post("/{mid}/enable")
def enable(mid: str, body: EnableIn, p: Principal = Auth):
    m = _mod(mid)
    if body.enabled and not p.is_local:
        raise HTTPException(403, "Enabling a module is only possible from the desktop app.")
    m.set_enabled(body.enabled)
    manager.invalidate(mid)
    audit(p, f"module.{'enable' if body.enabled else 'disable'}", {"module": mid}, "ok", None, "modules", "moderate")
    # the AI model selection is never changed behind the owner's back: if Ollama was selected, chats now say
    # plainly that Ollama is disabled until the owner picks another model.
    return manager.health(mid, True)


class ConfigIn(BaseModel):
    values: dict


@router.put("/{mid}/config")
def configure(mid: str, body: ConfigIn, p: Principal = Auth):
    m = _mod(mid)
    fields = {f.key: f for f in m.fields}
    for k in body.values:
        f = fields.get(k)
        if not f:
            raise HTTPException(400, f"Unknown setting '{k}'")
        if (f.secret or f.desktop_only) and not p.is_local:
            raise HTTPException(403, f"'{f.label}' can only be changed from the desktop app.")
    try:
        m.set_cfg(body.values)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    manager.invalidate(mid)
    audit(p, "module.configure", {"module": mid, "keys": sorted(body.values)}, "ok", None, "modules", "moderate")
    return {"config": m.public_config(), "health": manager.health(mid, True)}


@router.post("/{mid}/install")
def install(mid: str, p: Principal = Auth):
    _mod(mid)
    return registry.execute("module_install", {"module": mid}, p)


@router.post("/{mid}/update")
def update(mid: str, p: Principal = Auth):
    _mod(mid)
    return registry.execute("module_update", {"module": mid}, p)


class ServiceIn(BaseModel):
    action: str


@router.post("/{mid}/service")
def service(mid: str, body: ServiceIn, p: Principal = Auth):
    _mod(mid)
    if body.action not in ("start", "stop", "restart"):
        raise HTTPException(400, "action must be start, stop or restart")
    return registry.execute("module_service", {"module": mid, "action": body.action}, p)


@router.post("/{mid}/launch")
def launch(mid: str, p: Principal = Auth):
    """Open a desktop-app module's window – through its registry tool, so it is audited and permission-checked."""
    m = _mod(mid)
    if not m.launch_tool:
        raise HTTPException(400, f"{m.name} has no window to open")
    return registry.execute(m.launch_tool, {}, p)


@router.post("/{mid}/selftest")
def selftest(mid: str, p: Principal = Auth):
    _mod(mid)
    from modules.admin import run_selftest
    ok, why = manager.available(mid)
    if not ok:
        return {"ok": False, "detail": why}
    if not p.is_local:  # remote: same approval rules as the AI tool
        return registry.execute("module_selftest", {"module": mid}, p)
    return manager.run_job(mid, "selftest", p, lambda progress: run_selftest(mid))


@router.get("/{mid}/owner-password")
def owner_password(mid: str, p: Principal = Depends(local_only)):
    from security.secrets import secret_store
    _mod(mid)
    pw = secret_store.get(f"module.{mid}.owner_password")
    if not pw:
        raise HTTPException(404, "No generated owner password for this module")
    audit(p, "module.reveal_password", {"module": mid}, "ok", None, "modules", "moderate")
    return {"password": pw}


# ------------------------------------------------------------------ Mem0 memory management
@router.get("/mem0/memories")
async def mem0_list(q: str = "", p: Principal = Auth):
    ok, why = manager.available("mem0")
    if not ok:
        raise HTTPException(409, why)
    m = manager.get("mem0")
    return await asyncio.to_thread(m.search, q, 50) if q else await asyncio.to_thread(m.all)


class MemIn(BaseModel):
    text: str


@router.post("/mem0/memories")
def mem0_add(body: MemIn, p: Principal = Auth):
    return registry.execute("ltm_add", {"text": body.text}, p)


@router.put("/mem0/memories/{mem_id}")
def mem0_update(mem_id: str, body: MemIn, p: Principal = Auth):
    return registry.execute("ltm_update", {"id": mem_id, "text": body.text}, p)


@router.delete("/mem0/memories/{mem_id}")
def mem0_delete(mem_id: str, p: Principal = Auth):
    return registry.execute("ltm_delete", {"id": mem_id}, p)


@router.get("/mem0/memories/{mem_id}/history")
def mem0_history(mem_id: str, p: Principal = Auth):
    return manager.get("mem0").history(mem_id)


# ------------------------------------------------------------------ Ollama models
@router.get("/ollama/models")
def ollama_models(p: Principal = Auth):
    ok, why = manager.available("ollama")
    if not ok:
        raise HTTPException(409, why)
    return manager.get("ollama").models()


class PullIn(BaseModel):
    model: str


@router.post("/ollama/pull")
def ollama_pull(body: PullIn, p: Principal = Auth):
    ok, why = manager.available("ollama")
    if not ok:
        raise HTTPException(409, why)
    risk = registry.tools["ollama_pull_model"].assess({})[0]
    from security.policy import needs_approval
    if needs_approval(risk, p):
        return registry.execute("ollama_pull_model", {"model": body.model}, p)
    m = manager.get("ollama")
    return manager.run_job("ollama", "pull", p, lambda progress: m.pull(body.model, progress))
