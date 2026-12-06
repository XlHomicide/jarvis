"""NETWORK AGENT – the Network Command Centre's tools: interfaces, Wi-Fi, connections and listening ports, Tailscale,
devices on the LAN, and diagnostics. Everything is read-only except the LAN ping sweep (moderate: free on the desktop,
approval from a remote device). Nothing here can change Tailscale, enable Funnel or alter the firewall."""
from __future__ import annotations

from core.computer_control import network as net
from core.orchestration.registry import registry

N = "network"
_host = {"type": "object", "properties": {"host": {"type": "string", "description": "hostname or IP"}}, "required": ["host"]}


@registry.tool(N, "network_overview", "Network interfaces with live throughput, default gateway, DNS servers, current Wi-Fi and Tailscale state.")
def network_overview(a):
    ts = net.tailscale()
    return {"interfaces": [i for i in net.interfaces() if i["kind"] != "docker"], "gateway": net.gateway(), "dns": net.dns_servers(),
            "wifi": net.wifi().get("current"), "tailscale": {k: ts.get(k) for k in ("running", "funnel", "note")}}


@registry.tool(N, "internet_check", "Is the internet down or slow, and where: measures Wi-Fi signal, the router, the internet and DNS step by step.")
def internet_check(a):
    return net.internet_check()


@registry.tool(N, "wifi_networks", "Current Wi-Fi connection (signal, channel, rate) and nearby networks.",
               {"type": "object", "properties": {"rescan": {"type": "boolean"}}})
def wifi_networks(a):
    return net.wifi(bool(a.get("rescan")))


@registry.tool(N, "network_connections", "Which programs are connected to the internet, and which ports are open on this computer and "
               "who can reach them (this computer only / tailnet / local network / all networks).")
def network_connections(a):
    c = net.connections()
    return {"exposed_ports": c["exposed"], "listening": c["listening"][:60], "connections_by_program": c["by_program"],
            "established": c["established"][:60]}


@registry.tool(N, "tailscale_status", "Tailscale: this machine, the devices on the tailnet (online, direct or relayed), and whether serve/Funnel is on. Read-only.")
def tailscale_status(a):
    return net.tailscale()


@registry.tool(N, "lan_devices", "Devices on the local network (IP, MAC, maker, name). scan=true first ping-sweeps this computer's own "
               "private subnet so quiet devices appear too.", {"type": "object", "properties": {"scan": {"type": "boolean"}}},
               risk=lambda a: ("moderate", "ping sweep of the local network") if a.get("scan") else ("safe", "reads the neighbour table"))
def lan_devices(a):
    return net.lan_devices(bool(a.get("scan")))


@registry.tool(N, "ping_host", "Ping a host: reachability, latency, jitter and packet loss.",
               {"type": "object", "properties": {"host": {"type": "string"}, "count": {"type": "integer"}}, "required": ["host"]})
def ping_host(a):
    return net.ping(a["host"], a.get("count") or 4)


@registry.tool(N, "dns_lookup", "Resolve a hostname to its IP addresses and time the lookup.", _host)
def dns_lookup(a):
    return net.dns_lookup(a["host"])


@registry.tool(N, "traceroute", "The route packets take to a host, hop by hop with latency.", _host)
def traceroute(a):
    return net.traceroute(a["host"])
