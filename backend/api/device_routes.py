"""/api/devices – universal command execution: pairing a companion script and dispatching jobs to it.

Pairing never trusts the network: it only creates a *request* (core.devices.start_pairing → the device_pair
tool, risk="dangerous", local_approval_only=True) that the owner must grant from the desktop or with Face ID,
exactly like any other dangerous action. A companion never hands JARVIS a secret to protect: it generates its
own token locally and only ever sends its hash. The job endpoints below authenticate with that per-device
token, never with a normal JARVIS user session."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from backend.api.app import _token_from
from core import devices

router = APIRouter(prefix="/api/devices")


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
def list_devices():
    return devices.list_devices()


@router.post("/{device_id}/revoke")
def revoke(device_id: str):
    devices.revoke(device_id)
    return {"ok": True}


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
