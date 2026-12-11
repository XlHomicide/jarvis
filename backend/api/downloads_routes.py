"""/api/downloads – the Downloads panel: live list, pause/resume/cancel/retry.

Starting a download goes through the tool registry (``download_file``), so the usual approval/audit rules apply.
Pause/resume/cancel/retry are control actions on a download already running (or already approved to run), so they
act directly here, same as stopping a background job – they are recorded in the audit log all the same.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.api.app import principal
from core import downloads
from security.auth import Principal
from security.policy import audit

router = APIRouter(prefix="/api/downloads")
Auth = Depends(principal)


@router.get("")
def list_downloads(limit: int = 50, p: Principal = Auth):
    return downloads.recent(limit)


@router.get("/{did}")
def get_download(did: int, p: Principal = Auth):
    try:
        return downloads.get(did)
    except KeyError as exc:
        raise HTTPException(404, str(exc))


class StartIn(BaseModel):
    url: str
    filename: str | None = None
    dest_dir: str | None = None
    sha256: str | None = None


@router.post("")
def start_download(body: StartIn, p: Principal = Auth):
    from core.orchestration.registry import registry
    return registry.execute("download_file", body.model_dump(), p)


def _action(name: str, did: int, p: Principal, fn):
    try:
        result = fn(did)
    except KeyError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(p, f"download.{name}", {"download_id": did}, "ok" if result.get(name, result.get(f"{name}d")) else "noop",
          result, "files", "moderate")
    return result


@router.post("/{did}/pause")
def pause_download(did: int, p: Principal = Auth):
    return _action("pause", did, p, downloads.pause)


@router.post("/{did}/resume")
def resume_download(did: int, p: Principal = Auth):
    return _action("resume", did, p, downloads.resume)


@router.post("/{did}/cancel")
def cancel_download(did: int, p: Principal = Auth):
    return _action("cancel", did, p, downloads.cancel)


@router.post("/{did}/retry")
def retry_download(did: int, p: Principal = Auth):
    return _action("retry", did, p, downloads.retry)
