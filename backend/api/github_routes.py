"""/api/github – GitHub Repository Manager (read-only views).

Searching and assessing happen through the normal tool path (/api/tools/execute → gh_*), but because every GitHub
operation here is a read-only API GET that clones/executes nothing, these endpoints may also read directly for the UI.
Saved assessments come from the github_assessments table."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from backend.api.app import principal
from core import github_repos as gh
from security.auth import Principal

router = APIRouter(prefix="/api/github")
Auth = Depends(principal)


@router.get("/overview")
def overview(p: Principal = Auth):
    return {"saved": gh.saved(), "rate_limit": gh.rate_limit()}


@router.get("/search")
def search(q: str, limit: int = 10, p: Principal = Auth):
    try:
        return {"query": q, "results": gh.search(q, limit)}
    except gh.GithubError as exc:
        raise HTTPException(400, str(exc))


@router.get("/assess")
def assess(repo: str, p: Principal = Auth):
    try:
        return gh.assess(repo)
    except gh.GithubError as exc:
        raise HTTPException(400, str(exc))


@router.get("/readme")
def readme(repo: str, p: Principal = Auth):
    try:
        return {"repo": repo, "readme": gh.readme(repo)}
    except gh.GithubError as exc:
        raise HTTPException(400, str(exc))


@router.get("/assessments/{aid}")
def assessment(aid: int, p: Principal = Auth):
    row = gh.saved_detail(aid)
    if not row:
        raise HTTPException(404, "No such assessment")
    return row
