"""/api/sideapps – the Side Applications workspace (BO2 PS4 Injector, Arise Outfit RTM).

Each app is the owner's own program, run unchanged as its own process with its own window, settings and logs.
JARVIS shows its real state, logs, settings and diagnostics and can open, bring to front or close it.
Viewing works from any signed-in device; opening/closing apps and probing the console act on this computer and the
home network, so they need the desktop app. Opening goes through the tool registry (audit log, permission policy).
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException

from backend.api.app import local_only, principal
from core.orchestration.registry import registry
from modules import manager, ps4_tools
from security.auth import Principal
from security.policy import audit

router = APIRouter(prefix="/api/sideapps")
Auth = Depends(principal)
APPS = {"bo2-injector": ps4_tools.bo2, "arise-rtm": ps4_tools.arise}


def _app(aid: str):
    if aid not in APPS:
        raise HTTPException(404, f"Unknown side application '{aid}'")
    return APPS[aid]


def _summary(m) -> dict:
    return {"id": m.id, "name": m.name, "description": m.description, "enabled": m.enabled, "version": m.version(),
            "path": str(m.path()), "homepage": m.homepage, "requirements": m.requirements, **m.app_state()}


@router.get("")
async def list_apps(p: Principal = Auth):
    return await asyncio.gather(*(asyncio.to_thread(_summary, m) for m in APPS.values()))


@router.get("/{aid}")
async def app_detail(aid: str, p: Principal = Auth):
    m = _app(aid)
    summary, settings = await asyncio.gather(asyncio.to_thread(_summary, m), asyncio.to_thread(m.app_settings))
    return {**summary, "settings": settings}


@router.get("/{aid}/logs")
async def app_logs(aid: str, lines: int = 300, p: Principal = Auth):
    return await asyncio.to_thread(_app(aid).logs, max(10, min(lines, 2000)))


@router.post("/{aid}/open")
async def app_open(aid: str, p: Principal = Depends(local_only)):
    m = _app(aid)
    if not m.enabled:
        raise HTTPException(409, f"{m.name} is disabled – enable it in Modules first.")
    res = await asyncio.to_thread(registry.execute, m.launch_tool, {}, p)
    manager.invalidate(aid)
    return res


@router.post("/{aid}/stop")
async def app_stop(aid: str, p: Principal = Depends(local_only)):
    m = _app(aid)
    res = await asyncio.to_thread(m.stop)
    audit(p, "sideapp.stop", {"app": aid}, "ok" if res.get("stopped") else "failed", None, "ps4_tools", "moderate")
    manager.invalidate(aid)
    return res


@router.post("/{aid}/focus")
async def app_focus(aid: str, p: Principal = Depends(local_only)):
    return await asyncio.to_thread(_app(aid).focus)


@router.post("/{aid}/diagnose")
async def app_diagnose(aid: str, p: Principal = Depends(local_only)):
    m = _app(aid)
    res = await asyncio.to_thread(m.diagnose)
    audit(p, "sideapp.diagnose", {"app": aid}, "ok", None, "ps4_tools", "safe")
    return res
