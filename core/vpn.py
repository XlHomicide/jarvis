"""VPN manager: controls the real NetworkManager VPN/WireGuard connections on this Kali machine.

Everything reported here is read from the operating system (nmcli, /sys/class/net, the public-IP lookup); nothing is
assumed. "Protected" is only claimed when a VPN connection is verifiably active *and* the public IP differs from the
IP recorded before connecting. Privilege goes through NetworkManager/polkit – JARVIS never sees or stores a sudo or
VPN password. Not implemented (and reported as such, never faked): kill switch, because it needs firewall rules and
JARVIS never changes firewall rules silently.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from pathlib import Path

from backend.services import kv
from core.config import settings
from database.db import db, now

VPN_DIR = settings.data_dir / "vpn"
VPN_TYPES = ("vpn", "wireguard")
# .ovpn directives that make OpenVPN run arbitrary programs – refused on import (inspect before execution).
DANGEROUS_OVPN = re.compile(r"^\s*(up|down|route-up|route-pre-down|ipchange|tls-verify|auth-user-pass-verify|"
                            r"client-connect|client-disconnect|learn-address|plugin|script-security)\b", re.I | re.M)
IP_LOOKUP = "https://api.ipify.org"
GEO_LOOKUP = "https://ipinfo.io/{ip}/json"


class VpnError(RuntimeError):
    pass


def _schema() -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS vpn_history (
        id INTEGER PRIMARY KEY, profile TEXT, action TEXT NOT NULL, ok INTEGER, detail TEXT,
        ip_before TEXT, ip_after TEXT, at REAL NOT NULL)""")


def _run(argv: list[str], timeout: int = 60) -> tuple[int, str]:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return 127, f"{argv[0]}: command not found"
    except subprocess.TimeoutExpired:
        return 124, f"{' '.join(argv[:3])} timed out after {timeout}s"
    return p.returncode, (p.stdout if p.returncode == 0 else (p.stderr or p.stdout)).strip()


def _log(profile: str | None, action: str, ok: bool, detail: str, before: str | None = None, after: str | None = None):
    _schema()
    db.insert("vpn_history", profile=profile, action=action, ok=int(ok), detail=(detail or "")[:1000],
              ip_before=before, ip_after=after, at=now())


# ------------------------------------------------------------------ tools
def tools() -> dict:
    """Which VPN tools exist on this machine, and the apt package that provides each missing one."""
    spec = {"nmcli": "network-manager", "openvpn": "openvpn", "wg": "wireguard-tools", "wg-quick": "wireguard-tools"}
    nm_plugins = {}
    if shutil.which("nmcli"):
        for name, pkg in (("openvpn", "network-manager-openvpn"), ("wireguard", None)):
            nm_plugins[name] = pkg
    out = {t: {"installed": bool(shutil.which(t)), "package": pkg} for t, pkg in spec.items()}
    plug_dir = Path("/usr/lib/NetworkManager")
    out["nm_openvpn_plugin"] = {"installed": any(plug_dir.rglob("libnm-vpn-plugin-openvpn*")) or
                                any(Path("/usr/lib").rglob("libnm-vpn-plugin-openvpn*")),
                                "package": "network-manager-openvpn"}
    out["missing_packages"] = sorted({v["package"] for v in out.values() if isinstance(v, dict) and not v["installed"]
                                      and v.get("package")})
    return out


# ------------------------------------------------------------------ profiles
def profiles() -> list[dict]:
    rc, text = _run(["nmcli", "-t", "-f", "NAME,UUID,TYPE,DEVICE", "connection", "show"])
    if rc:
        raise VpnError(f"Cannot list connections: {text}")
    fav = set(kv.get("vpn_favourites", []))
    out = []
    for line in text.splitlines():
        parts = re.split(r"(?<!\\):", line)
        if len(parts) < 4:
            continue
        name, uuid, typ, dev = (x.replace("\\:", ":") for x in parts[:4])
        if typ in VPN_TYPES:
            out.append({"name": name, "uuid": uuid, "type": typ, "active": bool(dev), "device": dev or None,
                        "favourite": name in fav})
    return out


def _profile(name: str) -> dict:
    for p in profiles():
        if p["name"] == name:
            return p
    raise VpnError(f"No VPN profile named '{name}'. Import one first.")


def toggle_favourite(name: str) -> list[str]:
    _profile(name)
    fav = set(kv.get("vpn_favourites", []))
    fav.symmetric_difference_update({name})
    kv.set("vpn_favourites", sorted(fav))
    return sorted(fav)


def validate_config(text: str, filename: str) -> str:
    """Return 'openvpn' or 'wireguard', or raise if the file is not safe/recognisable."""
    low = filename.lower()
    if low.endswith(".ovpn") or (low.endswith(".conf") and re.search(r"^\s*(remote|client)\b", text, re.M)):
        bad = DANGEROUS_OVPN.search(text)
        if bad:
            raise VpnError(f"Refused: the config uses '{bad.group(1)}', which makes OpenVPN run programs on this "
                           "computer. Remove that line if you trust it, then import again.")
        return "openvpn"
    if "[Interface]" in text and "[Peer]" in text:
        if re.search(r"^\s*(PreUp|PostUp|PreDown|PostDown)\s*=", text, re.M | re.I):
            raise VpnError("Refused: the WireGuard config contains PreUp/PostUp/PreDown/PostDown commands, which run "
                           "programs as root. Remove them (or import manually after reviewing) and try again.")
        return "wireguard"
    raise VpnError("Not a recognised OpenVPN (.ovpn) or WireGuard (.conf) configuration.")


def import_config(filename: str, text: str) -> dict:
    kind = validate_config(text, filename)
    need = "wireguard-tools" if kind == "wireguard" else "network-manager-openvpn"
    VPN_DIR.mkdir(parents=True, exist_ok=True)
    VPN_DIR.chmod(0o700)
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", Path(filename).name)
    path = VPN_DIR / safe
    path.write_text(text)
    path.chmod(0o600)
    rc, out = _run(["nmcli", "connection", "import", "type", kind, "file", str(path)])
    if rc:
        _log(Path(safe).stem, "import", False, out)
        hint = (f" The NetworkManager plug-in is probably missing: install the '{need}' package." if "plugin" in out.lower()
                or "not supported" in out.lower() or "unknown" in out.lower() else "")
        raise VpnError(f"NetworkManager refused the import: {out}.{hint}")
    _log(Path(safe).stem, "import", True, out)
    return {"imported": True, "type": kind, "detail": out}


def remove_profile(name: str) -> dict:
    p = _profile(name)
    rc, out = _run(["nmcli", "connection", "delete", "uuid", p["uuid"]])
    _log(name, "remove", rc == 0, out)
    if rc:
        raise VpnError(out)
    return {"removed": name}


# ------------------------------------------------------------------ status
def public_ip(timeout: int = 8) -> str | None:
    rc, out = _run(["curl", "-s", "--max-time", str(timeout), IP_LOOKUP], timeout + 3)
    return out if rc == 0 and re.fullmatch(r"[0-9a-fA-F:.]{3,45}", out or "") else None


def geo(ip: str | None) -> dict:
    if not ip:
        return {}
    rc, out = _run(["curl", "-s", "--max-time", "8", GEO_LOOKUP.format(ip=ip)], 12)
    try:
        d = json.loads(out) if rc == 0 else {}
    except ValueError:
        d = {}
    return {k: d.get(k) for k in ("country", "region", "city", "org") if d.get(k)}


def _dns_servers(device: str | None) -> list[str]:
    rc, out = _run(["nmcli", "-t", "-f", "IP4.DNS,IP6.DNS", "device", "show", device]) if device else (1, "")
    return [l.split(":", 1)[1] for l in out.splitlines() if ":" in l and l.split(":", 1)[1]] if rc == 0 else []


def status(with_ip: bool = True) -> dict:
    """Live status. ``protected`` is True only when an active VPN device exists AND the public IP changed."""
    t = tools()
    st: dict = {"tools": t, "connected": False, "profile": None, "protected": False, "since": None}
    if not t["nmcli"]["installed"]:
        st["error"] = "NetworkManager (nmcli) is not installed – install the 'network-manager' package."
        return st
    try:
        ps = profiles()
    except VpnError as exc:
        st["error"] = str(exc)
        return st
    active = next((p for p in ps if p["active"]), None)
    st["profiles"] = ps
    last = db.one("SELECT * FROM vpn_history WHERE action='connect' AND ok=1 ORDER BY id DESC LIMIT 1") if _hist() else None
    if active:
        st.update(connected=True, profile=active["name"], type=active["type"], device=active["device"])
        if last and last["profile"] == active["name"]:
            st["since"] = last["at"]
            st["duration_s"] = int(time.time() - last["at"])
        st["dns_servers"] = _dns_servers(active["device"])
    if with_ip:
        ip = public_ip()
        st["public_ip"] = ip
        st["location"] = geo(ip)
        if active and last and last.get("ip_before") and ip:
            st["protected"] = ip != last["ip_before"]
            st["verification"] = ("public IP differs from the pre-connection IP" if st["protected"] else
                                  "VPN device is up but the public IP did not change – traffic may not be tunnelled")
        elif active:
            st["verification"] = "VPN device is up; no pre-connection IP on record, so protection cannot be confirmed"
    st["kill_switch"] = {"supported": False, "detail": "Not implemented: it requires firewall rules, which JARVIS never changes silently."}
    return st


def _hist() -> bool:
    _schema()
    return True


# ------------------------------------------------------------------ control
def connect(name: str, timeout: int = 45) -> dict:
    p = _profile(name)
    for other in (x for x in profiles() if x["active"] and x["name"] != name):
        _run(["nmcli", "connection", "down", "uuid", other["uuid"]])          # one VPN at a time
    before = public_ip()
    rc, out = _run(["nmcli", "--wait", str(timeout), "connection", "up", "uuid", p["uuid"]], timeout + 10)
    if rc:
        _log(name, "connect", False, out, before)
        raise VpnError(f"Could not connect '{name}': {out}")
    after = public_ip()
    _log(name, "connect", True, out, before, after)
    return {"connected": True, "profile": name, "ip_before": before, "ip_after": after,
            "protected": bool(before and after and before != after)}


def disconnect() -> dict:
    act = [p for p in profiles() if p["active"]]
    if not act:
        return {"disconnected": False, "detail": "No VPN is connected."}
    for p in act:
        rc, out = _run(["nmcli", "connection", "down", "uuid", p["uuid"]])
        _log(p["name"], "disconnect", rc == 0, out)
        if rc:
            raise VpnError(f"Could not disconnect '{p['name']}': {out}")
    return {"disconnected": True, "profiles": [p["name"] for p in act]}


def reconnect() -> dict:
    act = next((p for p in profiles() if p["active"]), None)
    if not act:
        last = db.one("SELECT profile FROM vpn_history WHERE action='connect' AND ok=1 ORDER BY id DESC LIMIT 1")
        if not last:
            raise VpnError("No VPN is connected and none was used before.")
        return connect(last["profile"])
    disconnect()
    return connect(act["name"])


def set_autoconnect(name: str, on: bool) -> dict:
    p = _profile(name)
    rc, out = _run(["nmcli", "connection", "modify", "uuid", p["uuid"], "connection.autoconnect", "yes" if on else "no"])
    if rc:
        raise VpnError(out)
    return {"profile": name, "autoconnect": on}


def history(limit: int = 50) -> list[dict]:
    _schema()
    return db.query("SELECT * FROM vpn_history ORDER BY id DESC LIMIT ?", (min(limit, 200),))


def diagnose(name: str | None = None) -> dict:
    """Checks in order, each with real evidence; stops reporting 'ok' for anything it could not verify."""
    checks = []

    def add(label, ok, detail, fix=None):
        checks.append({"check": label, "ok": ok, "detail": detail, **({"fix": fix} if fix and not ok else {})})
    t = tools()
    add("NetworkManager installed", t["nmcli"]["installed"], "nmcli found" if t["nmcli"]["installed"] else "nmcli missing",
        "Install the 'network-manager' package")
    if not t["nmcli"]["installed"]:
        return {"checks": checks, "summary": "NetworkManager is missing."}
    rc, out = _run(["nmcli", "-t", "-f", "RUNNING", "general"])
    add("NetworkManager running", out.strip() == "running", out or "no answer", "systemctl start NetworkManager")
    rc, out = _run(["nmcli", "-t", "-f", "CONNECTIVITY", "general"])
    add("Internet connectivity (before VPN)", out.strip() in ("full", "limited"), f"NetworkManager reports: {out}",
        "Check your normal network connection first")
    ps = profiles()
    add("VPN profiles imported", bool(ps), f"{len(ps)} profile(s)" if ps else "none", "Import a .ovpn or WireGuard .conf")
    ovpn = any(p["type"] == "vpn" for p in ps)
    if ovpn:
        add("OpenVPN plug-in for NetworkManager", t["nm_openvpn_plugin"]["installed"], "found" if t["nm_openvpn_plugin"]["installed"] else "not found",
            "Install the 'network-manager-openvpn' package")
    if any(p["type"] == "wireguard" for p in ps):
        add("WireGuard tools", t["wg"]["installed"], "wg found" if t["wg"]["installed"] else "wg missing",
            "Install the 'wireguard-tools' package")
    if name:
        p = next((x for x in ps if x["name"] == name), None)
        add(f"Profile '{name}' exists", bool(p), "found" if p else "not found")
    # last failure, verbatim
    bad = db.one("SELECT * FROM vpn_history WHERE ok=0 ORDER BY id DESC LIMIT 1") if _hist() else None
    if bad:
        from core.errors import explain_dict
        add("Most recent failure", False, bad["detail"], explain_dict(bad["detail"]).get("suggestion"))
    failed = [c for c in checks if not c["ok"]]
    return {"checks": checks, "summary": "All checks passed." if not failed else f"{len(failed)} problem(s) found."}


def dns_leak_check() -> dict:
    """Honest, limited check: are the DNS servers in use on the VPN device (not the physical link)?"""
    act = next((p for p in profiles() if p["active"]), None)
    if not act:
        return {"verified": False, "detail": "No VPN is connected, so there is nothing to compare against."}
    vpn_dns = _dns_servers(act["device"])
    rc, out = _run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device"])
    phys = [l.split(":")[0] for l in out.splitlines() if l.endswith(":connected") and ":ethernet" in l or ":wifi" in l]
    phys_dns = sorted({d for dev in phys for d in _dns_servers(dev)})
    leaking = sorted(set(phys_dns) - set(vpn_dns)) if vpn_dns else phys_dns
    return {"verified": True, "vpn_dns": vpn_dns, "physical_link_dns": phys_dns, "possible_leak": bool(leaking),
            "detail": (f"Physical-link DNS servers {leaking} are also configured; queries may bypass the VPN."
                       if leaking else "No separate DNS servers configured on the physical link."),
            "limits": "Configuration check only – it does not send test queries to a leak-test service."}
