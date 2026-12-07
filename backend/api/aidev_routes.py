"""/api/aidev – AI Development Centre (read-only views).

Project analysis and actions go through the normal tool path (/api/tools/execute → aidev_* and the existing developer_*
tools). This endpoint only reads the capability overview."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.api.app import principal
from core import aidev
from security.auth import Principal

router = APIRouter(prefix="/api/aidev")
Auth = Depends(principal)


@router.get("/overview")
def overview(p: Principal = Auth):
    return aidev.capability_overview()
