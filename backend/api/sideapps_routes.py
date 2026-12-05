"""/api/sideapps – the Side Applications workspace (BO2 PS4 Injector, Arise Outfit RTM).

Each app is the owner's own program, run unchanged as its own process with its own window, settings and logs.
JARVIS shows its real state, logs, settings and diagnostics and can open, bring to front or close it.
Viewing works from any signed-in device; opening/closing apps and probing the console act on this computer and the
home network, so they need the desktop app. Opening goes through the tool registry (audit log, permission policy).
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect

from backend.api.app import effective_ip, local_only, principal
from security import auth
from core.orchestration.registry import registry
from modules import manager, ps4_tools
from security.auth import Principal
from security.policy import audit

router = APIRouter(prefix="/api/sideapps")
Auth = Depends(principal)
APPS = {"bo2-injector": ps4_tools.bo2, "arise-rtm": ps4_tools.arise}


def _app(aid: str):
    if aid not in APPS:
        raise HTTPException(404, f"Unknown side application '{aid}'")
    return APPS[aid]


def _summary(m) -> dict:
    return {"id": m.id, "name": m.name, "description": m.description, "enabled": m.enabled, "version": m.version(),
            "path": str(m.path()), "homepage": m.homepage, "requirements": m.requirements, **m.app_state()}


@router.get("")
async def list_apps(p: Principal = Auth):
    return await asyncio.gather(*(asyncio.to_thread(_summary, m) for m in APPS.values()))


@router.get("/{aid}")
async def app_detail(aid: str, p: Principal = Auth):
    m = _app(aid)
    summary, settings = await asyncio.gather(asyncio.to_thread(_summary, m), asyncio.to_thread(m.app_settings))
    return {**summary, "settings": settings}


@router.get("/{aid}/logs")
async def app_logs(aid: str, lines: int = 300, p: Principal = Auth):
    return await asyncio.to_thread(_app(aid).logs, max(10, min(lines, 2000)))


@router.post("/{aid}/open")
async def app_open(aid: str, where: str = "jarvis", p: Principal = Depends(local_only)):
    m = _app(aid)
    if not m.enabled:
        raise HTTPException(409, f"{m.name} is disabled – enable it in Modules first.")
    if where not in ("jarvis", "desktop"):
        raise HTTPException(400, "where must be 'jarvis' or 'desktop'")
    res = await asyncio.to_thread(registry.execute, m.launch_tool, {"where": where}, p)
    manager.invalidate(aid)
    return res


@router.post("/{aid}/stop")
async def app_stop(aid: str, p: Principal = Depends(local_only)):
    m = _app(aid)
    res = await asyncio.to_thread(m.stop)
    audit(p, "sideapp.stop", {"app": aid}, "ok" if res.get("stopped") else "failed", None, "ps4_tools", "moderate")
    manager.invalidate(aid)
    return res


@router.post("/{aid}/focus")
async def app_focus(aid: str, p: Principal = Depends(local_only)):
    return await asyncio.to_thread(_app(aid).focus)


@router.post("/{aid}/diagnose")
async def app_diagnose(aid: str, p: Principal = Depends(local_only)):
    m = _app(aid)
    res = await asyncio.to_thread(m.diagnose)
    audit(p, "sideapp.diagnose", {"app": aid}, "ok", None, "ps4_tools", "safe")
    return res


@router.get("/{aid}/screen")
async def screen_info(aid: str, p: Principal = Depends(local_only)):
    """Connection details for the app's private screen (session password, local only)."""
    info = await asyncio.to_thread(_app(aid).screen_info)
    if not info:
        raise HTTPException(404, "The app is not open inside JARVIS.")
    return {"password": info["password"], "display": info["display"]}


@router.post("/{aid}/fit")
async def screen_fit(aid: str, p: Principal = Depends(local_only)):
    return {"fitted": await asyncio.to_thread(_app(aid).fit_window)}


@router.websocket("/{aid}/screen/ws")
async def screen_ws(websocket: WebSocket, aid: str):
    """Relays the noVNC viewer in the page to the app's private screen (127.0.0.1 only). Signed-in desktop only:
    the iPhone can see the app's status and logs but cannot operate the tool."""
    if aid not in APPS:
        await websocket.close(code=4404)
        return
    token = websocket.query_params.get("token") or websocket.cookies.get("jarvis_token")
    p = auth.authenticate(token, effective_ip(websocket.client.host if websocket.client else "", websocket.headers))
    if not p or not p.is_local:
        await websocket.close(code=4403)
        return
    m = APPS[aid]
    if not m.screen_pid():
        await websocket.close(code=4409)
        return
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", m.screen_port())
    except OSError:
        await websocket.close(code=1011)
        return
    wants = websocket.headers.get("sec-websocket-protocol", "")
    await websocket.accept(subprotocol="binary" if "binary" in wants else None)

    async def up():
        try:
            while True:
                msg = await websocket.receive()
                if msg["type"] == "websocket.disconnect":
                    break
                data = msg.get("bytes") or (msg.get("text") or "").encode()
                writer.write(data)
                await writer.drain()
        except (WebSocketDisconnect, ConnectionError):
            pass

    async def down():
        try:
            while data := await reader.read(65536):
                await websocket.send_bytes(data)
        except (ConnectionError, RuntimeError):
            pass
    tasks = [asyncio.create_task(up()), asyncio.create_task(down())]
    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for t in tasks:
        t.cancel()
    writer.close()
    try:
        await websocket.close()
    except RuntimeError:
        pass
