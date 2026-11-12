"""WebSocket event stream (authenticated by the first message, never via URL)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from jarvis.app_context import AppContext

log = logging.getLogger("jarvis.ws")
router = APIRouter()


async def snapshot(app: AppContext, owner: bool) -> dict[str, Any]:
    data: dict[str, Any] = {
        "health": app.health(),
        "agents": app.orchestrator.describe_agents(),
        "tasks": app.tasks.list(20),
        "approvals": app.permissions.pending(),
        "notifications": app.notifications.list(30),
        "voice": {"state": app.voice.state, "detail": app.voice.detail, "enabled": app.settings.current.voice.enabled},
        "metrics": app.monitor._last_snapshot or app.monitor.snapshot(),  # noqa: SLF001
        "ai": {"configured": app.llm.configured(), "model": app.llm.model()},
    }
    if owner:
        data["appearance"] = app.settings.current.appearance.model_dump()
        data["terminal"] = app.terminal.list_running()
    return data


@router.websocket("/ws")
async def websocket(ws: WebSocket) -> None:
    app: AppContext = ws.app.state.ctx
    host = ws.headers.get("host", "")
    if not ws.app.state.host_allowed(host):
        await ws.close(code=4403)
        return
    await ws.accept()
    try:
        first = await asyncio.wait_for(ws.receive_text(), timeout=10)
        msg = json.loads(first)
    except (asyncio.TimeoutError, ValueError, WebSocketDisconnect):
        await ws.close(code=4401)
        return
    ip = ws.client.host if ws.client else ""
    principal = app.auth.authenticate(msg.get("token") if msg.get("type") == "auth" else None, ip, ws.headers.get("user-agent", ""))
    remote_listener = bool(ws.scope.get("jarvis_remote"))
    if principal is None or (principal.is_owner and remote_listener):
        app.auth_limiter.allow(f"fail:{ip}", 0.5)
        await ws.send_text(json.dumps({"type": "auth.error", "data": {"error": "authentication failed"}}))
        await ws.close(code=4401)
        return
    sub = app.bus.subscribe(remote=not principal.is_owner)
    await ws.send_text(json.dumps({"type": "hello", "data": {
        "principal": {"kind": principal.kind, "name": principal.name, "scopes": sorted(principal.scopes)},
        **(await snapshot(app, principal.is_owner))}}, default=str))

    async def sender() -> None:
        while True:
            ev = await sub.queue.get()
            await ws.send_text(json.dumps(ev, default=str))

    async def receiver() -> None:
        while True:
            raw = await ws.receive_text()
            try:
                m = json.loads(raw)
            except ValueError:
                continue
            t = m.get("type")
            if t == "ping":
                await ws.send_text(json.dumps({"type": "pong", "ts": time.time()}))
            elif t == "chat" and principal.has("chat"):
                text = str(m.get("text", ""))[:20000]
                if text.strip():
                    asyncio.create_task(app.orchestrator.handle_message(
                        text, conversation_id=m.get("conversation_id"), origin="ui" if principal.is_owner else "remote",
                        device_id=None if principal.is_owner else principal.id,
                        device_scopes=None if principal.is_owner else set(principal.scopes)))
            elif t == "approval":
                ok = app.permissions.resolve(str(m.get("id")), bool(m.get("approved")), by=principal.name,
                                             remember=m.get("remember"), device_scopes=None if principal.is_owner else set(principal.scopes))
                await ws.send_text(json.dumps({"type": "approval.ack", "data": {"id": m.get("id"), "ok": ok}}))
            elif t == "snapshot":
                await ws.send_text(json.dumps({"type": "snapshot", "data": await snapshot(app, principal.is_owner)}, default=str))

    tasks = [asyncio.create_task(sender()), asyncio.create_task(receiver())]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
    except Exception:
        for t in tasks:
            t.cancel()
    finally:
        app.bus.unsubscribe(sub)
        try:
            await ws.close()
        except Exception:
            pass
