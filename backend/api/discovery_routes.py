"""/api/discovery – module discovery, dependency status, install, verify, rollback. Installs are desktop-only."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.api.app import local_only, principal
from core import module_discovery as md
from security.auth import Principal
from security.policy import audit

router = APIRouter(prefix="/api/discovery")
Auth = Depends(principal)


@router.get("/scan")
async def scan(p: Principal = Auth):
    return await asyncio.to_thread(md.scan)


@router.get("/history")
def history(p: Principal = Auth):
    return md.history()


@router.get("/jobs/{jid}")
def job(jid: str, p: Principal = Auth):
    j = md.JOBS.get(jid)
    if not j:
        raise HTTPException(404, "no such job")
    return j


@router.get("/script")
def script(path: str, p: Principal = Auth):
    try:
        return {"path": path, "content": md.read_script(path)}
    except (ValueError, OSError) as exc:
        raise HTTPException(400, str(exc))


class InstallIn(BaseModel):
    manifest: str
    only: list[str] | None = None


@router.post("/install")
def install(body: InstallIn, p: Principal = Depends(local_only)):
    try:
        r = md.install(body.manifest, body.only)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(p, "discovery.install", body.model_dump(), "ok", r, "modules", "dangerous")
    return r


@router.post("/rollback/{iid}")
def rollback(iid: int, p: Principal = Depends(local_only)):
    try:
        r = md.rollback(iid)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(p, "discovery.rollback", {"id": iid}, "ok", r, "modules", "dangerous")
    return r
