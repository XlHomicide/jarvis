"""/api/osint – OSINT Research Centre (read-only views).

All actions (running a collector, creating a case, adding a finding) go through the normal tool path
(/api/tools/execute → osint_* tools), so the approval policy and audit apply exactly as everywhere else. These
endpoints only read the catalogue, cases, runs and compiled reports. Public-information research only."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from backend.api.app import principal
from core import osint
from security.auth import Principal

router = APIRouter(prefix="/api/osint")
Auth = Depends(principal)


@router.get("/overview")
def overview(p: Principal = Auth):
    return {"tools": osint.discover(), "categories": osint.CATEGORIES, "cases": osint.list_cases(),
            "runs": osint.runs(25)}


@router.get("/cases/{cid}")
def case(cid: int, p: Principal = Auth):
    try:
        return osint.case(cid)
    except osint.OsintError as exc:
        raise HTTPException(404, str(exc))


@router.get("/cases/{cid}/report")
def report(cid: int, p: Principal = Auth):
    try:
        return {"report": osint.report(cid)}
    except osint.OsintError as exc:
        raise HTTPException(404, str(exc))


@router.get("/runs/{rid}")
def run_detail(rid: int, p: Principal = Auth):
    r = osint.run_detail(rid)
    if not r:
        raise HTTPException(404, "No such run")
    return r
