"""/api/mobile – Mobile Command Centre (see core/mobile.py).

Signing other devices out and removing a device's notifications are desktop-only; a phone can sign itself out
(/api/auth/logout) and manage its own notifications. Approvals go through the normal /api/approvals and /api/faceid
routes, so the phone gets no way around the approval rules."""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

from backend.api.app import local_only, principal
from core import mobile
from security.auth import Principal
from security.policy import audit

router = APIRouter(prefix="/api/mobile")
Auth = Depends(principal)
_last_test = [0.0]


@router.get("")
def overview(p: Principal = Auth):
    return mobile.overview(p.jti, p.client)


@router.get("/qr")
def qr(p: Principal = Auth):
    url = mobile.connection()["url"]
    if not url:
        raise HTTPException(409, "Tailscale Serve isn't publishing JARVIS on the tailnet yet")
    return Response(mobile.qr_svg(url), media_type="image/svg+xml")


@router.post("/sessions/{sid}/sign-out")
def sign_out(sid: int, p: Principal = Depends(local_only)):
    try:
        r = mobile.sign_out(sid)
    except mobile.MobileError as exc:
        raise HTTPException(404, str(exc))
    audit(p, "mobile.sign_out", {"session": sid}, "ok", None, "security", "moderate")
    return r


@router.post("/sessions/sign-out-all")
def sign_out_all(p: Principal = Depends(local_only)):
    n = mobile.sign_out_all()
    audit(p, "mobile.sign_out_all", {}, "ok", f"{n} sessions", "security", "moderate")
    return {"signed_out": n}


@router.get("/push/key")
def push_key(p: Principal = Auth):
    return {"key": mobile.public_key()}


class SubIn(BaseModel):
    subscription: dict


@router.post("/push/subscribe")
def push_subscribe(body: SubIn, request: Request, p: Principal = Auth):
    try:
        r = mobile.subscribe(body.subscription, p.jti, request.headers.get("user-agent"), request.headers.get("origin"))
    except mobile.MobileError as exc:
        raise HTTPException(400, str(exc))
    audit(p, "mobile.push_subscribe", {"device": r["device"]}, "ok", None, "security", "safe")
    return r


class UnsubIn(BaseModel):
    endpoint: str


@router.post("/push/unsubscribe")
def push_unsubscribe(body: UnsubIn, p: Principal = Auth):
    return {"removed": mobile.unsubscribe(endpoint=body.endpoint)}


@router.delete("/push/{sub_id}")
def push_remove(sub_id: int, p: Principal = Depends(local_only)):
    if not mobile.unsubscribe(sub_id=sub_id):
        raise HTTPException(404, "No such subscription")
    audit(p, "mobile.push_remove", {"subscription": sub_id}, "ok", None, "security", "safe")
    return {"removed": sub_id}


@router.post("/push/test")
def push_test(p: Principal = Auth):
    if time.time() - _last_test[0] < 10:
        raise HTTPException(429, "Wait a few seconds between test notifications")
    _last_test[0] = time.time()
    r = mobile.push("JARVIS", "Test notification – approvals will arrive like this.", "/#/mobile", "test", ttl=300, wait=True)
    if not r["results"]:
        raise HTTPException(409, "No device has notifications turned on yet")
    return r


class PrefsIn(BaseModel):
    approvals: bool | None = None
    alerts: bool | None = None


@router.put("/push/prefs")
def push_prefs(body: PrefsIn, p: Principal = Auth):
    return mobile.set_prefs(body.approvals, body.alerts)
