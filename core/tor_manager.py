"""Tor, run by JARVIS in USER MODE: its own tor process, data directory, torrc and ports (SOCKS 9150, control 9151).
No root, and no firewall / DNS / routing change – programs use Tor only when pointed at the SOCKS port (curl --socks5-hostname,
torsocks, a browser proxy setting). The system `tor` service, if any, is detected and reported but never touched.

"Connected" means: the process is alive AND Tor reports bootstrap 100% AND (when verified) the Tor Project's check service
confirms traffic through the SOCKS port exits via Tor. A started process alone is never reported as connected."""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import time
from pathlib import Path

from backend.services import kv
from core import privacy
from core.config import settings

TOR_DIR = settings.data_dir / "tor"
TORRC, LOG, PIDFILE = TOR_DIR / "torrc", TOR_DIR / "tor.log", TOR_DIR / "tor.pid"
DATA = TOR_DIR / "data"
DEFAULTS = {"socks_port": 9150, "control_port": 9151, "exit_countries": [], "strict_exit": False, "bridges": []}
CHECK_URL = "https://check.torproject.org/api/ip"


class TorError(RuntimeError):
    pass


def installed() -> str | None:
    return shutil.which("tor")


def config() -> dict:
    return {**DEFAULTS, **(kv.get("tor_config", {}) or {})}


def set_config(new: dict) -> dict:
    cfg = config()
    for k in ("socks_port", "control_port"):
        if k in new:
            v = int(new[k])
            if not 1024 <= v <= 65535:
                raise TorError(f"{k} must be between 1024 and 65535.")
            cfg[k] = v
    if cfg["socks_port"] == cfg["control_port"]:
        raise TorError("The SOCKS and control ports must differ.")
    if "exit_countries" in new:
        codes = [c.strip().lower() for c in new["exit_countries"] if c.strip()]
        if any(not re.fullmatch(r"[a-z]{2}", c) for c in codes):
            raise TorError("Exit countries are two-letter codes such as gb, de, nl.")
        cfg["exit_countries"] = codes
    if "strict_exit" in new:
        cfg["strict_exit"] = bool(new["strict_exit"])
    if "bridges" in new:
        br = [b.strip() for b in new["bridges"] if b.strip()]
        if any(not re.fullmatch(r"[A-Za-z0-9_]+ [0-9A-Fa-f:.\[\]]+:\d+( [0-9A-Fa-f]{40})?( .*)?", b) or "\n" in b for b in br):
            raise TorError("Bridge lines look like: obfs4 1.2.3.4:443 FINGERPRINT cert=… iat-mode=0")
        cfg["bridges"] = br
    kv.set("tor_config", cfg)
    privacy.log("tor", "config", True, json.dumps({k: cfg[k] for k in ("socks_port", "exit_countries", "strict_exit")}))
    return cfg


def write_torrc() -> Path:
    cfg = config()
    TOR_DIR.mkdir(parents=True, exist_ok=True)
    TOR_DIR.chmod(0o700)
    DATA.mkdir(exist_ok=True)
    DATA.chmod(0o700)
    lines = [f"DataDirectory {DATA}", f"SocksPort 127.0.0.1:{cfg['socks_port']}", f"ControlPort 127.0.0.1:{cfg['control_port']}",
             "CookieAuthentication 1", "ClientOnly 1", f"Log notice file {LOG}", "AvoidDiskWrites 1"]
    if cfg["exit_countries"]:
        lines.append("ExitNodes " + ",".join(f"{{{c}}}" for c in cfg["exit_countries"]))
        lines.append(f"StrictNodes {1 if cfg['strict_exit'] else 0}")
    if cfg["bridges"]:
        lines.append("UseBridges 1")
        lines += [f"Bridge {b}" for b in cfg["bridges"]]
        for pt in ("obfs4proxy", "snowflake-client"):
            if shutil.which(pt):
                lines.append(f"ClientTransportPlugin {'obfs4' if 'obfs4' in pt else 'snowflake'} exec {shutil.which(pt)}")
    TORRC.write_text("\n".join(lines) + "\n")
    TORRC.chmod(0o600)
    return TORRC


def verify_config() -> tuple[bool, str]:
    exe = installed()
    if not exe:
        return False, "tor is not installed"
    write_torrc()
    p = subprocess.run([exe, "--verify-config", "-f", str(TORRC)], capture_output=True, text=True, timeout=30)
    return p.returncode == 0, (p.stdout + p.stderr).strip()[-600:]


# ------------------------------------------------------------------ process
def _pid() -> int | None:
    try:
        pid = int(PIDFILE.read_text())
        comm = Path(f"/proc/{pid}/comm").read_text().strip()
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except (OSError, ValueError):
        return None
    return pid if comm == "tor" and str(TORRC).encode() in cmd else None     # our tor, verified – not just any pid


def _port_open(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        return True
    except OSError:
        return False


def start(force: bool = False) -> dict:
    exe = installed()
    if not exe:
        raise TorError("Tor is not installed. Install the 'tor' package (the page can request it for you).")
    privacy.refuse_if_conflict("tor", force)
    if _pid():
        return {"started": False, "detail": "Tor is already running", "pid": _pid()}
    ok, why = verify_config()
    if not ok:
        privacy.log("tor", "start", False, why)
        raise TorError(f"Tor rejected its configuration: {why}")
    cfg = config()
    for name, port in (("SOCKS", cfg["socks_port"]), ("control", cfg["control_port"])):
        if _port_open(port):
            raise TorError(f"The {name} port {port} is already in use by another program. Change it in the Tor settings.")
    LOG.write_text("") if LOG.exists() else None
    p = subprocess.Popen([exe, "-f", str(TORRC)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                         start_new_session=True)
    PIDFILE.write_text(str(p.pid))
    time.sleep(1.2)
    if p.poll() is not None:
        tail = log_tail(8)
        privacy.log("tor", "start", False, tail)
        raise TorError(f"Tor exited immediately (code {p.returncode}). Log: {tail}")
    privacy.log("tor", "start", True, f"pid {p.pid}")
    return {"started": True, "pid": p.pid, "note": "Started. It is NOT a working Tor connection until bootstrap reaches 100%."}


def stop() -> dict:
    pid = _pid()
    if not pid:
        PIDFILE.unlink(missing_ok=True)
        return {"stopped": False, "detail": "Tor was not running"}
    os.kill(pid, signal.SIGTERM)
    end = time.time() + 15
    while time.time() < end and _pid():
        time.sleep(0.3)
    if _pid():
        os.kill(pid, signal.SIGKILL)
    PIDFILE.unlink(missing_ok=True)
    privacy.log("tor", "stop", True, f"pid {pid}")
    return {"stopped": True}


def restart(force: bool = False) -> dict:
    stop()
    return start(force)


# ------------------------------------------------------------------ control port + log
def log_tail(n: int = 30) -> str:
    try:
        return "\n".join(LOG.read_text(errors="replace").splitlines()[-n:])
    except OSError:
        return ""


def _control(commands: list[str], timeout: float = 4.0) -> list[str]:
    """Minimal Tor control-protocol client using cookie authentication (the cookie file is readable only by this user)."""
    cookie = (DATA / "control_auth_cookie")
    if not cookie.exists():
        raise TorError("control cookie not created yet")
    s = socket.create_connection(("127.0.0.1", config()["control_port"]), timeout=timeout)
    s.settimeout(timeout)
    f = s.makefile("rw", newline="\r\n")
    out: list[str] = []
    try:
        f.write(f"AUTHENTICATE {cookie.read_bytes().hex()}\r\n"); f.flush()
        if not f.readline().startswith("250"):
            raise TorError("control authentication failed")
        for c in commands:
            f.write(c + "\r\n"); f.flush()
            while True:
                line = f.readline().rstrip("\r\n")
                out.append(line)
                if not line or re.match(r"^\d{3} ", line):
                    break
    finally:
        s.close()
    return out


def bootstrap() -> dict:
    """Bootstrap progress from Tor itself (control port), falling back to the log."""
    try:
        out = _control(["GETINFO status/bootstrap-phase"])
        text = " ".join(out)
        m = re.search(r"PROGRESS=(\d+)", text)
        tag = re.search(r"TAG=(\w+)", text)
        summ = re.search(r'SUMMARY="([^"]*)"', text)
        if m:
            return {"progress": int(m.group(1)), "tag": tag.group(1) if tag else None, "summary": summ.group(1) if summ else None, "source": "control port"}
    except (OSError, TorError):
        pass
    prog = [int(x) for x in re.findall(r"Bootstrapped (\d+)%", log_tail(200))]
    return {"progress": max(prog) if prog else 0, "summary": None, "source": "log"}


def circuits() -> list[dict]:
    try:
        out = _control(["GETINFO circuit-status"])
    except (OSError, TorError) as exc:
        return []
    res = []
    for line in out:
        m = re.match(r"^(\d+) (BUILT|EXTENDED|LAUNCHED) ([^ ]*)", line.replace("250+circuit-status=", "").strip())
        if m and m.group(2) == "BUILT":
            hops = [h.split("~")[-1] if "~" in h else h[:8] for h in m.group(3).split(",") if h]
            if len(hops) >= 2:                      # skip 1-hop directory-fetch circuits used during bootstrap
                res.append({"id": m.group(1), "hops": hops, "purpose": (re.search(r"PURPOSE=(\w+)", line) or [None, ""])[1]})
    return res


def system_service() -> dict:
    out = {}
    for unit in ("tor@default", "tor"):
        p = subprocess.run(["systemctl", "is-active", unit], capture_output=True, text=True, timeout=10)
        out[unit] = p.stdout.strip() or "unknown"
    return {"states": out, "any_active": "active" in out.values(),
            "note": "The system Tor service (if any) is separate and is not touched by JARVIS; it typically uses port 9050."}


_VERIFIED: tuple[float, dict] | None = None
VERIFY_CACHE_S = 60


def check_exit_cached(force: bool = False) -> dict:
    global _VERIFIED
    if not force and _VERIFIED and time.time() - _VERIFIED[0] < VERIFY_CACHE_S and _pid():
        return {**_VERIFIED[1], "cached_s": int(time.time() - _VERIFIED[0])}
    res = check_exit()
    _VERIFIED = (time.time(), res)
    return res


def check_exit() -> dict:
    """Ask the Tor Project's check service through our SOCKS port – the only proof that traffic really exits via Tor."""
    if not _pid():
        return {"verified": False, "detail": "Tor is not running."}
    p = subprocess.run(["curl", "-s", "--max-time", "25", "--socks5-hostname", f"127.0.0.1:{config()['socks_port']}", CHECK_URL],
                       capture_output=True, text=True, timeout=35)
    if p.returncode:
        return {"verified": False, "detail": f"Request through Tor failed (curl exit {p.returncode}): {p.stderr.strip() or 'no response'}"}
    try:
        d = json.loads(p.stdout)
    except ValueError:
        return {"verified": False, "detail": f"Unexpected answer from the check service: {p.stdout[:120]}"}
    ok = bool(d.get("IsTor"))
    privacy.log("tor", "verify", ok, f"exit IP {d.get('IP')}")
    return {"verified": ok, "exit_ip": d.get("IP"), "detail": "Traffic through the SOCKS port exits via the Tor network." if ok else
            "The check service says this traffic is NOT coming from Tor."}


def status(verify: bool = False) -> dict:
    do_verify = verify
    cfg = config()
    st: dict = {"installed": installed(), "running": False, "connected": False, "socks": f"127.0.0.1:{cfg['socks_port']}", "config": cfg,
                "system_service": system_service() if installed() else None}
    if not st["installed"]:
        st["error"] = "Tor is not installed."
        return st
    pid = _pid()
    st["running"] = bool(pid)
    st["pid"] = pid
    if not pid:
        return st
    b = bootstrap()
    st["bootstrap"] = b
    if b["progress"] >= 100:
        st["bootstrapped"] = True
        st["circuits"] = circuits()[:5]
        if do_verify:
            v = check_exit_cached()
            st["verification"] = v
            st["connected"] = bool(v["verified"])
            st["exit_ip"] = v.get("exit_ip")
        else:
            st["connected"] = False
            st["verification_pending"] = True      # bootstrapped, but not yet proven through the check service
    return st


def diagnose() -> dict:
    checks = []

    def add(label, ok, detail, fix=None):
        checks.append({"check": label, "ok": ok, "detail": detail, **({"fix": fix} if fix and not ok else {})})
    exe = installed()
    add("tor installed", bool(exe), exe or "not found", "Install the 'tor' package")
    if not exe:
        return {"checks": checks, "summary": "Tor is not installed."}
    ok, why = verify_config()
    add("configuration valid", ok, why or "tor --verify-config passed", "Fix the exit countries / bridge lines in Tor settings")
    pid = _pid()
    add("process running", bool(pid), f"pid {pid}" if pid else "not running", "Press Start")
    if pid:
        b = bootstrap()
        add("bootstrapped to 100%", b["progress"] >= 100, f"{b['progress']}% {b.get('summary') or ''}".strip(), "Wait, or check your network / clock; bridges may be needed on censored networks")
        tail = log_tail(60)
        warns = [l for l in tail.splitlines() if re.search(r"\[(warn|err)\]", l)][-3:]
        add("no recent warnings in the Tor log", not warns, " | ".join(warns) or "clean", "Read the log lines shown")
        if b["progress"] >= 100:
            v = check_exit()
            add("traffic verified as exiting via Tor", v["verified"], v["detail"])
    return {"checks": checks, "summary": "All checks passed." if all(c["ok"] for c in checks) else f"{sum(1 for c in checks if not c['ok'])} problem(s) found."}


def usage() -> dict:
    p = config()["socks_port"]
    return {"socks": f"socks5h://127.0.0.1:{p}",
            "curl": f"curl --socks5-hostname 127.0.0.1:{p} https://check.torproject.org/api/ip",
            "torsocks": f"torsocks -a 127.0.0.1 -P {p} curl https://check.torproject.org/api/ip",
            "firefox": f"Settings → Network Settings → Manual proxy → SOCKS Host 127.0.0.1, Port {p}, SOCKS v5, tick 'Proxy DNS when using SOCKS v5'",
            "note": "Only programs you point at this proxy use Tor. For anonymity-grade browsing use the Tor Browser; this proxy is for command-line tools and per-app proxy settings."}
