"""VPN AGENT – every tool calls the real VPN manager (core/vpn.py); nothing is simulated."""
from __future__ import annotations

from core import vpn
from core.orchestration.registry import registry

V = "vpn"
STR = {"type": "string"}


def _p(required=(), **props):
    return {"type": "object", "properties": props, "required": list(required)}


@registry.tool(V, "vpn_status", "Real VPN status: connected profile, public IP and location, duration, DNS servers, "
               "and whether protection was verified (public IP changed).")
def vpn_status(a):
    return vpn.status()


@registry.tool(V, "vpn_list_profiles", "VPN/WireGuard profiles known to NetworkManager (with favourites).")
def vpn_list_profiles(a):
    return vpn.profiles()


@registry.tool(V, "vpn_connect", "Connect a VPN profile (by name) through NetworkManager. Verifies the result by comparing public IPs.",
               _p(["profile"], profile=STR), risk="moderate")
def vpn_connect(a):
    return vpn.connect(a["profile"])


@registry.tool(V, "vpn_disconnect", "Disconnect the active VPN.", risk="moderate")
def vpn_disconnect(a):
    return vpn.disconnect()


@registry.tool(V, "vpn_reconnect", "Reconnect the current (or last used) VPN.", risk="moderate")
def vpn_reconnect(a):
    return vpn.reconnect()


@registry.tool(V, "vpn_diagnose", "Diagnose why a VPN will not connect: NetworkManager, plug-ins, profiles, last real error.",
               _p(profile=STR))
def vpn_diagnose(a):
    return vpn.diagnose(a.get("profile"))


@registry.tool(V, "vpn_dns_check", "Check whether DNS servers on the physical link could bypass the VPN (configuration check).")
def vpn_dns_check(a):
    return vpn.dns_leak_check()
