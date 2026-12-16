"""/api/city – real-state snapshot for the City view, agent pause/resume, agent logs. Module actions reuse /api/modules."""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.api.app import local_only, principal
from backend.services import kv
from core import city
from core.orchestration.registry import registry
from security.auth import Principal
from security.policy import audit

router = APIRouter(prefix="/api/city")
Auth = Depends(principal)


@router.get("/dialogue")
async def get_dialogue(p: Principal = Auth):
    """Cached AI-written NPC dialogue (served from the database; the model is never called when an NPC speaks)."""
    from core import city_dialogue
    return await asyncio.to_thread(city_dialogue.cached)


@router.post("/dialogue/generate")
async def gen_dialogue(p: Principal = Auth):
    """Optionally ask the configured AI provider for more NPC dialogue – one background request, rate-limited, plain text only."""
    from core import city_dialogue
    return await asyncio.to_thread(city_dialogue.generate)


@router.get("/status")
async def get_status(fresh: bool = False, p: Principal = Auth):
    """One real status per application building (JARVIS City)."""
    return await asyncio.to_thread(city.app_status, fresh)


@router.get("")
async def get_city(fresh: bool = False, p: Principal = Auth):
    return await asyncio.to_thread(city.snapshot, fresh)


@router.get("/agents/{key}/activity")
def activity(key: str, p: Principal = Auth):
    try:
        return city.agent_activity(key)
    except KeyError as exc:
        raise HTTPException(404, str(exc))


@router.post("/agents/{key}/pause")
def pause(key: str, p: Principal = Depends(local_only)):
    try:
        registry.set_agent_paused(key, True)
    except KeyError as exc:
        raise HTTPException(404, str(exc))
    audit(p, "agent.pause", {"agent": key}, "ok", None, "system", "moderate")
    return {"agent": key, "paused": True}


@router.post("/agents/{key}/resume")
def resume(key: str, p: Principal = Depends(local_only)):
    try:
        registry.set_agent_paused(key, False)
    except KeyError as exc:
        raise HTTPException(404, str(exc))
    audit(p, "agent.resume", {"agent": key}, "ok", None, "system", "moderate")
    return {"agent": key, "paused": False}


class CitySettingsIn(BaseModel):
    settings: dict[str, Any]


@router.get("/settings")
def get_city_settings(p: Principal = Auth):
    """City settings as last saved from *any* device (own-user preference, not secret)."""
    return {"settings": kv.get("city_settings", None)}


@router.put("/settings")
def put_city_settings(body: CitySettingsIn, p: Principal = Auth):
    kv.set("city_settings", body.settings)
    return {"ok": True}
