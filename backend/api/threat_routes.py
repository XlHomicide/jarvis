"""/api/threat – Threat Intelligence Centre (read-only views).

Analysis and rule management go through the normal tool path (/api/tools/execute → ti_*). These endpoints only read
status and stored detection rules."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from backend.api.app import principal
from core import threatintel as ti
from security.auth import Principal

router = APIRouter(prefix="/api/threat")
Auth = Depends(principal)


@router.get("/overview")
def overview(p: Principal = Auth):
    return {"status": ti.status(), "rules": ti.rules()}


@router.get("/rules/{rid}")
def rule(rid: int, p: Principal = Auth):
    r = ti.rule(rid)
    if not r:
        raise HTTPException(404, "No such rule")
    return r
