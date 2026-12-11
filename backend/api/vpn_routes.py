"""/api/vpn – VPN manager. Control actions go through the tool registry (risk rules + audit), reads are direct.
Importing/removing configs is desktop-only: a remote client must never be able to install a tunnel on this computer."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from pydantic import BaseModel

from backend.api.app import local_only, principal
from core import vpn
from core.orchestration.registry import registry
from security.auth import Principal
from security.policy import audit

router = APIRouter(prefix="/api/vpn")
Auth = Depends(principal)


@router.get("/status")
async def status(ip: bool = True, p: Principal = Auth):
    return await asyncio.to_thread(vpn.status, ip)


@router.get("/profiles")
async def profiles(p: Principal = Auth):
    try:
        return await asyncio.to_thread(vpn.profiles)
    except vpn.VpnError as exc:
        raise HTTPException(409, str(exc))


@router.get("/history")
def history(p: Principal = Auth):
    return vpn.history()


@router.get("/diagnose")
async def diagnose(profile: str | None = None, p: Principal = Auth):
    return await asyncio.to_thread(vpn.diagnose, profile)


@router.get("/dns-check")
async def dns_check(p: Principal = Auth):
    return await asyncio.to_thread(vpn.dns_leak_check)


class ProfileIn(BaseModel):
    profile: str


@router.post("/connect")
async def connect(body: ProfileIn, p: Principal = Auth):
    return await asyncio.to_thread(registry.execute, "vpn_connect", {"profile": body.profile}, p)


@router.post("/disconnect")
async def disconnect(p: Principal = Auth):
    return await asyncio.to_thread(registry.execute, "vpn_disconnect", {}, p)


@router.post("/reconnect")
async def reconnect(p: Principal = Auth):
    return await asyncio.to_thread(registry.execute, "vpn_reconnect", {}, p)


@router.post("/favourite")
def favourite(body: ProfileIn, p: Principal = Auth):
    try:
        return {"favourites": vpn.toggle_favourite(body.profile)}
    except vpn.VpnError as exc:
        raise HTTPException(404, str(exc))


class AutoIn(BaseModel):
    profile: str
    on: bool


@router.post("/autoconnect")
def autoconnect(body: AutoIn, p: Principal = Depends(local_only)):
    try:
        r = vpn.set_autoconnect(body.profile, body.on)
    except vpn.VpnError as exc:
        raise HTTPException(400, str(exc))
    audit(p, "vpn.autoconnect", body.model_dump(), "ok", None, "vpn", "moderate")
    return r


@router.post("/import")
async def import_config(file: UploadFile = File(...), p: Principal = Depends(local_only)):
    raw = await file.read()
    if len(raw) > 512_000:
        raise HTTPException(413, "Config too large")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(400, "Config is not UTF-8 text")
    try:
        r = await asyncio.to_thread(vpn.import_config, file.filename or "vpn.conf", text)
    except vpn.VpnError as exc:
        audit(p, "vpn.import", {"file": file.filename}, "error", str(exc), "vpn", "moderate")
        raise HTTPException(400, str(exc))
    audit(p, "vpn.import", {"file": file.filename}, "ok", None, "vpn", "moderate")
    return r


@router.delete("/profiles/{name}")
def remove(name: str, p: Principal = Depends(local_only)):
    try:
        r = vpn.remove_profile(name)
    except vpn.VpnError as exc:
        raise HTTPException(400, str(exc))
    audit(p, "vpn.remove", {"profile": name}, "ok", None, "vpn", "dangerous")
    return r
