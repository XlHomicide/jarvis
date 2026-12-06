"""NETWORK COMMAND CENTRE – what the network is doing, measured on this machine.

Read-only views (interfaces and live throughput, Wi-Fi, connections and the programs behind them, listening ports and
whether they are reachable from the LAN, Tailscale peers and serve/Funnel status, devices on the local network) plus
diagnostics (ping, DNS, traceroute, "is my internet down / slow").

Rules kept here:
* nothing changes the Tailscale configuration – Funnel/serve are only reported (JARVIS stays tailnet-only);
* an active LAN scan only ever covers this computer's own private subnet (at most a /22) and uses a plain ping scan
  (nmap -sn, no root, no port scanning of other people's devices);
* hostnames given to ping/traceroute/DNS are validated so they can never be read as command-line options;
* no speed test or public-IP lookup is run silently – they would send traffic to third parties.
"""
from __future__ import annotations

import ipaddress
import json
import re
import shutil
import socket
import subprocess
import threading
import time

import psutil

_prev: dict[str, tuple[float, float, float]] = {}
_lock = threading.Lock()
HOST_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$|^[0-9a-fA-F:]+$")


def _run(argv: list[str], timeout: float = 15) -> tuple[int, str, str]:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, "", f"{argv[0]} is not installed"
    except subprocess.TimeoutExpired:
        return 124, "", f"{argv[0]} timed out after {timeout:.0f} s"


def check_host(host: str) -> str:
    host = (host or "").strip()
    if not HOST_RE.match(host) or host.startswith("-"):
        raise ValueError(f"'{host}' is not a valid hostname or IP address")
    return host


# ------------------------------------------------------------------ interfaces
def interfaces() -> list[dict]:
    now = time.time()
    stats, addrs, io = psutil.net_if_stats(), psutil.net_if_addrs(), psutil.net_io_counters(pernic=True)
    out = []
    for name, st in stats.items():
        c = io.get(name)
        rx = tx = None
        if c:
            with _lock:
                prev = _prev.get(name)
                _prev[name] = (c.bytes_recv, c.bytes_sent, now)
            if prev and now > prev[2]:
                rx = max(0.0, (c.bytes_recv - prev[0]) / (now - prev[2]))
                tx = max(0.0, (c.bytes_sent - prev[1]) / (now - prev[2]))
        ips, mac = [], None
        for a in addrs.get(name, []):
            if a.family == socket.AF_INET:
                ips.append(f"{a.address}/{ipaddress.IPv4Network(f'0.0.0.0/{a.netmask}').prefixlen}" if a.netmask else a.address)
            elif a.family == socket.AF_INET6:
                ips.append(a.address.split("%")[0])
            elif a.family == psutil.AF_LINK:
                mac = a.address
        kind = ("loopback" if name == "lo" else "tailscale" if name.startswith("tailscale") else
                "wifi" if name.startswith(("wl", "wlan")) else "docker" if name.startswith(("docker", "br-", "veth")) else
                "ethernet" if name.startswith(("en", "eth")) else "other")
        out.append({"name": name, "kind": kind, "up": st.isup, "speed_mbps": st.speed or None, "mtu": st.mtu, "mac": mac,
                    "addresses": ips, "recv_bps": rx, "sent_bps": tx,
                    "total_recv": c.bytes_recv if c else 0, "total_sent": c.bytes_sent if c else 0,
                    "errors": (c.errin + c.errout) if c else 0, "dropped": (c.dropin + c.dropout) if c else 0})
    order = {"wifi": 0, "ethernet": 0, "tailscale": 1, "docker": 3, "loopback": 4}
    return sorted(out, key=lambda i: (not i["up"], order.get(i["kind"], 2), i["name"]))


def gateway() -> dict | None:
    rc, out, _ = _run(["ip", "-j", "route", "show", "default"], 5)
    try:
        r = json.loads(out)[0] if rc == 0 and out.strip() else None
    except (ValueError, IndexError):
        return None
    return {"ip": r.get("gateway"), "interface": r.get("dev")} if r else None


def dns_servers() -> list[str]:
    try:
        return [l.split()[1] for l in open("/etc/resolv.conf") if l.startswith("nameserver")]
    except OSError:
        return []


# ------------------------------------------------------------------ Wi-Fi
def wifi(rescan: bool = False) -> dict:
    if not shutil.which("nmcli"):
        return {"available": False, "note": "NetworkManager (nmcli) is not installed."}
    rc, out, err = _run(["nmcli", "-t", "-e", "yes", "-f", "IN-USE,SSID,BSSID,SIGNAL,CHAN,RATE,SECURITY", "device", "wifi", "list",
                         "--rescan", "yes" if rescan else "no"], 30 if rescan else 10)
    if rc != 0:
        return {"available": False, "note": (err or "Wi-Fi list unavailable").strip()}
    nets = []
    for line in out.splitlines():
        f = re.split(r"(?<!\\):", line)
        if len(f) < 7:
            continue
        f = [x.replace("\\:", ":") for x in f]
        nets.append({"connected": f[0] == "*", "ssid": f[1] or "(hidden)", "bssid": f[2], "signal": int(f[3] or 0),
                     "channel": f[4], "rate": f[5], "security": f[6] or "open"})
    seen, unique = set(), []
    for n in sorted(nets, key=lambda n: (not n["connected"], -n["signal"])):
        if n["ssid"] in seen and not n["connected"]:
            continue
        seen.add(n["ssid"])
        unique.append(n)
    cur = next((n for n in unique if n["connected"]), None)
    return {"available": True, "current": cur, "networks": unique[:30],
            "quality": None if not cur else "excellent" if cur["signal"] >= 75 else "good" if cur["signal"] >= 55
            else "fair" if cur["signal"] >= 35 else "poor"}


# ------------------------------------------------------------------ connections and ports
def _exposure(ip: str) -> str:
    if ip in ("0.0.0.0", "::", "*"):
        return "all networks"
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return "unknown"
    if a.is_loopback:
        return "this computer only"
    if a in ipaddress.ip_network("100.64.0.0/10") or a in ipaddress.ip_network("fd7a:115c:a1e0::/48"):
        return "tailnet only"
    return "local network" if a.is_private else "internet-facing address"


def connections() -> dict:
    """Listening ports and established connections with the owning program (other users' programs need root to name)."""
    names: dict[int, str] = {}
    try:
        conns = psutil.net_connections(kind="inet")
    except psutil.AccessDenied:
        conns = []
    for c in conns:
        if c.pid and c.pid not in names:
            try:
                names[c.pid] = psutil.Process(c.pid).name()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                names[c.pid] = "?"
    listening, established = {}, []
    for c in conns:
        proto = "tcp" if c.type == socket.SOCK_STREAM else "udp"
        prog = names.get(c.pid) if c.pid else None
        if (proto == "tcp" and c.status == psutil.CONN_LISTEN) or (proto == "udp" and not c.raddr):
            exp = _exposure(c.laddr.ip)
            key = (proto, c.laddr.port, exp)            # IPv4 and IPv6 sockets of the same service count once
            if key not in listening:
                listening[key] = {"proto": proto, "address": c.laddr.ip, "port": c.laddr.port, "program": prog or "(another user / system)",
                                  "pid": c.pid, "reachable_from": exp}
            elif prog and listening[key]["program"].startswith("("):
                listening[key].update(program=prog, pid=c.pid)
        elif c.raddr and c.status == psutil.CONN_ESTABLISHED:
            established.append({"proto": proto, "local": f"{c.laddr.ip}:{c.laddr.port}", "remote_ip": c.raddr.ip,
                                "remote_port": c.raddr.port, "program": prog or "(another user / system)", "pid": c.pid})
    by_prog: dict[str, int] = {}
    for e in established:
        by_prog[e["program"]] = by_prog.get(e["program"], 0) + 1
    lst = sorted(listening.values(), key=lambda x: (x["reachable_from"] == "this computer only", x["port"]))
    return {"listening": lst, "established": established[:300],
            "by_program": sorted(({"program": k, "connections": v} for k, v in by_prog.items()), key=lambda x: -x["connections"]),
            "exposed": [x for x in lst if x["reachable_from"] in ("all networks", "local network", "internet-facing address")
                        and x["proto"] == "tcp"]}


# ------------------------------------------------------------------ Tailscale
_ts_cache: list = [0.0, None]


def tailscale(max_age: float = 0) -> dict:
    """max_age > 0 reuses a reading that recent (the live overview polls every few seconds)."""
    if max_age and _ts_cache[1] is not None and time.time() - _ts_cache[0] < max_age:
        return _ts_cache[1]
    r = _tailscale()
    _ts_cache[:] = [time.time(), r]
    return r


def _tailscale() -> dict:
    if not shutil.which("tailscale"):
        return {"installed": False}
    rc, out, err = _run(["tailscale", "status", "--json"], 20)
    try:
        d = json.loads(out)
    except ValueError:
        return {"installed": True, "running": False, "note": (err or "tailscale status failed").strip()[:200]}
    peers = [{"name": p.get("HostName"), "dns": (p.get("DNSName") or "").rstrip("."), "os": p.get("OS"), "online": p.get("Online"),
              "ip": (p.get("TailscaleIPs") or [None])[0], "last_seen": p.get("LastSeen"),
              "direct": bool(p.get("CurAddr")), "relay": p.get("Relay"), "exit_node": p.get("ExitNode", False),
              "rx": p.get("RxBytes", 0), "tx": p.get("TxBytes", 0)} for p in (d.get("Peer") or {}).values()]
    s = d.get("Self") or {}
    rc2, sout, _ = _run(["tailscale", "serve", "status", "--json"], 10)
    funnel = False
    try:
        cfg = json.loads(sout) if rc2 == 0 and sout.strip() else {}
        funnel = any(bool(v) for v in (cfg.get("AllowFunnel") or {}).values())
    except ValueError:
        cfg = {}
    return {"installed": True, "running": d.get("BackendState") == "Running", "state": d.get("BackendState"),
            "self": {"name": s.get("HostName"), "dns": (s.get("DNSName") or "").rstrip("."), "ips": s.get("TailscaleIPs")},
            "tailnet": (d.get("CurrentTailnet") or {}).get("Name"), "peers": sorted(peers, key=lambda p: (not p["online"], p["name"] or "")),
            "serve": bool(cfg.get("TCP") or cfg.get("Web")), "funnel": funnel,
            "note": "JARVIS is reachable only inside your tailnet." if not funnel else
                    "WARNING: Tailscale Funnel is ON – something on this machine is published to the public internet."}


# ------------------------------------------------------------------ devices on the LAN
_vendors: dict[str, str] | None = None


def vendor(mac: str | None) -> str | None:
    global _vendors
    if not mac:
        return None
    if _vendors is None:
        _vendors = {}
        try:
            for line in open("/usr/share/nmap/nmap-mac-prefixes", encoding="utf-8", errors="replace"):
                if line[:1] != "#" and len(line) > 7:
                    _vendors[line[:6].upper()] = line[7:].strip()
        except OSError:
            pass
    pfx = mac.replace(":", "").upper()[:6]
    if int(pfx[1], 16) & 2:                       # locally administered (randomised) – phones do this for privacy
        return "private (randomised) address"
    return _vendors.get(pfx)


def local_subnet() -> ipaddress.IPv4Network | None:
    gw = gateway()
    if not gw:
        return None
    for a in psutil.net_if_addrs().get(gw["interface"], []):
        if a.family == socket.AF_INET and a.netmask:
            net = ipaddress.IPv4Network(f"{a.address}/{a.netmask}", strict=False)
            return net if net.is_private and net.prefixlen >= 22 else None
    return None


def lan_devices(scan: bool = False) -> dict:
    """Devices this computer has seen on the local network (neighbour table). scan=True first runs a ping sweep of the
    computer's own private subnet so quiet devices show up too."""
    net = local_subnet()
    scanned, answered = None, []
    if scan:
        if not net:
            raise ValueError("No private local subnet (/22 or smaller) to scan – only your own network is ever scanned.")
        if not shutil.which("nmap"):
            raise ValueError("nmap is not installed.")
        rc, out, err = _run(["nmap", "-sn", "-n", "--max-retries", "1", "-T4", str(net)], 120)
        answered = re.findall(r"Nmap scan report for (\d+\.\d+\.\d+\.\d+)", out)
        scanned = {"subnet": str(net), "ok": rc == 0, "hosts_up": len(re.findall(r"Host is up", out))}
    rc, out, _ = _run(["ip", "-j", "neigh"], 5)
    try:
        rows = json.loads(out) if rc == 0 else []
    except ValueError:
        rows = []
    gw = (gateway() or {}).get("ip")
    mine = {a.address for addrs in psutil.net_if_addrs().values() for a in addrs if a.family == socket.AF_INET}
    devices = []
    for r in rows:
        ip, mac, state = r.get("dst"), r.get("lladdr"), (r.get("state") or ["?"])[0]
        if not mac or state == "FAILED" or ":" in (ip or ""):
            continue
        try:
            if net and ipaddress.ip_address(ip) not in net:
                continue
        except ValueError:
            continue
        devices.append({"ip": ip, "mac": mac, "vendor": vendor(mac), "state": state.lower(), "router": ip == gw})
    known = {d["ip"] for d in devices} | mine
    for ip in answered:                          # answered the sweep but not (yet) in the neighbour table
        if ip not in known:
            devices.append({"ip": ip, "mac": None, "vendor": None, "state": "answered scan", "router": ip == gw})
    for d in devices:
        try:
            d["name"] = socket.gethostbyaddr(d["ip"])[0]
        except (OSError, UnicodeError):
            d["name"] = None
    devices.sort(key=lambda d: (not d["router"], tuple(int(x) for x in d["ip"].split("."))))
    return {"subnet": str(net) if net else None, "this_computer": sorted(mine - {"127.0.0.1"}), "devices": devices, "scan": scanned}


# ------------------------------------------------------------------ diagnostics
def ping(host: str, count: int = 4) -> dict:
    host = check_host(host)
    count = max(1, min(int(count), 10))
    rc, out, err = _run(["ping", "-c", str(count), "-W", "2", "-i", "0.3", host], 10 + count * 3)
    m = re.search(r"(\d+) packets transmitted, (\d+) received", out)
    rtt = re.search(r"= ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+) ms", out)
    res = {"host": host, "reachable": bool(m and int(m.group(2)) > 0)}
    if m:
        res["loss_percent"] = round(100 * (1 - int(m.group(2)) / int(m.group(1))))
    if rtt:
        res.update(min_ms=float(rtt.group(1)), avg_ms=float(rtt.group(2)), max_ms=float(rtt.group(3)), jitter_ms=float(rtt.group(4)))
    if not m:
        res["error"] = (err or out).strip()[:200] or "ping failed"
    return res


def dns_lookup(name: str) -> dict:
    name = check_host(name)
    t = time.time()
    try:
        infos = socket.getaddrinfo(name, None)
    except socket.gaierror as exc:
        return {"name": name, "resolved": False, "error": str(exc), "servers": dns_servers()}
    return {"name": name, "resolved": True, "addresses": sorted({i[4][0] for i in infos}),
            "time_ms": round((time.time() - t) * 1000, 1), "servers": dns_servers()}


def traceroute(host: str) -> dict:
    host = check_host(host)
    if not shutil.which("traceroute"):
        return {"host": host, "error": "traceroute is not installed"}
    rc, out, err = _run(["traceroute", "-n", "-q", "1", "-w", "2", "-m", "20", host], 70)
    hops = []
    for line in out.splitlines()[1:]:
        m = re.match(r"\s*(\d+)\s+(\S+)(?:\s+([\d.]+) ms)?", line)
        if m:
            hops.append({"hop": int(m.group(1)), "ip": None if m.group(2) == "*" else m.group(2),
                         "ms": float(m.group(3)) if m.group(3) else None})
    return {"host": host, "hops": hops, **({"error": err.strip()[:200]} if rc and not hops else {})}


def internet_check() -> dict:
    """Is the internet down or slow, and where: Wi-Fi signal → router → internet → DNS, each step measured."""
    gw = gateway()
    w = wifi()
    steps = {"gateway": gw}
    steps["router"] = ping(gw["ip"], 4) if gw and gw.get("ip") else {"reachable": False, "error": "no default route"}
    steps["internet"] = ping("1.1.1.1", 4)
    steps["dns"] = dns_lookup("example.com")
    findings = []
    cur = w.get("current") if w.get("available") else None
    if not gw:
        findings.append("This computer has no route to any network – it isn't connected (check Wi-Fi or the cable).")
    elif not steps["router"]["reachable"]:
        findings.append(f"Your router ({gw['ip']}) isn't answering – the problem is between this computer and the router"
                        + (f" (Wi-Fi signal {cur['signal']}%)." if cur else "."))
    elif not steps["internet"]["reachable"]:
        findings.append("The router answers but the internet doesn't – the outage is at the router or your provider.")
    elif not steps["dns"]["resolved"]:
        findings.append("The internet is reachable but names don't resolve – DNS is broken (servers: "
                        + ", ".join(steps["dns"]["servers"]) + ").")
    else:
        findings.append(f"Internet is up: router {steps['router'].get('avg_ms', '?')} ms, internet {steps['internet'].get('avg_ms', '?')} ms, "
                        f"DNS {steps['dns']['time_ms']} ms.")
        if (steps["router"].get("avg_ms") or 0) > 30 or (steps["router"].get("loss_percent") or 0) > 0:
            findings.append(f"The link to your router is poor ({steps['router'].get('avg_ms')} ms, "
                            f"{steps['router'].get('loss_percent')}% loss) – usually Wi-Fi signal or interference.")
        elif (steps["internet"].get("avg_ms") or 0) > 120 or (steps["internet"].get("loss_percent") or 0) > 0:
            findings.append(f"Your local link is fine but the internet is slow ({steps['internet'].get('avg_ms')} ms, "
                            f"{steps['internet'].get('loss_percent')}% loss) – the delay is at your provider.")
    if cur and cur["signal"] < 40:
        findings.append(f"Wi-Fi signal is weak ({cur['signal']}% on '{cur['ssid']}'); moving closer to the router would help.")
    return {"findings": findings, "wifi": cur, **steps}
