"""/api/research – Research & Data Intelligence Centre (read-only views).

Creating projects, adding sources and running data/text/PDF analysis go through the normal tool path
(/api/tools/execute → research_*). These endpoints only read status, projects and compiled reports."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from backend.api.app import principal
from core import research
from security.auth import Principal

router = APIRouter(prefix="/api/research")
Auth = Depends(principal)


@router.get("/overview")
def overview(p: Principal = Auth):
    return {"status": research.status(), "projects": research.list_projects()}


@router.get("/projects/{pid}")
def project(pid: int, p: Principal = Auth):
    try:
        return research.project(pid)
    except research.ResearchError as exc:
        raise HTTPException(404, str(exc))


@router.get("/projects/{pid}/report")
def report(pid: int, p: Principal = Auth):
    try:
        return {"report": research.report(pid)}
    except research.ResearchError as exc:
        raise HTTPException(404, str(exc))
