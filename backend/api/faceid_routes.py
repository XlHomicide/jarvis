"""/api/faceid – Face ID (WebAuthn passkeys) for approving privileged requests from the iPhone. See security/faceid.py.

Adding a device needs a one-time code from the desktop; removing one is desktop-only; a privileged approval from the
iPhone needs a fresh Face ID check bound to that request."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from backend.api.app import local_only, principal
from core.orchestration.registry import registry
from security import faceid
from security.auth import Principal
from security.policy import audit

router = APIRouter(prefix="/api/faceid")
Auth = Depends(principal)


def _err(exc: faceid.FaceIDError):
    raise HTTPException(400, str(exc))


@router.get("")
def state(request: Request, p: Principal = Auth):
    # browsers omit Origin on same-origin GETs: work it out from Host (tailscale serve forwards the https scheme).
    # Only for this display; every Face ID POST is checked against the Origin the browser sends.
    origin = request.headers.get("origin") or \
        f"{request.headers.get('x-forwarded-proto') or request.url.scheme}://{request.headers.get('host', '')}"
    try:
        rp, _ = faceid.relying_party(origin)
    except faceid.FaceIDError:
        rp = None
    return {"devices": faceid.devices(), "secure_origin": rp is not None, "tailnet": faceid.tailnet_name(),
            "locked_until": faceid.locked_until(p.username)}


@router.post("/enrol-code")
def enrol_code(p: Principal = Depends(local_only)):
    audit(p, "faceid.enrol_code", {}, "ok", None, "security", "moderate")
    return faceid.new_enrol_code()


class RegStart(BaseModel):
    code: str


@router.post("/register/options")
def register_options(body: RegStart, request: Request, p: Principal = Auth):
    try:
        return {"options": faceid.register_options(p.username, body.code, request.headers.get("origin"))}
    except faceid.FaceIDError as exc:
        audit(p, "faceid.register", {}, "failed", str(exc), "security", "moderate")
        _err(exc)


class RegFinish(BaseModel):
    credential: dict
    name: str = "iPhone"


@router.post("/register/verify")
def register_verify(body: RegFinish, p: Principal = Auth):
    try:
        dev = faceid.register_verify(p.username, body.credential, body.name)
    except faceid.FaceIDError as exc:
        audit(p, "faceid.register", {}, "failed", str(exc), "security", "moderate")
        _err(exc)
    audit(p, "faceid.register", {"device": dev["name"]}, "ok", None, "security", "moderate")
    return dev


@router.delete("/devices/{dev_id}")
def remove_device(dev_id: int, p: Principal = Depends(local_only)):
    if not faceid.remove(dev_id):
        raise HTTPException(404, "No such device")
    audit(p, "faceid.remove", {"device": dev_id}, "ok", None, "security", "moderate")
    return {"removed": dev_id}


@router.post("/approve/{aid}/options")
def approve_options(aid: int, request: Request, p: Principal = Auth):
    ap = registry.get_approval(aid)
    if not ap or ap["status"] != "pending":
        raise HTTPException(409, f"Request #{aid} is not waiting for approval")
    try:
        return {"options": faceid.approve_options(p.username, aid, request.headers.get("origin"))}
    except faceid.FaceIDError as exc:
        _err(exc)


class Assertion(BaseModel):
    credential: dict


@router.post("/approve/{aid}")
def approve(aid: int, body: Assertion, p: Principal = Auth):
    try:
        faceid.verify_for_approval(p.username, aid, body.credential)
    except faceid.FaceIDError as exc:
        audit(p, "faceid.approve", {"approval": aid}, "failed", str(exc), "security", "dangerous")
        raise HTTPException(403, str(exc))
    try:
        return registry.decide(aid, True, p, via="faceid", face_id=True)
    except KeyError:
        raise HTTPException(404, "Approval not found")
    except ValueError as exc:
        raise HTTPException(409, str(exc))
