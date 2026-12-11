"""/api/privacy, /api/nordvpn, /api/tor – the VPN & Privacy section. Status is readable by any signed-in client; changes go through
the tool registry (risk rules + audit). Kill switch, Tor config, installer terminals and overrides are desktop-only."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.api.app import local_only, principal
from core import nordvpn, privacy, terminal, tor_manager
from core.orchestration.registry import registry
from security.auth import Principal
from security.policy import audit

router = APIRouter(prefix="/api")
Auth = Depends(principal)
Local = Depends(local_only)


def _err(exc: Exception, code: int = 400):
    raise HTTPException(code, str(exc))


@router.get("/privacy/overview")
async def overview(p: Principal = Auth):
    return await asyncio.to_thread(privacy.overview)


@router.get("/privacy/history")
def history(provider: str | None = None, p: Principal = Auth):
    return privacy.history(provider)


# ------------------------------------------------------------------ NordVPN
@router.get("/nordvpn/status")
async def n_status(p: Principal = Auth):
    return await asyncio.to_thread(nordvpn.status)


@router.get("/nordvpn/settings")
async def n_settings(p: Principal = Auth):
    return await asyncio.to_thread(nordvpn.settings)


@router.get("/nordvpn/catalogue")
async def n_catalogue(p: Principal = Auth):
    try:
        return await asyncio.to_thread(nordvpn.catalogue)
    except nordvpn.NordError as exc:
        _err(exc, 409)


@router.get("/nordvpn/cities")
async def n_cities(country: str, p: Principal = Auth):
    try:
        return await asyncio.to_thread(nordvpn.cities, country)
    except nordvpn.NordError as exc:
        _err(exc)


@router.get("/nordvpn/diagnose")
async def n_diagnose(p: Principal = Auth):
    return await asyncio.to_thread(nordvpn.diagnose)


class ConnectIn(BaseModel):
    country: str | None = None
    city: str | None = None
    group: str | None = None
    force: bool = False


@router.post("/nordvpn/connect")
async def n_connect(body: ConnectIn, p: Principal = Auth):
    if body.force:
        if not p.is_local:
            raise HTTPException(403, "Overriding the Tor/VPN conflict check is only possible from the desktop.")
        try:
            r = await asyncio.to_thread(nordvpn.connect, body.city or body.country, body.group, True)
        except (nordvpn.NordError, privacy.ConflictError) as exc:
            _err(exc, 409)
        audit(p, "nordvpn.connect_forced", body.model_dump(), "ok", None, "vpn", "moderate")
        return {"ok": True, "result": r}
    return await asyncio.to_thread(registry.execute, "nordvpn_connect", {k: v for k, v in body.model_dump().items() if k != "force" and v}, p)


@router.post("/nordvpn/disconnect")
async def n_disconnect(p: Principal = Auth):
    return await asyncio.to_thread(registry.execute, "nordvpn_disconnect", {}, p)


@router.post("/nordvpn/reconnect")
async def n_reconnect(p: Principal = Auth):
    return await asyncio.to_thread(registry.execute, "nordvpn_reconnect", {}, p)


class SetIn(BaseModel):
    name: str
    value: str
    confirm: bool = False


@router.post("/nordvpn/set")
async def n_set(body: SetIn, p: Principal = Local):
    """Official-client options (kill switch, auto-connect, technology, protocol). The kill switch needs explicit confirmation."""
    if body.name == "killswitch" and body.value == "on" and not body.confirm:
        raise HTTPException(400, "Turning the kill switch on blocks ALL internet traffic whenever the VPN is not connected. Confirm to proceed.")
    try:
        r = await asyncio.to_thread(nordvpn.set_option, body.name, body.value)
    except nordvpn.NordError as exc:
        audit(p, "nordvpn.set", body.model_dump(), "error", str(exc), "vpn", "dangerous")
        _err(exc)
    audit(p, "nordvpn.set", {"name": body.name, "value": body.value}, "ok", None, "vpn", "dangerous")
    return r


@router.get("/nordvpn/installer")
async def n_installer(p: Principal = Local):
    try:
        return await asyncio.to_thread(nordvpn.installer_script)
    except Exception as exc:                    # network failure etc. – shown to the user, not hidden
        raise HTTPException(502, f"Could not fetch the official installer: {type(exc).__name__}: {exc}")


class TermIn(BaseModel):
    what: str            # "login" | "install"


@router.post("/nordvpn/terminal")
def n_terminal(body: TermIn, p: Principal = Local):
    """Open a Kali Terminal tab and type the NordVPN login/install command for you. Login runs; the installer is only TYPED –
    you read it (shown on the page) and press Enter yourself. Passwords and tokens never pass through JARVIS."""
    if body.what not in ("login", "install"):
        raise HTTPException(400, "what must be 'login' or 'install'")
    s = terminal.open_session(None, f"NordVPN {body.what}")
    sess = terminal.get(s["id"])
    import time as _t
    _t.sleep(0.6)
    sess.write((("nordvpn login\n") if body.what == "login" else nordvpn.INSTALL_COMMAND).encode())
    audit(p, "nordvpn.terminal", {"what": body.what}, "ok", {"session": s["id"]}, "vpn", "dangerous")
    return {"session": s["id"], "typed": "nordvpn login" if body.what == "login" else nordvpn.INSTALL_COMMAND, "needs_enter": body.what == "install"}


# ------------------------------------------------------------------ Tor
@router.get("/tor/status")
async def t_status(verify: bool = False, p: Principal = Auth):
    return await asyncio.to_thread(tor_manager.status, verify)


@router.get("/tor/diagnose")
async def t_diagnose(p: Principal = Auth):
    return await asyncio.to_thread(tor_manager.diagnose)


@router.get("/tor/usage")
def t_usage(p: Principal = Auth):
    return tor_manager.usage()


@router.get("/tor/log")
def t_log(p: Principal = Local):
    return {"log": tor_manager.log_tail(80)}


class ForceIn(BaseModel):
    force: bool = False


async def _tor(tool: str, body: ForceIn | None, p: Principal):
    if body and body.force:
        if not p.is_local:
            raise HTTPException(403, "Overriding the VPN/Tor conflict check is only possible from the desktop.")
        fn = {"tor_start": tor_manager.start, "tor_restart": tor_manager.restart}.get(tool)
        try:
            r = await asyncio.to_thread(fn, True)
        except (tor_manager.TorError, privacy.ConflictError) as exc:
            _err(exc, 409)
        audit(p, f"{tool}_forced", {}, "ok", None, "vpn", "moderate")
        return {"ok": True, "result": r}
    return await asyncio.to_thread(registry.execute, tool, {}, p)


@router.post("/tor/start")
async def t_start(body: ForceIn = ForceIn(), p: Principal = Auth):
    return await _tor("tor_start", body, p)


@router.post("/tor/stop")
async def t_stop(p: Principal = Auth):
    return await _tor("tor_stop", None, p)


@router.post("/tor/restart")
async def t_restart(body: ForceIn = ForceIn(), p: Principal = Auth):
    return await _tor("tor_restart", body, p)


class TorCfgIn(BaseModel):
    socks_port: int | None = None
    control_port: int | None = None
    exit_countries: list[str] | None = None
    strict_exit: bool | None = None
    bridges: list[str] | None = None


@router.get("/tor/config")
def t_config(p: Principal = Auth):
    return tor_manager.config()


@router.put("/tor/config")
def t_set_config(body: TorCfgIn, p: Principal = Local):
    try:
        cfg = tor_manager.set_config({k: v for k, v in body.model_dump().items() if v is not None})
        ok, why = tor_manager.verify_config()
    except tor_manager.TorError as exc:
        _err(exc)
    audit(p, "tor.config", {k: v for k, v in cfg.items() if k != "bridges"}, "ok" if ok else "error", None if ok else why, "vpn", "moderate")
    return {"config": cfg, "valid": ok, "detail": None if ok else why, "restart_needed": bool(tor_manager._pid())}
