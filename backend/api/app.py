"""FastAPI application – the single backend for desktop, web/iPhone and phone calls."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import agents  # noqa: F401  (registers tools)
import modules  # noqa: F401  (registers module adapters + tools)
from backend.services import briefing, kv, notifications, personal
from core import config
from core.computer_control import files, system
from core.config import ROOT_DIR, VERSION, settings
from core.events import bus
from core.intelligence import engine
from core.monitoring import monitor
from core.orchestration.registry import registry
from core.scheduler.scheduler import scheduler
from database.db import db
from diagnostics import engine as diag
from memory import store
from security import auth
from security.auth import Principal
from security.secrets import mask, secret_store
from updater.manager import updater

log = logging.getLogger("jarvis.api")
WEB_DIR = ROOT_DIR / "web" / "frontend"


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.migrate()
    from core.intelligence import providers as _pv_boot
    _pv_boot.load_user_providers()          # providers the owner added in Settings → AI Providers
    _ = settings.desktop_token, settings.jwt_secret  # create local secrets (0600) on first start
    bus.bind_loop(asyncio.get_running_loop())
    from evolution import capabilities, extensions
    ext = extensions.load_all()
    if ext["errors"]:
        log.warning("extensions failed to load: %s", ext["errors"])
    verified = updater.verify_after_restart()
    if verified:
        log.info("post-update verification: %s", verified)
    scheduler.start()
    try:
        from modules import manager as _modules
        _modules.warm()   # module health checks run in the background; chats never wait for them
    except Exception:
        log.exception("module warm-up failed")
    try:
        # must run *after* modules.warm(): warm() marks every module "checking" first, so capability discovery's
        # per-module health() call takes that fast placeholder instead of running a full synchronous check itself
        # (previously this ran first and blocked startup for minutes – one module launches a sandboxed browser).
        capabilities.discover()
    except Exception:
        log.exception("capability discovery failed")
    try:                                     # work that was live when JARVIS last stopped is marked interrupted; queued agent tasks continue
        from core import agent_network as _an, remote as _remote, workflows as _wf
        _wf.recover(); _remote.recover()
        if not os.environ.get("JARVIS_OFFLINE_TESTS"):
            _an.recover()
        else:
            _an.recover_marking_only()
    except Exception:
        log.exception("recovery of interrupted operations failed")
    if not os.environ.get("JARVIS_OFFLINE_TESTS"):
        from core.intelligence import providers as _providers
        _providers.warm()  # AI libraries + connections + model lists ready before the first question
        from core.computer_control import jobs as _jobs
        _jobs.ensure_monitor()  # background jobs started before a restart are watched again
    log.info("JARVIS core %s started on %s:%s", VERSION, settings.host, settings.port)
    notifications.notify("JARVIS online", f"Core v{VERSION} started.", category="system", desktop=False)
    yield
    log.info("JARVIS core shutting down")
    await scheduler.stop()
    try:
        from modules.manager import manager as _modules
        _modules.get("mem0").shutdown()
    except Exception:
        log.exception("mem0 shutdown failed")
    db.close()


app = FastAPI(title="JARVIS", version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(GZipMiddleware, minimum_size=1024)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    try:
        resp = await call_next(request)
    except RuntimeError as exc:
        if str(exc) == "No response returned.":
            # Starlette only raises this exact message when the downstream app's task ended without
            # sending a response and without raising its own exception – i.e. the client disconnected
            # or aborted a streaming response mid-flight. request.is_disconnected() is checked on a
            # best-effort basis elsewhere and can still read False in that same race, so don't gate on
            # it here: there is nothing to add headers to either way.
            return Response(status_code=499)
        raise
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    resp.headers.setdefault("Permissions-Policy", "microphone=(self), camera=()")
    resp.headers.setdefault("Content-Security-Policy",
                            "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
                            "connect-src 'self' ws: wss:; style-src 'self' 'unsafe-inline'; script-src 'self'")
    if not request.url.path.startswith("/api/"):
        # always revalidate the app shell (ETag) so clients pick up updates immediately
        resp.headers.setdefault("Cache-Control", "no-cache")
    else:
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


# ------------------------------------------------------------------ auth dependency
PROXY_HEADERS = ("x-forwarded-for", "x-forwarded-proto", "x-forwarded-host", "forwarded", "tailscale-user-login",
                 "cf-connecting-ip", "x-real-ip")


def effective_ip(host: str | None, headers) -> str:
    """Requests relayed by a local reverse proxy/tunnel (tailscale serve, cloudflared…) arrive from
    127.0.0.1 but are remote: never treat them as local desktop traffic."""
    if any(h in headers for h in PROXY_HEADERS):
        return "proxied"
    return host or ""


def client_ip(request: Request) -> str:
    return effective_ip(request.client.host if request.client else "", request.headers)


def _token_from(request: Request) -> str | None:
    h = request.headers.get("authorization", "")
    if h.lower().startswith("bearer "):
        return h[7:].strip()
    return request.cookies.get("jarvis_token") or request.query_params.get("token")


def principal(request: Request) -> Principal:
    ip = client_ip(request)
    p = auth.authenticate(_token_from(request), ip)
    if not p:
        raise HTTPException(401, "Not authenticated")
    if p.jti:   # remote session: keep the Mobile Command Centre's device list current
        from core import mobile
        mobile.touch(p.jti, p.username, request.headers.get("user-agent"), request.headers.get("x-forwarded-for") or ip)
    return p


def local_only(p: Principal = Depends(principal)) -> Principal:
    if not p.is_local:
        raise HTTPException(403, "This operation is only available from the desktop app on the JARVIS computer.")
    return p


Auth = Depends(principal)


# ------------------------------------------------------------------ public
@app.get("/api/health")
def health():
    return {"status": "ok", "version": VERSION, "time": time.time(), "uptime": time.time() - scheduler.started_at,
            "clients": bus.client_count}


@app.get("/api/auth/state")
def auth_state(request: Request):
    return {"setup_required": auth.user_count() == 0, "local": client_ip(request) in auth.LOOPBACK}


class Credentials(BaseModel):
    username: str
    password: str


@app.post("/api/auth/setup")
def auth_setup(body: Credentials, request: Request):
    if auth.user_count() > 0:
        raise HTTPException(409, "Owner account already exists")
    if client_ip(request) not in auth.LOOPBACK:
        raise HTTPException(403, "Initial setup must be done on the JARVIS computer itself")
    try:
        auth.create_user(body.username, body.password)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return _login_response(auth.issue_token(body.username, "owner"))


@app.post("/api/auth/login")
def auth_login(body: Credentials, request: Request):
    try:
        token = auth.login(body.username, body.password, client_ip(request))
    except PermissionError as exc:
        raise HTTPException(401, str(exc))
    return _login_response(token)


def _login_response(token: str) -> JSONResponse:
    resp = JSONResponse({"token": token})
    resp.set_cookie("jarvis_token", token, httponly=True, samesite="strict", secure=False, max_age=auth.TOKEN_TTL)
    return resp


@app.post("/api/auth/logout")
def auth_logout(p: Principal = Auth):
    if p.jti:
        auth.revoke(p.jti)
        from core import mobile
        db.execute("UPDATE remote_sessions SET revoked_at=? WHERE jti=?", (time.time(), p.jti))
        mobile.unsubscribe(jti=p.jti)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("jarvis_token")
    return resp


class PasswordChange(BaseModel):
    current: str
    new: str


@app.post("/api/auth/password")
def change_password(body: PasswordChange, p: Principal = Auth):
    user = db.one("SELECT * FROM users ORDER BY id LIMIT 1") if p.is_local else db.one(
        "SELECT * FROM users WHERE username=?", (p.username,))
    if not user or not auth.verify_password(body.current, user["password_hash"]):
        raise HTTPException(400, "Current password is incorrect")
    try:
        auth.set_password(user["username"], body.new)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True}


@app.get("/api/me")
def me(p: Principal = Auth):
    return {"username": p.username, "client": p.client, "local": p.is_local, "version": VERSION}


# ------------------------------------------------------------------ websocket
@app.websocket("/ws")
async def ws(websocket: WebSocket):
    token = websocket.query_params.get("token") or websocket.cookies.get("jarvis_token")
    ip = effective_ip(websocket.client.host if websocket.client else "", websocket.headers)
    p = auth.authenticate(token, ip)
    if not p:
        await websocket.close(code=4401)
        return
    await websocket.accept()
    q = bus.subscribe()
    await websocket.send_text(json.dumps({"event": "hello", "data": {"client": p.client, "version": VERSION}}))

    async def pump():
        while True:
            msg = await q.get()
            await websocket.send_text(msg)

    sender = asyncio.create_task(pump())
    try:
        while True:
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_text('{"event":"pong"}')
    except WebSocketDisconnect:
        pass
    finally:
        sender.cancel()
        bus.unsubscribe(q)


# ------------------------------------------------------------------ chat
class ChatIn(BaseModel):
    message: str
    conversation_id: int | None = None
    voice: bool = False
    speak: bool = False              # speak the reply as it streams (segments go to the client that asked)
    speech_id: str | None = None     # client-chosen id so it plays only its own segments


def _speech_stream(cid, speech_id):
    """A SpeechStream if Kokoro can speak, else (None, error) – the error is reported, never another voice."""
    from voice import fish_audio, streaming
    try:
        fish_audio._kokoro_module().warm()   # model loads while the AI is still thinking
        return streaming.SpeechStream(cid, speech_id), None
    except Exception as exc:
        return None, str(exc)


@app.post("/api/chat")
def chat(body: ChatIn, p: Principal = Auth):
    if not body.message.strip():
        raise HTTPException(400, "Empty message")
    speech, err = _speech_stream(body.conversation_id, body.speech_id) if body.speak else (None, None)
    res = engine.chat(body.message.strip(), p, body.conversation_id, voice=body.voice, speech=speech)
    if body.speak:
        res["speech"] = {"id": speech.id} if speech else {"error": err}
    return res


class SpeakStreamIn(BaseModel):
    text: str
    speech_id: str | None = None


@app.post("/api/voice/speak_stream")
def voice_speak_stream(body: SpeakStreamIn, p: Principal = Auth):
    """Speak given text (e.g. replaying a message) segment by segment: the first sentence plays almost at once."""
    if not body.text.strip():
        raise HTTPException(400, "Nothing to say")
    speech, err = _speech_stream(None, body.speech_id)
    if not speech:
        raise HTTPException(503, err)
    speech.feed(body.text[:20000])
    speech.finish()
    return {"id": speech.id}


@app.get("/api/voice/segment/{key}.mp3")
def voice_segment(key: str, p: Principal = Auth):
    from voice import streaming
    data = streaming.segments.get(key)
    if data is None:
        raise HTTPException(404)
    return Response(data, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/conversations")
def conversations(p: Principal = Auth):
    return db.query("SELECT c.*, (SELECT COUNT(*) FROM messages m WHERE m.conversation_id=c.id AND m.role IN ('user','assistant')) AS n "
                    "FROM conversations c ORDER BY updated_at DESC LIMIT 100")


@app.post("/api/conversations")
def create_conversation(p: Principal = Auth):
    return {"id": engine.new_conversation(p.client)}


@app.get("/api/conversations/{cid}/messages")
def conversation_messages(cid: int, p: Principal = Auth):
    return db.query("SELECT id, role, content, source, created_at, model, route FROM messages WHERE conversation_id=? "
                    "AND role IN ('user','assistant') AND content IS NOT NULL AND content!='' ORDER BY id", (cid,))


@app.delete("/api/conversations/{cid}")
def delete_conversation(cid: int, p: Principal = Auth):
    db.execute("DELETE FROM conversations WHERE id=?", (cid,))
    bus.publish("conversation.deleted", {"id": cid})
    return {"ok": True}


# ------------------------------------------------------------------ voice
@app.post("/api/voice/transcribe")
async def voice_transcribe(audio: UploadFile = File(...), language: str = Form("en"), p: Principal = Auth):
    from voice import fish_audio
    data = await audio.read()
    if len(data) > 25 * 2**20:
        raise HTTPException(413, "Audio too large")
    try:
        return await asyncio.to_thread(fish_audio.transcribe, data, audio.filename or "speech.webm", language)
    except Exception as exc:
        raise HTTPException(502, str(exc))


class SpeakIn(BaseModel):
    text: str
    local: bool = False


@app.post("/api/voice/speak")
async def voice_speak(body: SpeakIn, p: Principal = Auth):
    from voice import fish_audio
    try:
        if body.local:
            if not p.is_local:
                raise HTTPException(403, "Local playback only from the desktop")
            return await asyncio.to_thread(fish_audio.speaker.say, body.text)
        path = await asyncio.to_thread(fish_audio.synthesize, body.text)
        return {"url": f"/api/voice/audio/{path.name}"}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, str(exc))


@app.post("/api/voice/stop")
def voice_stop(p: Principal = Auth):
    from voice import fish_audio
    from voice import streaming
    stopped = fish_audio.speaker.stop()
    stopped = bool(streaming.cancel_all()) or stopped    # drop unspoken segments of streamed replies
    bus.publish("voice.stop", {})
    return {"stopped": stopped}


@app.get("/api/voice/audio/{name}")
def voice_audio(name: str, p: Principal = Auth):
    path = (settings.audio_dir / name).resolve()
    if path.parent != settings.audio_dir.resolve() or not path.exists():
        raise HTTPException(404)
    return FileResponse(path, media_type="audio/mpeg")


@app.get("/api/voice/status")
def voice_status(p: Principal = Auth):
    from voice import fish_audio
    from modules import manager as _mm
    return {"tts": fish_audio.tts_available(), "tts_provider": "kokoro", "voice": _mm.get("kokoro").cfg("voice"),
            "fish_asr": fish_audio.configured(), "stt_provider": kv.get("stt_provider", "auto"),
            "stt_fallback_openai": bool(config.get("openai_api_key")), "last_engine": fish_audio.last_engine}


@app.get("/api/voice/engines")
def voice_engines(p: Principal = Auth):
    """Speech output for Settings: Kokoro (the only engine) – state, active voice, official voice list."""
    from modules import manager as _mm
    from voice import fish_audio
    k = _mm.get("kokoro")
    h = _mm.health("kokoro")
    return {"provider": "kokoro", "speed": kv.get("voice_speed", 1.0), "last_engine": fish_audio.last_engine,
            "kokoro": {"enabled": k.enabled, "installed": bool(h.get("installed")), "operational": bool(h.get("operational")),
                       "status": h.get("status"), "detail": h.get("error") or h.get("connected_detail"),
                       "voice": k.cfg("voice"), "voices": k.voices()}}


class VoicePreviewIn(BaseModel):
    voice: str
    text: str | None = None


@app.post("/api/voice/preview")
async def voice_preview(body: VoicePreviewIn, p: Principal = Auth):
    """Speak a sample with a specific Kokoro voice (does not change the active voice)."""
    from voice import fish_audio
    sample = (body.text or "Good evening. I am JARVIS. All systems are online and ready.")[:300]
    try:
        path = await asyncio.to_thread(fish_audio.kokoro_synthesize, sample, "mp3", None, body.voice)
    except Exception as exc:
        raise HTTPException(409, f"Kokoro preview unavailable: {exc}")
    return {"url": f"/api/voice/audio/{path.name}"}


class KokoroVoiceIn(BaseModel):
    voice: str


@app.put("/api/voice/kokoro")
def voice_kokoro_set(body: KokoroVoiceIn, p: Principal = Auth):
    """Save the active Kokoro voice (persistent: stored in the JARVIS settings database)."""
    from modules import manager as _mm
    k = _mm.get("kokoro")
    if body.voice not in {v["id"] for v in k.voices() if v["supported"]}:
        raise HTTPException(400, f"Unknown or unsupported Kokoro voice '{body.voice}'")
    k.set_cfg({"voice": body.voice})
    return {"voice": body.voice}


# ------------------------------------------------------------------ approvals / operations / agents
@app.get("/api/approvals")
def approvals(status: str = "pending", p: Principal = Auth):
    if status == "pending":
        return registry.pending()
    rows = db.query("SELECT * FROM approvals ORDER BY id DESC LIMIT 100")
    for r in rows:
        r["params"] = json.loads(r["params"] or "{}")
    return rows


class Decision(BaseModel):
    approve: bool


@app.post("/api/approvals/{aid}")
def decide(aid: int, body: Decision, p: Principal = Auth):
    try:
        return registry.decide(aid, body.approve, p)
    except KeyError:
        raise HTTPException(404, "Approval not found")
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@app.get("/api/approvals/autonomy")
def approvals_autonomy_get(p: Principal = Auth):
    from security.policy import GENERAL_AUTONOMY_LEVELS, general_autonomy_level
    return {"level": general_autonomy_level(), "levels": GENERAL_AUTONOMY_LEVELS}


class AutonomyLevelIn(BaseModel):
    level: str


@app.put("/api/approvals/autonomy")
def approvals_autonomy_put(body: AutonomyLevelIn, p: Principal = Auth):
    from security.policy import GENERAL_AUTONOMY_ORDER, audit, general_autonomy_level, set_general_autonomy_level
    cur = general_autonomy_level()
    if body.level not in GENERAL_AUTONOMY_ORDER:
        raise HTTPException(400, f"Level must be one of {sorted(GENERAL_AUTONOMY_ORDER)}")
    if GENERAL_AUTONOMY_ORDER[body.level] > GENERAL_AUTONOMY_ORDER[cur] and not p.is_local:
        raise HTTPException(403, "Increasing JARVIS's approval autonomy can only be done from the desktop app.")
    set_general_autonomy_level(body.level)
    audit(p, "general_autonomy_level", {"from": cur, "to": body.level}, "ok", None, "security", "dangerous")
    return {"level": body.level}


@app.get("/api/operations")
def operations(limit: int = 100, p: Principal = Auth):
    from core.errors import explain_dict
    rows = db.query("SELECT * FROM operations ORDER BY id DESC LIMIT ?", (min(limit, 500),))
    for r in rows:
        if r.get("status") in ("error", "failed", "refused"):
            r["explanation"] = explain_dict(r.get("result"))
    return rows


@app.get("/api/agents")
def agents_list(p: Principal = Auth):
    since = time.time() - 86400
    stats = {r["agent"]: r for r in db.query(
        "SELECT agent, COUNT(*) AS runs, SUM(status='ok') AS ok, SUM(status='error') AS errors, MAX(created_at) AS last_run, "
        "AVG(duration_ms) AS avg_ms FROM agent_runs WHERE created_at>? GROUP BY agent", (since,))}
    out = []
    for a in registry.agents.values():
        tools = [{"name": t, "risk": registry.tools[t].risk if isinstance(registry.tools[t].risk, str) else "per-call",
                  "description": registry.tools[t].description} for t in a.tools]
        out.append({"key": a.key, "name": a.name, "description": a.description, "tools": tools,
                    "stats": stats.get(a.key, {"runs": 0}), "status": "ready"})
    return out


@app.get("/api/agents/runs")
def agent_runs(p: Principal = Auth):
    return db.query("SELECT * FROM agent_runs ORDER BY id DESC LIMIT 100")


class ToolIn(BaseModel):
    tool: str
    args: dict[str, Any] = {}


@app.post("/api/tools/execute")
def execute_tool(body: ToolIn, p: Principal = Auth):
    """Direct tool execution for UI buttons – same policy and approvals as chat."""
    return registry.execute(body.tool, body.args, p)


# ------------------------------------------------------------------ system / monitoring / diagnostics
@app.get("/api/system/snapshot")
def sys_snapshot(p: Principal = Auth):
    return monitor.snapshot()


@app.get("/api/system/history")
def sys_history(hours: int = 6, p: Principal = Auth):
    return monitor.history(min(hours, 168))


@app.get("/api/perf/recent")
def perf_recent(kind: str | None = None, limit: int = 200, p: Principal = Auth):
    from core import perf
    return perf.recent(kind, min(limit, 500))


@app.get("/api/perf/summary")
def perf_summary(p: Principal = Auth):
    from core import perf
    return perf.summary()


def _dbcall(fn, *args):
    from core import dbmanager as dbm
    try:
        return fn(*args)
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except (FileNotFoundError, dbm.DbError) as exc:
        raise HTTPException(400, str(exc))


def _media(fn, *args):
    from core import media
    try:
        return fn(*args)
    except media.MediaError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/media/library")
async def media_library(kind: str | None = None, q: str = "", folder: str | None = None, limit: int = 500, p: Principal = Auth):
    from core import media
    return await asyncio.to_thread(_media, media.library, kind, q, folder, min(max(limit, 1), 2000))


@app.get("/api/media/info")
async def media_info(path: str, p: Principal = Auth):
    from core import media
    return await asyncio.to_thread(_media, media.probe, path)


@app.get("/api/media/thumb")
async def media_thumb(path: str, p: Principal = Auth):
    from core import media
    f = await asyncio.to_thread(_media, media.thumbnail, path)
    return FileResponse(f, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/media/screenshots")
def media_screenshots(p: Principal = Auth):
    from core import media
    return media.screenshots()


@app.post("/api/media/upload")
async def media_upload(file: UploadFile = File(...), p: Principal = Auth):
    """Voice recordings (and files dropped into Media Studio) – saved in JARVIS's media folder, never elsewhere."""
    from core import media
    data = await file.read()
    return await asyncio.to_thread(_media, media.save_upload, data, file.filename or "recording.webm")


@app.get("/api/automations")
def automations_list(p: Principal = Auth):
    from core import automations as au
    return au.list_all()


@app.get("/api/automations/runs")
def automations_runs(id: int | None = None, limit: int = 50, p: Principal = Auth):
    from core import automations as au
    return au.runs(id, min(max(limit, 1), 200))


@app.get("/api/automations/tools")
def automations_tools(p: Principal = Auth):
    from core import automations as au
    return au.usable_tools()


@app.post("/api/automations/check")
def automations_check(body: dict, p: Principal = Auth):
    """Validate a draft and show each step's risk – nothing is saved."""
    from core import automations as au
    try:
        trig = au.validate_trigger(body.get("trigger") or {})
        steps = au.validate_steps(body.get("steps") or [])
    except au.AutomationError as exc:
        raise HTTPException(400, str(exc))
    return {"trigger": trig, "describe": au.describe(trig), "risks": au.step_risks(steps)}


@app.get("/api/db/list")
async def db_list(p: Principal = Auth):
    from core import dbmanager as dbm
    return await asyncio.to_thread(dbm.discover)


@app.get("/api/db/schema")
async def db_schema(path: str, p: Principal = Auth):
    from core import dbmanager as dbm
    def go():
        dbm.remember(path)
        return dbm.schema(path)
    return await asyncio.to_thread(_dbcall, go)


@app.get("/api/db/rows")
async def db_rows(path: str, table: str, offset: int = 0, limit: int = 100, order: str | None = None, desc: bool = False,
                  col: str | None = None, val: str | None = None, p: Principal = Auth):
    from core import dbmanager as dbm
    return await asyncio.to_thread(_dbcall, dbm.rows, path, table, offset, limit, order, desc, col, val)


@app.get("/api/security/overview")
async def security_overview(fresh: bool = False, p: Principal = Auth):
    from core import security_centre as sc
    return await asyncio.to_thread(sc.overview, fresh)


@app.get("/api/security/events")
async def security_events(days: int = 7, p: Principal = Auth):
    from core import security_centre as sc
    return await asyncio.to_thread(sc.events, max(1, min(days, 30)), 300)


@app.get("/api/security/audit")
def security_audit(limit: int = 200, risk: str | None = None, source: str | None = None, q: str | None = None, p: Principal = Auth):
    from core import security_centre as sc
    return sc.audit(limit, risk, source, q)


@app.get("/api/network/overview")
def net_overview(p: Principal = Auth):
    """Network Command Centre: interfaces with live rates, gateway, DNS, Wi-Fi, Tailscale (read-only)."""
    from core.computer_control import network as net
    return {"interfaces": net.interfaces(), "gateway": net.gateway(), "dns": net.dns_servers(), "wifi": net.wifi(),
            "tailscale": net.tailscale(max_age=30)}


@app.get("/api/network/connections")
def net_connections(p: Principal = Auth):
    from core.computer_control import network as net
    return net.connections()


@app.get("/api/network/devices")
def net_devices(p: Principal = Auth):
    from core.computer_control import network as net
    return net.lan_devices(False)


@app.get("/api/system/overview")
def sys_overview(p: Principal = Auth):
    """System Control Centre: live metrics, disks and their throughput, network rates, GPU, sensors."""
    return {"snapshot": monitor.snapshot(), "disks": monitor.disks(), "net": monitor.network_rates(),
            "gpu": monitor.gpu(), "sensors": monitor.sensors()}


@app.get("/api/system/services")
def sys_services(scope: str = "system", p: Principal = Auth):
    return monitor.services("user" if scope == "user" else "system")


@app.get("/api/system/memory-by-app")
def sys_memory_by_app(p: Principal = Auth):
    return monitor.memory_by_app(15)


@app.get("/api/system/alerts")
def sys_alerts(p: Principal = Auth):
    return monitor.alerts()


class Thresholds(BaseModel):
    cpu: float | None = None
    mem: float | None = None
    disk: float | None = None


@app.put("/api/system/alerts")
def sys_set_alerts(body: Thresholds, p: Principal = Auth):
    try:
        return monitor.set_thresholds(body.cpu, body.mem, body.disk)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/system/processes")
def sys_processes(sort: str = "cpu", p: Principal = Auth):
    return system.processes(sort, 30)


@app.get("/api/system/apps")
def sys_apps(p: Principal = Auth):
    return system.list_apps()


@app.get("/api/ui/apps")
def ui_apps_list(p: Principal = Auth):
    """The JARVIS applications for the summoned navigation panel (documented in core/intelligence/ui_apps.py)."""
    from core.intelligence import ui_apps
    return ui_apps.listing(p.client)


class UiState(BaseModel):
    route: str


@app.post("/api/ui/state")
def ui_state(body: UiState, p: Principal = Auth):
    """The screen tells JARVIS which application it shows, so the assistant knows the context."""
    from core.intelligence import ui_apps
    return {"app": ui_apps.set_open(p.client, body.route[:40])}


@app.get("/api/system/busy")
def system_busy(p: Principal = Auth):
    """Work running inside JARVIS that a restart of the service would kill (module installs/updates, background jobs).
    Check this before restarting jarvis-core."""
    from core.computer_control import jobs as _jobs
    from modules.manager import manager as _mm
    mods = [{"id": j["id"], "module": j["module"], "action": j["action"], "started": j["started"],
             "last": (j["log"] or [""])[-1][:160]} for j in list(_mm.jobs.values()) if j["status"] == "running"]
    bg = [j for j in _jobs.recent(50) if j["status"] == "running"]
    from core import serious_builds
    mission = serious_builds.running()     # resumes after a restart, but loses the step in progress
    return {"busy": bool(mods or bg or mission), "module_jobs": mods, "background_jobs": bg, "serious_mission": mission}


@app.get("/api/jobs")
def jobs_list(p: Principal = Auth):
    from core.computer_control import jobs as _jobs
    return _jobs.recent(30)


@app.get("/api/jobs/{jid}")
def job_detail(jid: int, lines: int = 200, p: Principal = Auth):
    from core.computer_control import jobs as _jobs
    try:
        return _jobs.get(jid, lines)
    except KeyError as exc:
        raise HTTPException(404, str(exc))


@app.get("/api/system/docker")
def sys_docker(p: Principal = Auth):
    return system.docker_overview()


@app.get("/api/diagnostics")
def diagnostics_last(p: Principal = Auth):
    return diag.last_run()


@app.post("/api/diagnostics/run")
async def diagnostics_run(p: Principal = Auth):
    return await asyncio.to_thread(diag.run)


@app.get("/api/diagnostics/fixes")
def diagnostics_fixes(p: Principal = Auth):
    return [{"name": k, "description": v[0]} for k, v in diag.FIXES.items()]


# ------------------------------------------------------------------ files
@app.get("/api/files/list")
def files_list(path: str = "~", hidden: bool = False, p: Principal = Auth):
    try:
        return files.list_dir(path, hidden)
    except (PermissionError, FileNotFoundError, NotADirectoryError) as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/files/places")
def files_places(p: Principal = Auth):
    return files.places()


@app.get("/api/files/info")
async def files_info(path: str, p: Principal = Auth):
    try:
        return await asyncio.to_thread(files.info, path)
    except (PermissionError, FileNotFoundError) as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/files/raw")
def files_raw(path: str, p: Principal = Auth):
    """Inline file content for File Commander previews (images, PDF, audio, video, text). Same access as download."""
    import mimetypes
    f = files.resolve(path)
    if not f.is_file():
        raise HTTPException(404)
    if not os.access(f, os.R_OK):
        raise HTTPException(403, "Permission denied")
    mt = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
    if mt in ("text/html", "image/svg+xml", "application/xhtml+xml"):
        mt = "text/plain"                       # never render HTML/SVG from disk inside the JARVIS origin
    return FileResponse(f, media_type=mt, headers={"Content-Disposition": "inline", "X-Content-Type-Options": "nosniff",
                                                    "Content-Security-Policy": "sandbox; default-src 'none'"})


@app.get("/api/dev/projects")
async def dev_projects(p: Principal = Auth):
    from core import devstudio
    return await asyncio.to_thread(devstudio.projects)


class DevProject(BaseModel):
    path: str


@app.post("/api/dev/recent")
def dev_recent(body: DevProject, p: Principal = Auth):
    from core import devstudio
    try:
        return devstudio.remember_project(body.path)
    except (NotADirectoryError, PermissionError) as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/files/storage")
def files_storage(p: Principal = Auth):
    return files.storage_overview()


@app.get("/api/files/analyse")
async def files_analyse(path: str = "~", p: Principal = Auth):
    try:
        return await asyncio.to_thread(files.analyse, path, 45)
    except PermissionError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/files/recommendations")
async def files_recs(p: Principal = Auth):
    return await asyncio.to_thread(files.cleanup_recommendations)


@app.get("/api/files/duplicates")
async def files_dupes(path: str = "~/Downloads", p: Principal = Auth):
    return await asyncio.to_thread(files.duplicates, path)


@app.get("/api/files/history")
def files_history(p: Principal = Auth):
    return files.history(200)


@app.get("/api/files/download")
def files_download(path: str, p: Principal = Auth):
    try:
        f = files.resolve(path)
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    if not f.is_file():
        raise HTTPException(404)
    return FileResponse(f, filename=f.name)


# ------------------------------------------------------------------ personal: tasks, reminders, notes, calendar
class TaskIn(BaseModel):
    title: str | None = None
    notes: str | None = None
    due: str | None = None
    priority: int | None = None
    status: str | None = None


@app.get("/api/tasks")
def tasks(status: str = "open", p: Principal = Auth):
    return personal.list_tasks(status)


@app.post("/api/tasks")
def task_add(body: TaskIn, p: Principal = Auth):
    if not body.title:
        raise HTTPException(400, "title required")
    return personal.add_task(body.title, body.notes or "", body.due, body.priority or 2, p.client)


@app.patch("/api/tasks/{tid}")
def task_update(tid: int, body: TaskIn, p: Principal = Auth):
    return personal.update_task(tid, title=body.title, notes=body.notes, status=body.status, priority=body.priority,
                                due_at=body.due)


@app.delete("/api/tasks/{tid}")
def task_delete(tid: int, p: Principal = Auth):
    return {"deleted": personal.delete_task(tid)}


class ReminderIn(BaseModel):
    text: str
    when: str
    repeat: str | None = None
    channel: str = "notify"


@app.get("/api/reminders")
def reminders(p: Principal = Auth):
    return personal.list_reminders()


@app.post("/api/reminders")
def reminder_add(body: ReminderIn, p: Principal = Auth):
    try:
        return personal.add_reminder(body.text, body.when, body.repeat, body.channel)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.delete("/api/reminders/{rid}")
def reminder_delete(rid: int, p: Principal = Auth):
    return {"deleted": personal.delete_reminder(rid)}


class NoteIn(BaseModel):
    body: str | None = None
    title: str | None = None


@app.get("/api/notes")
def notes(q: str = "", p: Principal = Auth):
    return personal.list_notes(q)


@app.post("/api/notes")
def note_add(body: NoteIn, p: Principal = Auth):
    if not body.body:
        raise HTTPException(400, "body required")
    return personal.add_note(body.body, body.title or "")


@app.patch("/api/notes/{nid}")
def note_update(nid: int, body: NoteIn, p: Principal = Auth):
    return personal.update_note(nid, body.body, body.title)


@app.delete("/api/notes/{nid}")
def note_delete(nid: int, p: Principal = Auth):
    return {"deleted": personal.delete_note(nid)}


class EventIn(BaseModel):
    title: str
    start: str
    end: str | None = None
    location: str = ""
    description: str = ""


@app.get("/api/events")
def events(days: int = 31, start: float | None = None, p: Principal = Auth):
    return personal.list_events(min(days, 366), start)


@app.post("/api/events")
def event_add(body: EventIn, p: Principal = Auth):
    try:
        return personal.add_event(body.title, body.start, body.end, body.location, body.description)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.delete("/api/events/{eid}")
def event_delete(eid: int, p: Principal = Auth):
    return {"deleted": personal.delete_event(eid)}


@app.post("/api/events/sync")
async def events_sync(p: Principal = Auth):
    return await asyncio.to_thread(personal.sync_ics, kv.get("calendar_ics_urls", []))


# ------------------------------------------------------------------ briefing, notifications, info
@app.get("/api/briefing")
def briefing_latest(p: Principal = Auth):
    return briefing.latest()


@app.post("/api/briefing/run")
async def briefing_run(speak: bool = False, p: Principal = Auth):
    return await asyncio.to_thread(briefing.deliver, speak)


@app.get("/api/notifications")
def notif_list(unread: bool = False, p: Principal = Auth):
    return notifications.list_notifications(100, unread)


@app.post("/api/notifications/read")
def notif_read(nid: int | None = None, p: Principal = Auth):
    notifications.mark_read(nid)
    return {"ok": True}


@app.get("/api/weather")
async def weather(place: str | None = None, p: Principal = Auth):
    from backend.integrations import info
    try:
        return await asyncio.to_thread(info.weather, place)
    except Exception as exc:
        raise HTTPException(502, str(exc))


@app.get("/api/news")
async def news(tech: bool = False, p: Principal = Auth):
    from backend.integrations import info
    return await asyncio.to_thread(info.headlines, kv.get("tech_feeds" if tech else "news_feeds"), 8)


@app.get("/api/market/watchlist")
async def market_watchlist(p: Principal = Auth):
    from backend.integrations import info
    return await asyncio.to_thread(info.check_watchlist)


# ------------------------------------------------------------------ memory
class MemoryIn(BaseModel):
    content: str | None = None
    kind: str | None = None
    tags: str | None = None
    pinned: bool | None = None


@app.get("/api/memory")
def memory_list(q: str = "", kind: str | None = None, p: Principal = Auth):
    return store.search(q, kind)


@app.post("/api/memory")
def memory_add(body: MemoryIn, p: Principal = Auth):
    if not body.content:
        raise HTTPException(400, "content required")
    return store.add(body.content, body.kind or "fact", body.tags or "", p.client, bool(body.pinned))


@app.patch("/api/memory/{mid}")
def memory_update(mid: int, body: MemoryIn, p: Principal = Auth):
    return store.update(mid, content=body.content, kind=body.kind, tags=body.tags, pinned=body.pinned)


@app.delete("/api/memory/{mid}")
def memory_delete(mid: int, p: Principal = Auth):
    return {"deleted": store.delete(mid)}


# ------------------------------------------------------------------ calls
@app.get("/api/calls")
def calls(p: Principal = Auth):
    from backend.integrations.telephony import telephony
    return {"configured": telephony.configured(), "two_way": bool(telephony.public_url()), "history": telephony.history()}


class CallIn(BaseModel):
    message: str
    to: str | None = None


@app.post("/api/calls")
def call_create(body: CallIn, p: Principal = Auth):
    args = {"message": body.message} | ({"to": body.to} if body.to else {})
    return registry.execute("phone_call", args, p)


def _twilio_check(request: Request, form: dict) -> None:
    from backend.integrations.telephony import telephony
    url = telephony.public_url() + request.url.path
    if not telephony.verify(url, form, request.headers.get("X-Twilio-Signature", "")):
        raise HTTPException(403, "Invalid Twilio signature")


@app.post("/api/telephony/voice/{call_id}")
async def twilio_voice(call_id: int, request: Request):
    from backend.integrations.telephony import telephony
    form = dict(await request.form())
    _twilio_check(request, form)
    return Response(telephony.twiml_greeting(call_id), media_type="application/xml")


@app.post("/api/telephony/gather/{call_id}")
async def twilio_gather(call_id: int, request: Request):
    from backend.integrations.telephony import telephony
    form = dict(await request.form())
    _twilio_check(request, form)
    xml = await asyncio.to_thread(telephony.handle_speech, call_id, str(form.get("SpeechResult", "")))
    return Response(xml, media_type="application/xml")


@app.post("/api/telephony/status/{call_id}")
async def twilio_status(call_id: int, request: Request):
    from backend.integrations.telephony import telephony
    form = dict(await request.form())
    _twilio_check(request, form)
    telephony.status(call_id, str(form.get("CallStatus", "")))
    return PlainTextResponse("ok")


@app.get("/api/telephony/audio/{name}")
def twilio_audio(name: str):
    # Twilio fetches synthesized speech; names are unguessable content hashes
    if not name.startswith("tts-") or "/" in name:
        raise HTTPException(404)
    path = settings.audio_dir / name
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(path, media_type="audio/mpeg")


# ------------------------------------------------------------------ updates
@app.get("/api/updates")
async def updates_status(refresh: bool = False, p: Principal = Auth):
    st = await asyncio.to_thread(updater.status, refresh) if refresh or not updater._last_status else updater._last_status
    return {"status": st, "history": updater.history()}


@app.get("/api/updates/dependencies")
async def updates_deps(p: Principal = Auth):
    return await asyncio.to_thread(updater.check_dependencies)


@app.post("/api/updates/apply")
def updates_apply(branch: str | None = None, p: Principal = Auth):
    return registry.execute("apply_update", {"branch": branch} if branch else {}, p)


@app.post("/api/updates/{uid}/rollback")
def updates_rollback(uid: int, p: Principal = Depends(local_only)):
    try:
        return updater.rollback(uid)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/backups")
def backups(p: Principal = Auth):
    return [{"name": f.name, "size": f.stat().st_size, "created": f.stat().st_mtime}
            for f in sorted(settings.backup_dir.glob("jarvis-*.db"), reverse=True)]


@app.post("/api/backups")
def backup_now(p: Principal = Auth):
    return {"path": db.backup().name}


# ------------------------------------------------------------------ settings & usage
@app.get("/api/settings")
def settings_get(p: Principal = Auth):
    from core import credentials as _cred
    ai_key_names = set(_cred.BUILTIN_KEYS.values())          # provider keys: only a ••••last4 hint, managed in Settings → AI Providers
    keys = {k: {"configured": v, "masked": (("••••" + config.get(k)[-4:]) if len(config.get(k)) >= 8 else "••••") if (v and k in ai_key_names) else (mask(config.get(k)) if v else "")}
            for k, v in secret_store.configured().items()}
    return {"preferences": kv.all_settings(), "secrets": keys,
            "server": {"host": settings.host, "port": settings.port, "public_url": settings.public_base_url,
                       "data_dir": str(settings.data_dir), "version": VERSION}}


class PrefsIn(BaseModel):
    preferences: dict[str, Any]


@app.put("/api/settings")
def settings_put(body: PrefsIn, p: Principal = Auth):
    for k, v in body.preferences.items():
        if k == "tts_provider":
            raise HTTPException(400, "Kokoro is JARVIS's only voice engine; it cannot be switched. Change the Kokoro voice or speed instead.")
        if k not in kv.DEFAULTS and k not in ("summary_time", "public_url"):
            raise HTTPException(400, f"Unknown setting '{k}'")
        if k == "allowed_roots" and not p.is_local:
            raise HTTPException(403, "allowed_roots can only be changed from the desktop")
        if k in ("ai_models", "ai_manual_models", "ai_conversation_models", "agent_models", "custom_ai_base_url"):
            raise HTTPException(400, f"'{k}' is changed through Settings → AI model (/api/ai)")
        if k == "voice_buffer_s":
            try:
                v = float(v)
            except (TypeError, ValueError):
                raise HTTPException(400, "voice_buffer_s must be a number of seconds")
            if not 0 <= v <= 10:
                raise HTTPException(400, "voice_buffer_s must be between 0 and 10 seconds")
        if k in ("paper_starting_balance", "paper_fee_pct"):
            try:
                v = float(v)
            except (TypeError, ValueError):
                raise HTTPException(400, f"{k} must be a number")
            if (k == "paper_starting_balance" and v <= 0) or (k == "paper_fee_pct" and not 0 <= v <= 10):
                raise HTTPException(400, "paper_starting_balance must be positive; paper_fee_pct between 0 and 10")
        if k == "landing_page" and v not in ("city", "hub", "command"):
            raise HTTPException(400, "landing_page must be city, hub or command")
        if k == "discord_default_language" and v not in ("python", "javascript"):
            raise HTTPException(400, "discord_default_language must be python or javascript")
        if k == "ai_effort" and v not in ("low", "medium", "high"):
            raise HTTPException(400, "ai_effort must be low, medium or high")
        if k == "ai_provider":
            from core.intelligence import providers as _pv
            if v not in _pv.PROVIDERS and v != "auto":
                raise HTTPException(400, f"ai_provider must be auto or one of: {', '.join(_pv.PROVIDERS)}")
            ok, why = _pv.get(v).configured() if v != "auto" else (True, "")
            if not ok:
                raise HTTPException(409, f"Cannot switch to {_pv.get(v).name}: {why}")
        if k == "stt_provider" and v not in ("auto", "whisper"):
            raise HTTPException(400, "stt_provider must be 'auto' or 'whisper'")
        kv.set(k, v)
    if "location_name" in body.preferences and "latitude" not in body.preferences:
        try:
            from backend.integrations import info
            g = info.geocode(body.preferences["location_name"])
            kv.set("latitude", g["latitude"]); kv.set("longitude", g["longitude"])
        except Exception:
            pass
    bus.publish("settings.changed", {})
    return kv.all_settings()


class SecretsIn(BaseModel):
    secrets: dict[str, str]


@app.put("/api/settings/secrets")
def secrets_put(body: SecretsIn, p: Principal = Depends(local_only)):
    for k, v in body.secrets.items():
        if k not in config.SECRET_KEYS:
            raise HTTPException(400, f"Unknown secret '{k}'")
        secret_store.set(k, v.strip())
    return {k: v for k, v in secret_store.configured().items()}


@app.get("/api/usage")
def usage(days: int = 30, p: Principal = Auth):
    return engine.usage_summary(days)


@app.get("/api/status")
def status(p: Principal = Auth):
    """Everything the dashboard needs in one call."""
    from voice import fish_audio
    from backend.integrations.telephony import telephony
    return {
        "version": VERSION, "uptime": time.time() - scheduler.started_at, "clients": bus.client_count,
        "jobs": scheduler.job_status, "snapshot": monitor.snapshot(),
        "pending_approvals": len(registry.pending()),
        "unread_notifications": db.one("SELECT COUNT(*) AS n FROM notifications WHERE read=0")["n"],
        "open_tasks": db.one("SELECT COUNT(*) AS n FROM tasks WHERE status='open'")["n"],
        "integrations": {"openai": bool(config.get("openai_api_key")), "fish_audio": fish_audio.configured(),
                         # calls need Twilio *and* a public URL (Twilio fetches the Kokoro audio from it)
                         "telephony": telephony.configured() and bool(telephony.public_url()),
                         "email": bool(config.get("imap_host") and config.get("imap_user"))},
        "model": engine.active_model(),
        "provider": engine.provider(),
    }


# ------------------------------------------------------------------ evolution engine
from backend.api.evolution_routes import router as evolution_router  # noqa: E402  (needs principal/local_only above)

app.include_router(evolution_router)
from backend.api.modules_routes import router as modules_router  # noqa: E402
app.include_router(modules_router)
from backend.api.ai_routes import router as ai_router  # noqa: E402
app.include_router(ai_router)
from backend.api.sideapps_routes import router as sideapps_router  # noqa: E402
app.include_router(sideapps_router)
from backend.api.faceid_routes import router as faceid_router  # noqa: E402
app.include_router(faceid_router)
from backend.api.google_routes import router as google_router  # noqa: E402
app.include_router(google_router)
from backend.api.mobile_routes import router as mobile_router  # noqa: E402
app.include_router(mobile_router)
from backend.api.cyber_routes import router as cyber_router  # noqa: E402
app.include_router(cyber_router)
from backend.api.osint_routes import router as osint_router  # noqa: E402
app.include_router(osint_router)
from backend.api.github_routes import router as github_router  # noqa: E402
app.include_router(github_router)
from backend.api.registry_routes import router as registry_router  # noqa: E402
app.include_router(registry_router)
from backend.api.forensics_routes import router as forensics_router  # noqa: E402
app.include_router(forensics_router)
from backend.api.threat_routes import router as threat_router  # noqa: E402
app.include_router(threat_router)
from backend.api.aidev_routes import router as aidev_router  # noqa: E402
app.include_router(aidev_router)
from backend.api.research_routes import router as research_router  # noqa: E402
app.include_router(research_router)
from backend.api.downloads_routes import router as downloads_router  # noqa: E402
app.include_router(downloads_router)
from backend.api.vpn_routes import router as vpn_router  # noqa: E402
app.include_router(vpn_router)
from backend.api.privacy_routes import router as privacy_router  # noqa: E402
app.include_router(privacy_router)
from backend.api.city_routes import router as city_router  # noqa: E402
app.include_router(city_router)
from backend.api.ops_routes import router as ops_router  # noqa: E402
app.include_router(ops_router)
from backend.api.provider_routes import router as provider_router  # noqa: E402
app.include_router(provider_router)
from backend.api.trading_routes import router as trading_router  # noqa: E402
app.include_router(trading_router)
from backend.api.discord_routes import router as discord_router  # noqa: E402
app.include_router(discord_router)
from backend.api.terminal_routes import router as terminal_router  # noqa: E402
app.include_router(terminal_router)
from backend.api.discovery_routes import router as discovery_router  # noqa: E402
app.include_router(discovery_router)
from backend.api.device_routes import router as device_router  # noqa: E402
app.include_router(device_router)


# ------------------------------------------------------------------ system monitor (component status, real sources only)
@app.get("/api/monitor")
async def monitor_summary(p: Principal = Auth):
    import os as _os
    import psutil
    from core import downloads as _dl, terminal as _term, vpn as _vpn
    from modules.manager import manager as _mm

    def build():
        me = psutil.Process(_os.getpid())
        vpn_st = _vpn.status(with_ip=False)
        mods = [{"id": mid, "name": m.name, "enabled": m.enabled, "status": (_mm._health.get(mid) or {}).get("status", "unchecked")}
                for mid, m in _mm.modules.items()]
        kokoro = (_mm._health.get("kokoro") or {})
        dls = [d for d in _dl.recent(50) if d["status"] in ("queued", "downloading")]
        return {
            "snapshot": monitor.snapshot(),
            "backend": {"status": "running", "version": VERSION, "pid": me.pid, "uptime_s": time.time() - me.create_time(),
                        "rss": me.memory_info().rss, "threads": me.num_threads(), "ws_clients": bus.client_count},
            "frontend": {"status": "served", "detail": f"{WEB_DIR} served at /static; {bus.client_count} live client(s)"},
            "voice": {"status": kokoro.get("status", "unchecked"), "detail": kokoro.get("connected_detail") or kokoro.get("error")},
            "modules": mods,
            "terminal": {"sessions": [t for t in _term.list_sessions()]},
            "downloads": {"active": len(dls), "items": dls},
            "vpn": {"connected": vpn_st.get("connected", False), "profile": vpn_st.get("profile"), "error": vpn_st.get("error")},
        }
    return await asyncio.to_thread(build)


# ------------------------------------------------------------------ emergency stop + execution preferences
@app.post("/api/emergency_stop")
def emergency_stop(p: Principal = Auth):
    """Stop everything JARVIS is actively doing on this machine right now: background shell jobs, in-progress
    downloads, and any speech being generated or played. Does not touch module install/update jobs already
    mid-step (those finish or fail on their own) or anything already completed."""
    from core import downloads as _dl
    from core.computer_control import jobs as _jobs
    from voice import fish_audio, streaming
    stopped_jobs = _jobs.stop_all()
    stopped_downloads = _dl.cancel_all()
    stopped_local_speaker = fish_audio.speaker.stop()           # both must run unconditionally – no short-circuit
    stopped_streamed_segments = bool(streaming.cancel_all())
    stopped_speech = stopped_local_speaker or stopped_streamed_segments
    from core import terminal as _term
    interrupted = 0
    for t in _term.list_sessions():
        if t["alive"] and t.get("foreground") not in (None, "bash", "zsh", "sh", "fish"):
            try:
                _term.get(t["id"]).interrupt()      # Ctrl+C to the running program; the shell itself stays open
                interrupted += 1
            except Exception:
                pass
    result = {"terminal_programs_interrupted": interrupted, "background_jobs_stopped": stopped_jobs, "downloads_cancelled": stopped_downloads,
              "speech_stopped": bool(stopped_speech)}
    from security.policy import audit as _audit
    _audit(p, "emergency_stop", {}, "ok", result, "system", "moderate")
    bus.publish("emergency.stop", result)
    return result


@app.get("/api/execution-preferences")
def execution_preferences_list(p: Principal = Auth):
    from security.execution_prefs import categories
    return categories()


class ExecutionPreferenceIn(BaseModel):
    key: str
    enabled: bool


class PresetIn(BaseModel):
    preset: str
    enabled: bool = True


@app.post("/api/execution-preferences/preset")
def execution_preferences_preset(body: PresetIn, p: Principal = Auth):
    """Turn a named group of ordinary development categories on/off in one step (desktop only)."""
    if not p.is_local:
        raise HTTPException(403, "Execution preferences can only be changed from the desktop app.")
    from security.execution_prefs import PRESETS, apply_preset
    from security.policy import audit as _audit
    try:
        allowed = apply_preset(body.preset, body.enabled)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    _audit(p, "execution_preference.preset", body.model_dump(), "ok", {"categories": PRESETS[body.preset]}, "system", "moderate")
    return {"auto_approve": allowed, "preset_categories": PRESETS[body.preset]}


@app.put("/api/execution-preferences")
def execution_preferences_set(body: ExecutionPreferenceIn, p: Principal = Auth):
    if not p.is_local:
        raise HTTPException(403, "Execution preferences can only be changed from the desktop app.")
    from security.execution_prefs import set_auto_approved
    from security.policy import audit as _audit
    try:
        allowed = set_auto_approved(body.key, body.enabled)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    _audit(p, "execution_preference.set", {"key": body.key, "enabled": body.enabled}, "ok", allowed, "system", "moderate")
    return {"auto_approve": allowed}


# ------------------------------------------------------------------ static web app
if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.get("/manifest.webmanifest")
    def manifest():
        return FileResponse(WEB_DIR / "manifest.webmanifest", media_type="application/manifest+json")

    @app.get("/sw.js")
    def service_worker():
        return FileResponse(WEB_DIR / "sw.js", media_type="application/javascript")

    @app.get("/{path:path}")
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404)
        return FileResponse(WEB_DIR / "index.html")
