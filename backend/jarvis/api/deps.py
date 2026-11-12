"""Request authentication, authorisation and helpers shared by API routes."""

from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException, Request

from jarvis.ai.tools import ToolContext, ToolResult
from jarvis.app_context import AppContext
from jarvis.security.auth import Principal
from jarvis.security.command_policy import Risk


def get_app(request: Request) -> AppContext:
    return request.app.state.ctx


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def is_remote_listener(request: Request) -> bool:
    return bool(getattr(request.state, "remote_listener", False))


def extract_token(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("x-jarvis-token")


def principal(request: Request, app: AppContext = Depends(get_app)) -> Principal:
    token = extract_token(request)
    p = app.auth.authenticate(token, client_ip(request), request.headers.get("user-agent", ""))
    if p is None:
        if not app.auth_limiter.allow(f"fail:{client_ip(request)}", 0.5):
            raise HTTPException(429, "too many failed authentication attempts")
        raise HTTPException(401, "authentication required")
    if p.is_owner and is_remote_listener(request):
        raise HTTPException(403, "the owner token is not accepted on the remote listener; pair this device instead")
    key = f"{p.kind}:{p.id}"
    if not p.is_owner and not app.rate_limiter.allow(key):
        raise HTTPException(429, "rate limit exceeded")
    request.state.principal = p
    return p


def require(scope: str):
    def dep(p: Principal = Depends(principal)) -> Principal:
        if not p.has(scope):
            raise HTTPException(403, f"this device lacks the '{scope}' permission")
        return p
    return dep


owner_only = require("owner")


def origin_for(p: Principal) -> str:
    return "ui" if p.is_owner else "remote"


def tool_ctx(app: AppContext, p: Principal) -> ToolContext:
    return ToolContext(app=app, agent="user", origin=origin_for(p), device_id=None if p.is_owner else p.id,
                       device_scopes=None if p.is_owner else set(p.scopes),
                       agent_max_risk=Risk.HIGH if (p.is_owner or "control" in p.scopes) else Risk.LOW)


async def run_tool(app: AppContext, p: Principal, name: str, args: dict[str, Any]) -> dict[str, Any]:
    res: ToolResult = await app.tools.execute(name, args, tool_ctx(app, p))
    out = res.to_dict()
    if not res.ok and res.error.startswith("Permission denied"):
        raise HTTPException(403, res.error)
    return out
