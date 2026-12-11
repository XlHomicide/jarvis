"""/api/terminal + /ws/terminal/{id} – real PTY sessions. DESKTOP ONLY: a shell must never be reachable by a remote
client, a proxy/tunnel or a web page; every route (including the websocket) requires the local desktop principal."""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from backend.api.app import effective_ip, local_only
from core import terminal
from security import auth
from security.auth import Principal
from security.policy import audit

router = APIRouter()
Local = Depends(local_only)


@router.get("/api/terminal")
def sessions(p: Principal = Local):
    return {"sessions": terminal.list_sessions(), "history": terminal.history(20)}


class OpenIn(BaseModel):
    cwd: str | None = None
    title: str | None = None


@router.post("/api/terminal")
def open_session(body: OpenIn, p: Principal = Local):
    try:
        from backend.services import kv
        s = terminal.open_session(body.cwd or kv.get("terminal_default_cwd", "~"), body.title)
    except terminal.TerminalError as exc:
        raise HTTPException(400, str(exc))
    audit(p, "terminal.open", {"cwd": body.cwd}, "ok", {"id": s["id"]}, "system", "dangerous")
    return s


@router.delete("/api/terminal/{sid}")
def close(sid: int, p: Principal = Local):
    try:
        return terminal.close_session(sid)
    except terminal.TerminalError as exc:
        raise HTTPException(404, str(exc))


@router.post("/api/terminal/{sid}/interrupt")
def interrupt(sid: int, p: Principal = Local):
    try:
        terminal.get(sid).interrupt()
    except terminal.TerminalError as exc:
        raise HTTPException(404, str(exc))
    return {"interrupted": True}


@router.get("/api/terminal/{sid}/diagnose")
def diagnose(sid: int, p: Principal = Local):
    try:
        return terminal.diagnose(sid)
    except terminal.TerminalError as exc:
        raise HTTPException(404, str(exc))


@router.websocket("/ws/terminal/{sid}")
async def ws_terminal(websocket: WebSocket, sid: int):
    token = websocket.query_params.get("token") or websocket.cookies.get("jarvis_token")
    ip = effective_ip(websocket.client.host if websocket.client else "", websocket.headers)
    p = auth.authenticate(token, ip)
    if not p or not p.is_local:
        await websocket.close(code=4403)
        return
    try:
        sess = terminal.get(sid)
    except terminal.TerminalError:
        await websocket.close(code=4404)
        return
    await websocket.accept()
    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()
    cb = lambda data: loop.call_soon_threadsafe(q.put_nowait, data)      # noqa: E731
    backlog = sess.subscribe(cb)
    if backlog:
        await websocket.send_bytes(backlog)
    if sess.exit_code is not None:
        await websocket.send_text(json.dumps({"type": "exit", "code": sess.exit_code}))

    async def pump():
        while True:
            data = await q.get()
            if data is None:
                await websocket.send_text(json.dumps({"type": "exit", "code": sess.exit_code}))
                return
            await websocket.send_bytes(data)

    task = asyncio.create_task(pump())
    try:
        while True:
            msg = json.loads(await websocket.receive_text())
            if msg.get("type") == "input":
                sess.write(str(msg.get("data", "")).encode())
            elif msg.get("type") == "resize":
                sess.resize(int(msg["cols"]), int(msg["rows"]))
    except (WebSocketDisconnect, terminal.TerminalError):
        pass
    finally:
        task.cancel()
        sess.unsubscribe(cb)
