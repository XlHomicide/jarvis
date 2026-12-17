"""/api/devices – universal command execution: pairing a companion script and dispatching jobs to it.

Pairing never trusts the network: it only creates a *request* (core.devices.start_pairing → the device_pair
tool, risk="dangerous", local_approval_only=True) that the owner must grant from the desktop or with Face ID,
exactly like any other dangerous action. A companion never hands JARVIS a secret to protect: it generates its
own token locally and only ever sends its hash. The job endpoints below authenticate with that per-device
token, never with a normal JARVIS user session."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from backend.api.app import _token_from, principal
from core import devices
from security.auth import Principal

router = APIRouter(prefix="/api/devices")
Auth = Depends(principal)


def _device(request: Request, device_id: str) -> dict:
    try:
        return devices.authenticate(device_id, _token_from(request))
    except devices.DeviceError as exc:
        raise HTTPException(401, str(exc))


class PairStart(BaseModel):
    name: str
    os: str = ""
    arch: str = ""
    python_version: str = ""
    token_hash: str


@router.post("/pair/start")
def pair_start(body: PairStart, request: Request):
    from security.auth import Principal
    try:
        return devices.start_pairing(body.name, body.os, body.arch, body.python_version, body.token_hash,
                                      Principal(username=f"device:{body.name}", client="remote"))
    except devices.DeviceError as exc:
        raise HTTPException(400, str(exc))


@router.get("/pair/{device_id}/status")
def pair_status(device_id: str):
    status = devices.pairing_status(device_id)
    if status == "not_found":
        raise HTTPException(404, "Unknown device")
    return {"device_id": device_id, "status": status}


@router.get("")
def list_devices(p: Principal = Auth):
    return devices.list_devices()


@router.post("/{device_id}/revoke")
def revoke(device_id: str, p: Principal = Auth):
    devices.revoke(device_id)
    return {"ok": True}


# ------------------------------------------------------------------ Mobile Command Automation
@router.get("/mobile-automation")
def mobile_automation_get(p: Principal = Auth):
    from agents.device_agent import mobile_automation_enabled
    return {"enabled": mobile_automation_enabled()}


class MobileAutomationIn(BaseModel):
    enabled: bool


@router.put("/mobile-automation")
def mobile_automation_put(body: MobileAutomationIn, p: Principal = Auth):
    from agents.device_agent import set_mobile_automation
    from evolution import history
    from security.policy import audit
    enabled = set_mobile_automation(body.enabled)
    audit(p, "mobile_automation", {"enabled": enabled}, "ok", None, "device", "moderate")
    history.record("decision", f"Mobile Command Automation turned {'on' if enabled else 'off'}", outcome="applied")
    return {"enabled": enabled}


@router.get("/jobs/history")
def device_jobs(device_id: str | None = None, limit: int = 50, p: Principal = Auth):
    from database.db import db
    if device_id:
        return db.query("SELECT * FROM device_jobs WHERE device_id=? ORDER BY id DESC LIMIT ?", (device_id, min(limit, 200)))
    return db.query("SELECT * FROM device_jobs ORDER BY id DESC LIMIT ?", (min(limit, 200),))


@router.post("/jobs/{job_id}/cancel")
def device_job_cancel(job_id: int, p: Principal = Auth):
    try:
        return devices.cancel_job(job_id)
    except devices.DeviceError as exc:
        raise HTTPException(404, str(exc))


# ------------------------------------------------------------------ cross-device project inspection
class AuthorizePathIn(BaseModel):
    path: str


@router.get("/{device_id}/authorized-paths")
def authorized_paths(device_id: str, p: Principal = Auth):
    from core import device_inspect
    return {"device_id": device_id, "authorized": device_inspect.list_authorized(device_id)}


@router.post("/{device_id}/authorized-paths")
def authorize_path(device_id: str, body: AuthorizePathIn, p: Principal = Auth):
    from core.orchestration.registry import registry
    return registry.execute("authorize_device_path", {"device_id": device_id, "path": body.path}, p)


class InspectIn(BaseModel):
    path: str
    timeout: int = 120


@router.post("/{device_id}/inspect")
def inspect_project(device_id: str, body: InspectIn, p: Principal = Auth):
    from core.orchestration.registry import registry
    return registry.execute("inspect_remote_project", {"device_id": device_id, "path": body.path, "timeout": body.timeout}, p)


# ------------------------------------------------------------------ companion endpoints (device-token auth)
@router.get("/jobs")
def next_job(device_id: str, request: Request):
    _device(request, device_id)
    job = devices.claim_next(device_id)
    return job or {}


class JobResult(BaseModel):
    result: dict | None = None
    error: str | None = None


@router.post("/jobs/{job_id}/complete")
def complete_job(job_id: int, body: JobResult, device_id: str, request: Request):
    _device(request, device_id)
    try:
        return devices.complete(job_id, device_id, body.result, body.error)
    except devices.DeviceError as exc:
        raise HTTPException(400, str(exc))


class JobProgress(BaseModel):
    stdout: str = ""
    stderr: str = ""


@router.post("/jobs/{job_id}/progress")
def progress_job(job_id: int, body: JobProgress, device_id: str, request: Request):
    """Incremental output while a job is still running, so it can be streamed live to whoever is watching
    (e.g. the Mobile Command Centre) instead of only appearing once the job finishes."""
    _device(request, device_id)
    try:
        return devices.progress(job_id, device_id, body.stdout, body.stderr)
    except devices.DeviceError as exc:
        raise HTTPException(400, str(exc))
