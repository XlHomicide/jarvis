"""/api/forensics – Digital Forensics Centre (read-only views).

Examinations and evidence collection go through the normal tool path (/api/tools/execute → forensic_*). These
endpoints only read status, cases and compiled reports. All forensic operations are read-only and restricted to the
owner's home directory."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from backend.api.app import principal
from core import forensics
from security.auth import Principal

router = APIRouter(prefix="/api/forensics")
Auth = Depends(principal)


@router.get("/overview")
def overview(p: Principal = Auth):
    return {"tools": forensics.tools_status(), "cases": forensics.list_cases()}


@router.get("/cases/{cid}")
def case(cid: int, p: Principal = Auth):
    try:
        return forensics.case(cid)
    except forensics.ForensicsError as exc:
        raise HTTPException(404, str(exc))


@router.get("/cases/{cid}/report")
def report(cid: int, p: Principal = Auth):
    try:
        return {"report": forensics.report(cid)}
    except forensics.ForensicsError as exc:
        raise HTTPException(404, str(exc))
