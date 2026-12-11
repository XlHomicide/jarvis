"""Shared privacy-layer logic: which service is active (NordVPN, Tor, other VPN), conflict rules and the history log."""
from __future__ import annotations

from database.db import db, now


def _schema() -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS privacy_history (
        id INTEGER PRIMARY KEY, provider TEXT NOT NULL, action TEXT NOT NULL, ok INTEGER, detail TEXT,
        ip_before TEXT, ip_after TEXT, at REAL NOT NULL)""")


def log(provider: str, action: str, ok: bool, detail: str = "", before: str | None = None, after: str | None = None) -> None:
    _schema()
    db.insert("privacy_history", provider=provider, action=action, ok=int(ok), detail=(detail or "")[:1000],
              ip_before=before, ip_after=after, at=now())


def history(provider: str | None = None, limit: int = 50) -> list[dict]:
    _schema()
    if provider:
        return db.query("SELECT * FROM privacy_history WHERE provider=? ORDER BY id DESC LIMIT ?", (provider, min(limit, 200)))
    return db.query("SELECT * FROM privacy_history ORDER BY id DESC LIMIT ?", (min(limit, 200),))


def overview(verify_tor: bool = True) -> dict:
    """Which privacy service is active right now, from live checks, plus routing-conflict warnings."""
    from core import nordvpn, tor_manager, vpn
    nord = nordvpn.status()
    tor = tor_manager.status(verify=False)
    if verify_tor and tor.get("bootstrapped"):
        tor = tor_manager.status(verify=True)        # proven through the Tor Project check service (cached for 60 s)
    try:
        other = [p for p in vpn.profiles() if p["active"]]
    except vpn.VpnError:
        other = []
    active = [n for n, on in (("nordvpn", nord.get("connected")), ("tor", tor.get("connected")), ("other_vpn", bool(other))) if on]
    warnings = []
    if nord.get("connected") and tor.get("running"):
        warnings.append("NordVPN and Tor are both active. Tor over a VPN is an unsupported combination here – turn one of them off.")
    if nord.get("connected") and other:
        warnings.append("NordVPN and another NetworkManager VPN are both connected; their tunnels will conflict.")
    if other and tor.get("running"):
        warnings.append("A NetworkManager VPN and Tor are both active.")
    if tor.get("running") and not tor.get("connected") and tor.get("bootstrap", {}).get("progress", 0) < 100:
        warnings.append("Tor has started but has not finished bootstrapping, so it is NOT yet a working Tor connection.")
    mode = active[0] if len(active) == 1 else ("conflict" if active else "disconnected")
    return {"mode": mode, "active": active, "warnings": warnings, "nordvpn": nord, "tor": tor,
            "other_vpn": [p["name"] for p in other]}


def refuse_if_conflict(starting: str, force: bool = False) -> None:
    """Raise if starting this service would create an unsupported combination (the owner can override with force)."""
    from core import nordvpn, tor_manager, vpn
    if force:
        return
    if starting == "nordvpn":
        if tor_manager.status().get("running"):
            raise ConflictError("Tor is running. NordVPN and Tor are not run together automatically – stop Tor first, or confirm the override.")
    elif starting == "tor":
        if nordvpn.status().get("connected"):
            raise ConflictError("NordVPN is connected. Starting Tor on top of a VPN is an unsupported routing setup here – disconnect NordVPN first, or confirm the override.")
        try:
            if any(p["active"] for p in vpn.profiles()):
                raise ConflictError("A NetworkManager VPN is connected. Disconnect it first, or confirm the override.")
        except vpn.VpnError:
            pass


class ConflictError(RuntimeError):
    pass
