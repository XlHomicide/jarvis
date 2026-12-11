"""NordVPN through the OFFICIAL Linux client (`nordvpn` CLI + nordvpnd). Every fact comes from CLI output or the OS; nothing
is simulated. JARVIS never handles the NordVPN account password or token: login is completed by you in a terminal."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import time

from core import privacy, vpn

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
INSTALLER_URL = "https://downloads.nordcdn.com/apps/linux/install.sh"
INSTALL_COMMAND = "sh <(curl -sSf https://downloads.nordcdn.com/apps/linux/install.sh)"


class NordError(RuntimeError):
    pass


def _clean(text: str) -> str:
    text = ANSI.sub("", text or "").replace("\r", "\n")
    lines = [l.rstrip() for l in text.split("\n")]
    return "\n".join(l for l in lines if l.strip() and not re.fullmatch(r"[\s\-\\|/]*", l))


def _run(argv: list[str], timeout: int = 60) -> tuple[int, str]:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return 127, f"{argv[0]}: command not found"
    except subprocess.TimeoutExpired:
        return 124, f"{' '.join(argv[:3])} timed out after {timeout}s"
    return p.returncode, _clean((p.stdout or "") + ("\n" + p.stderr if p.stderr else ""))


def installed() -> bool:
    return bool(shutil.which("nordvpn"))


def _kv(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip().lower().replace(" ", "_").replace("-", "_")] = v.strip()
    return out


def _names(text: str) -> list[str]:
    return sorted({t for t in re.split(r"[\s,]+", text) if t and re.fullmatch(r"[A-Za-z0-9_\-.]+", t)})


def daemon() -> dict:
    rc, out = _run(["systemctl", "is-active", "nordvpnd"], 10)
    return {"active": out.strip() == "active", "state": out.strip() or "unknown"}


def in_group() -> bool | None:
    rc, out = _run(["id", "-nG"], 10)
    return ("nordvpn" in out.split()) if rc == 0 else None


def account() -> dict:
    rc, out = _run(["nordvpn", "account"], 20)
    low = out.lower()
    if "not logged in" in low or "log in" in low and "email" not in low:
        return {"logged_in": False, "detail": out}
    d = _kv(out)
    return {"logged_in": rc == 0 and bool(d), "vpn_service": d.get("vpn_service"), "detail": None if rc == 0 else out}


def status() -> dict:
    """Live NordVPN state: installed? daemon? logged in? connected (and to what)? Public IP shown only when asked via verify()."""
    st: dict = {"installed": installed(), "connected": False}
    if not st["installed"]:
        st["error"] = "The official NordVPN Linux app is not installed."
        return st
    st["daemon"] = daemon()
    st["in_nordvpn_group"] = in_group()
    rc, out = _run(["nordvpn", "status"], 20)
    st["raw"] = out
    if rc and not out:
        st["error"] = f"`nordvpn status` failed (exit {rc})"
        return st
    d = _kv(out)
    status_word = d.get("status", "").lower()
    st["connected"] = status_word == "connected"
    if st["connected"]:
        st.update(server=d.get("server") or d.get("hostname"), hostname=d.get("hostname"), ip=d.get("ip"), country=d.get("country"),
                  city=d.get("city"), technology=d.get("current_technology"), protocol=d.get("current_protocol"),
                  transfer=d.get("transfer"), uptime=d.get("uptime"))
    elif "not logged in" in out.lower() or "log in" in out.lower():
        st["needs_login"] = True
    elif status_word and status_word != "disconnected":
        st["error"] = out
    return st


def settings() -> dict:
    rc, out = _run(["nordvpn", "settings"], 20)
    return {"raw": out, **{k: v for k, v in _kv(out).items() if k in ("technology", "protocol", "firewall", "kill_switch", "killswitch", "auto_connect", "autoconnect", "threat_protection_lite", "notify", "dns", "lan_discovery")}} if rc == 0 else {"error": out}


def catalogue() -> dict:
    """Countries and specialty groups straight from the client; cities per country on request."""
    if not installed():
        raise NordError("NordVPN is not installed.")
    rc1, c = _run(["nordvpn", "countries"], 30)
    rc2, g = _run(["nordvpn", "groups"], 30)
    if rc1:
        raise NordError(f"Could not list countries: {c}")
    return {"countries": _names(c), "groups": _names(g) if rc2 == 0 else []}


def cities(country: str) -> list[str]:
    if not re.fullmatch(r"[A-Za-z_ \-]+", country):
        raise NordError("Invalid country name.")
    rc, out = _run(["nordvpn", "cities", country.replace(" ", "_")], 30)
    if rc:
        raise NordError(f"Could not list cities: {out}")
    return _names(out)


ALIASES = {"uk": "United_Kingdom", "gb": "United_Kingdom", "britain": "United_Kingdom", "england": "United_Kingdom",
           "great_britain": "United_Kingdom", "us": "United_States", "usa": "United_States", "america": "United_States",
           "uae": "United_Arab_Emirates", "holland": "Netherlands"}


def resolve(target: str | None) -> str | None:
    """Map what a person says ("UK", "germany", "new york") to a name the client lists (countries, then cities)."""
    if not target:
        return None
    key = re.sub(r"[ \-]+", "_", target.strip()).lower()
    names = None
    try:
        names = catalogue()["countries"] if installed() else None
    except NordError:
        names = None
    if names:
        by = {n.lower(): n for n in names}
        if key in by:
            return by[key]
        if ALIASES.get(key) in names:
            return ALIASES[key]
        close = [n for n in names if n.lower().startswith(key)]
        if len(close) == 1:
            return close[0]
    elif key in ALIASES:
        return ALIASES[key]
    return target.replace(" ", "_")


def _guard() -> None:
    if not installed():
        raise NordError("NordVPN is not installed. Use the install assistant on this page.")


def connect(target: str | None = None, group: str | None = None, force: bool = False) -> dict:
    """Connect via the official client. ``target`` is a country, city or server name from the client's own lists."""
    _guard()
    privacy.refuse_if_conflict("nordvpn", force)
    target = resolve(target)
    for part in (target, group):
        if part and not re.fullmatch(r"[A-Za-z0-9_\- .]+", part):
            raise NordError("Invalid server, country or group name.")
    before = vpn.public_ip()
    argv = ["nordvpn", "connect"]
    if group:
        argv += ["--group", group]
    if target:
        argv += [target.replace(" ", "_")]
    rc, out = _run(argv, 90)
    if rc and group and "flag" in out.lower():               # older clients take the group as a plain argument
        rc, out = _run(["nordvpn", "connect", group] + ([target.replace(" ", "_")] if target else []), 90)
    if rc:
        privacy.log("nordvpn", "connect", False, out, before)
        raise NordError(f"NordVPN could not connect: {out}")
    st = status()
    if not st.get("connected"):
        privacy.log("nordvpn", "connect", False, f"client said ok but status is: {st.get('raw')}", before)
        raise NordError(f"The client returned success but the status is not 'Connected': {st.get('raw')}")
    after = vpn.public_ip()
    privacy.log("nordvpn", "connect", True, f"{st.get('server')} {st.get('country') or ''}", before, after)
    return {"connected": True, "server": st.get("server"), "country": st.get("country"), "city": st.get("city"),
            "ip_before": before, "ip_after": after, "protected": bool(before and after and before != after), "client_output": out}


def disconnect() -> dict:
    _guard()
    rc, out = _run(["nordvpn", "disconnect"], 45)
    st = status()
    ok = rc == 0 and not st.get("connected")
    privacy.log("nordvpn", "disconnect", ok, out)
    if not ok:
        raise NordError(f"Disconnect did not complete: {out}")
    return {"disconnected": True, "client_output": out}


def reconnect() -> dict:
    st = status()
    if not st.get("connected"):
        last = next((h for h in privacy.history("nordvpn", 20) if h["action"] == "connect" and h["ok"]), None)
        if not last:
            raise NordError("NordVPN is not connected and there is no previous connection to repeat.")
        return connect(None)
    target = st.get("country")
    disconnect()
    return connect(target)


def set_option(name: str, value: str) -> dict:
    """Official-client settings: killswitch, autoconnect, technology, protocol. The kill switch and auto-connect are applied by
    NordVPN's own client (which manages its own firewall rules) – JARVIS changes nothing itself."""
    _guard()
    allowed = {"killswitch": {"on", "off"}, "autoconnect": {"on", "off"}, "technology": {"nordlynx", "openvpn"}, "protocol": {"udp", "tcp"}}
    if name not in allowed or value.lower() not in allowed[name]:
        raise NordError(f"Unsupported setting {name}={value}.")
    rc, out = _run(["nordvpn", "set", name, value.lower()], 30)
    privacy.log("nordvpn", f"set {name}", rc == 0, out)
    if rc:
        raise NordError(f"NordVPN refused the change: {out}")
    return {"set": name, "value": value.lower(), "client_output": out, "settings": settings()}


def diagnose() -> dict:
    checks = []

    def add(label, ok, detail, fix=None):
        checks.append({"check": label, "ok": ok, "detail": detail, **({"fix": fix} if fix and not ok else {})})
    inst = installed()
    add("NordVPN app installed", inst, shutil.which("nordvpn") or "`nordvpn` not found on PATH", "Use the install assistant (it shows the official installer for you to read first)")
    if not inst:
        return {"checks": checks, "summary": "NordVPN is not installed."}
    d = daemon()
    add("nordvpnd service running", d["active"], f"state: {d['state']}", "sudo systemctl enable --now nordvpnd")
    g = in_group()
    add("your user is in the 'nordvpn' group", bool(g), "yes" if g else "no (or unknown)", "sudo usermod -aG nordvpn $USER, then log out and back in")
    acct = account()
    add("logged in to a NordVPN account", acct["logged_in"], "logged in" if acct["logged_in"] else "not logged in", "Run `nordvpn login` in the Kali Terminal and finish in your browser")
    rc, out = _run(["nordvpn", "status"], 20)
    add("client answers `nordvpn status`", rc == 0 or bool(out), out.splitlines()[0] if out else "no output")
    last = next((h for h in privacy.history("nordvpn", 20) if not h["ok"]), None)
    if last:
        from core.errors import explain_dict
        add("most recent failure", False, last["detail"], explain_dict(last["detail"]).get("suggestion"))
    bad = [c for c in checks if not c["ok"]]
    return {"checks": checks, "summary": "All checks passed." if not bad else f"{len(bad)} problem(s) found."}


def installer_script() -> dict:
    """The official installer text, fetched for you to READ. JARVIS never runs it automatically."""
    import httpx
    r = httpx.get(INSTALLER_URL, timeout=20, follow_redirects=True)
    r.raise_for_status()
    text = r.text[:60000]
    return {"url": INSTALLER_URL, "sha256": hashlib.sha256(r.content).hexdigest(), "bytes": len(r.content), "script": text,
            "command": INSTALL_COMMAND}
