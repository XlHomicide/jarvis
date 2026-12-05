"""/api/google – connect / disconnect the owner's Google account (desktop only) and show its status.
The Google tools themselves go through the tool registry (modules/google_workspace.py)."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException

from backend.api.app import local_only, principal
from modules.base import ModuleError
from modules.google_workspace import SCOPES, google
from security.auth import Principal
from security.policy import audit

router = APIRouter(prefix="/api/google")


@router.get("")
async def status(p: Principal = Depends(principal)):
    installed, why = google.check_installed()
    acct = await asyncio.to_thread(google.account) if installed else {"connected": False}
    st = {k: v for k, v in google.connect_state.items() if k != "url"}
    return {"enabled": google.enabled, "installed": installed, "detail": why, **acct, "connect": st,
            "scopes": [s.rsplit("/", 1)[-1] for s in SCOPES]}


@router.post("/connect")
async def connect(p: Principal = Depends(local_only)):
    try:
        res = await asyncio.to_thread(google.connect)
    except ModuleError as exc:
        raise HTTPException(409, str(exc))
    audit(p, "google.connect", {}, "started", None, "google", "moderate")
    return res


@router.post("/disconnect")
async def disconnect(p: Principal = Depends(local_only)):
    res = await asyncio.to_thread(google.disconnect)
    audit(p, "google.disconnect", res, "ok", None, "google", "moderate")
    return res
