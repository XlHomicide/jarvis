"""NordVPN + Tor tools for the VPN agent. Every tool calls the real backend (official NordVPN client, JARVIS's Tor) and returns what
actually happened, including errors. No tool can change the kill switch, install software or read credentials."""
from __future__ import annotations

from core import nordvpn, privacy, tor_manager
from core.orchestration.registry import registry

V = "vpn"
STR = {"type": "string"}


def _p(required=(), **props):
    return {"type": "object", "properties": props, "required": list(required)}


@registry.tool(V, "privacy_status", "Which privacy service is active right now (NordVPN, Tor, another VPN, or none), verified live, with any routing-conflict warnings.")
def privacy_status(a):
    return privacy.overview()


@registry.tool(V, "nordvpn_status", "Real NordVPN client status: installed, logged in, connected server, country, city, uptime.")
def nordvpn_status(a):
    return nordvpn.status()


@registry.tool(V, "nordvpn_list_countries", "Countries and specialty server groups the NordVPN client offers.")
def nordvpn_list_countries(a):
    return nordvpn.catalogue()


@registry.tool(V, "nordvpn_connect", "Connect NordVPN (official client). Give a country (e.g. UK, Germany), a city or a specialty group; none = fastest server. "
               "Verifies the result by comparing public IPs. Refuses if Tor is running.",
               _p(country=STR, city=STR, group=STR), risk="moderate")
def nordvpn_connect(a):
    return nordvpn.connect(a.get("city") or a.get("country"), a.get("group"))


@registry.tool(V, "nordvpn_disconnect", "Disconnect NordVPN.", risk="moderate")
def nordvpn_disconnect(a):
    return nordvpn.disconnect()


@registry.tool(V, "nordvpn_reconnect", "Reconnect NordVPN (same country).", risk="moderate")
def nordvpn_reconnect(a):
    return nordvpn.reconnect()


@registry.tool(V, "nordvpn_diagnose", "Diagnose why NordVPN will not work: app installed, daemon, group membership, login, last real error.")
def nordvpn_diagnose(a):
    return nordvpn.diagnose()


@registry.tool(V, "tor_status", "Real Tor state: process, bootstrap progress from Tor itself, circuits, and (verify=true) proof that traffic exits via Tor.",
               _p(verify={"type": "boolean"}))
def tor_status(a):
    return tor_manager.status(verify=bool(a.get("verify", True)))


@registry.tool(V, "tor_start", "Start JARVIS's Tor (user-mode SOCKS proxy; no system routing changes). It is only 'connected' after bootstrap 100% and verification.",
               risk="moderate")
def tor_start(a):
    return tor_manager.start()


@registry.tool(V, "tor_stop", "Stop JARVIS's Tor.", risk="moderate")
def tor_stop(a):
    return tor_manager.stop()


@registry.tool(V, "tor_restart", "Restart JARVIS's Tor (new circuits).", risk="moderate")
def tor_restart(a):
    return tor_manager.restart()


@registry.tool(V, "tor_check", "Check whether Tor is really working: bootstrap + the Tor Project's exit check through the SOCKS port.")
def tor_check(a):
    return tor_manager.status(verify=True)


@registry.tool(V, "tor_diagnose", "Diagnose Tor: install, configuration, process, bootstrap, log warnings, exit verification.")
def tor_diagnose(a):
    return tor_manager.diagnose()
