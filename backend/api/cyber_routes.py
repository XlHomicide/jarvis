"""/api/cyber – Cybersecurity Centre (read-only views).

All actions (running a tool, adding a target to scope, starting/stopping the service) go through the normal tool path
(/api/tools/execute → run_security_tool / cyber_add_target / cyber_service), so the approval policy and audit apply
exactly as everywhere else. These endpoints only read status, scope, tool catalogue, runs and assessments. The
HexStrike server is loopback-only; nothing here exposes it."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from backend.api.app import principal
from core import hexstrike
from modules.manager import manager
from security.auth import Principal

router = APIRouter(prefix="/api/cyber")
Auth = Depends(principal)


@router.get("/overview")
def overview(p: Principal = Auth):
    ok, why = hexstrike.operational()
    return {"operational": ok, "detail": why, "module": manager.health(hexstrike.MODULE_ID),
            "scope": hexstrike.scope(), "catalogue": hexstrike.discover(), "categories": hexstrike.CATEGORIES,
            "runs": hexstrike.runs(25), "assessments": hexstrike.db.query(
                "SELECT id, goal, target, status, created_at FROM hexstrike_assessments ORDER BY id DESC LIMIT 20")}


@router.get("/runs")
def runs(limit: int = 50, p: Principal = Auth):
    return {"runs": hexstrike.runs(limit)}


@router.get("/runs/{rid}")
def run_detail(rid: int, p: Principal = Auth):
    r = hexstrike.run_detail(rid)
    if not r:
        raise HTTPException(404, "No such run")
    return r


@router.get("/assessments/{aid}")
def assessment(aid: int, p: Principal = Auth):
    a = hexstrike.db.one("SELECT * FROM hexstrike_assessments WHERE id=?", (aid,))
    if not a:
        raise HTTPException(404, "No such assessment")
    return {**a, "runs": hexstrike.runs(assessment_id=aid)}
