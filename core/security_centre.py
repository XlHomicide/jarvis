"""SECURITY CENTRE – how exposed this computer and JARVIS are, measured; what happened (logins, sudo, approvals).

Everything here reads state without root (the owner's account is in the adm group, so the system journal is readable)
and reports what it could not check instead of guessing (e.g. firewall rules need root to read). Fixes are never
applied automatically: each one is a normal tool call that needs the owner's privileged approval.
"""
from __future__ import annotations

import glob
import os
import re
import stat
import subprocess
import time
from pathlib import Path

from backend.services import kv
from core.config import settings
from database.db import db

_cache: dict[str, tuple[float, object]] = {}


def _cached(key: str, ttl: float, fn):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    v = fn()
    _cache[key] = (time.time(), v)
    return v


def _run(argv: list[str], timeout: float = 20) -> tuple[int, str]:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout + p.stderr
    except FileNotFoundError:
        return 127, ""
    except subprocess.TimeoutExpired:
        return 124, ""


def _journal(args: list[str], since: str = "-7d") -> list[str]:
    rc, out = _run(["journalctl", "--no-pager", "-o", "short-unix", "--since", since, *args], 30)
    return out.splitlines() if rc == 0 else []


# ------------------------------------------------------------------ individual checks
def ssh_config() -> dict:
    cfg = {"permitrootlogin": "prohibit-password", "passwordauthentication": "yes", "port": "22"}   # OpenSSH defaults
    readable = True
    for f in ["/etc/ssh/sshd_config", *sorted(glob.glob("/etc/ssh/sshd_config.d/*.conf"))]:
        try:
            seen = set()
            for line in open(f, encoding="utf-8", errors="replace"):
                m = re.match(r"\s*(PermitRootLogin|PasswordAuthentication|Port)\s+(\S+)", line, re.I)
                if m and m.group(1).lower() not in seen:          # first value wins in sshd_config
                    seen.add(m.group(1).lower())
                    if f == "/etc/ssh/sshd_config" or m.group(1).lower() not in cfg.get("_set", ()):
                        cfg[m.group(1).lower()] = m.group(2)
        except OSError:
            readable = False
    rc, out = _run(["systemctl", "is-active", "ssh"], 5)
    return {"running": out.strip() == "active", "root_login": cfg["permitrootlogin"], "password_login": cfg["passwordauthentication"],
            "port": cfg["port"], "config_readable": readable}


def ssh_failures(days: int = 7) -> dict:
    lines = _journal(["-t", "sshd", "-t", "sshd-session"], f"-{days}d")
    fails = [l for l in lines if re.search(r"Failed password|Invalid user|authentication failure|Connection closed by authenticating", l)]
    ips: dict[str, int] = {}
    for l in fails:
        m = re.search(r"from (\S+)", l)
        if m:
            ips[m.group(1)] = ips.get(m.group(1), 0) + 1
    ok = [l for l in lines if "Accepted " in l]
    return {"failed": len(fails), "accepted": len(ok), "top_sources": sorted(ips.items(), key=lambda x: -x[1])[:10],
            "recent_accepted": [l.split(" ", 1)[1][:200] for l in ok[-5:]]}


def sudo_events(days: int = 7) -> list[dict]:
    out = []
    for l in _journal(["_COMM=sudo"], f"-{days}d"):
        m = re.match(r"(\d+)\.\d+ \S+ sudo\[\d+\]:\s+(\S+) : (.*COMMAND=(.*))", l)
        if m and m.group(4).strip() != "/usr/bin/true":          # JARVIS's own "sudo -n true" capability probes
            out.append({"ts": int(m.group(1)), "user": m.group(2), "command": m.group(4)[:200],
                        "failed": "incorrect password" in m.group(3) or "NOT in sudoers" in m.group(3)})
    return out


def firewall() -> dict:
    services = {}
    for s in ("ufw", "nftables", "firewalld"):
        rc, out = _run(["systemctl", "is-active", s], 5)
        services[s] = out.strip()
    active = [s for s, v in services.items() if v == "active"]
    return {"services": services, "active": active,
            "note": "A firewall service is active." if active else
            "No firewall service (ufw, nftables, firewalld) is active. Rules loaded some other way can't be read without root, "
            "so this is reported as unknown-to-off rather than guessed."}


def updates() -> dict:
    def get():
        rc, out = _run(["apt", "list", "--upgradable"], 60)
        if rc != 0:
            return {"available": None, "note": "apt could not be queried."}
        pk = [l for l in out.splitlines() if "/" in l and "[upgradable" in l]
        sec = [l for l in pk if "-security" in l.split()[0]]
        try:
            age = time.time() - max(os.path.getmtime(f) for f in glob.glob("/var/lib/apt/lists/*_Packages") or ["/var/lib/apt/lists"])
        except (OSError, ValueError):
            age = None
        return {"available": len(pk), "security": len(sec), "sample": [l.split("/")[0] for l in pk[:15]],
                "lists_age_days": round(age / 86400, 1) if age else None}
    return _cached("updates", 900, get)


def accounts() -> dict:
    users = []
    try:
        for line in open("/etc/passwd"):
            f = line.strip().split(":")
            if len(f) >= 7 and not f[6].endswith(("nologin", "false", "sync")) and (int(f[2]) >= 1000 or f[2] == "0"):
                users.append({"user": f[0], "uid": int(f[2]), "shell": f[6]})
    except OSError:
        pass
    admins = []
    try:
        for line in open("/etc/group"):
            f = line.strip().split(":")
            if f[0] in ("sudo", "wheel", "admin") and len(f) > 3:
                admins += [u for u in f[3].split(",") if u]
    except OSError:
        pass
    nopw = _cached("nopw_sudo", 3600, lambda: _run(["sudo", "-n", "true"], 5)[0] == 0)
    return {"login_users": users, "admins": sorted(set(admins)), "passwordless_sudo": nopw}


def file_permissions() -> list[dict]:
    """JARVIS's secrets and config must be readable only by the owner."""
    out = []
    cands = [settings.config_dir, *settings.config_dir.glob("*")]
    root = Path(__file__).resolve().parents[1]
    cands += list((root / "secrets").glob("*")) if (root / "secrets").is_dir() else []
    cands += [settings.data_dir, settings.data_dir / "jarvis.db"]
    for p in cands:
        try:
            m = p.stat().st_mode
        except OSError:
            continue
        loose = bool(m & (stat.S_IRWXG | stat.S_IRWXO))
        out.append({"path": str(p), "mode": oct(m & 0o777), "ok": not loose})
    return out


# ------------------------------------------------------------------ overview
def overview(fresh: bool = False) -> dict:
    if not fresh:
        return _cached("overview", 60, lambda: overview(True))
    from core.computer_control import network as net
    findings: list[dict] = []

    accepted = kv.get("security_accepted", {}) or {}

    def add(area, title, status, detail, fix=None, key=None):
        key = key or re.sub(r"\W+", "-", title.lower())[:60]
        f = {"area": area, "title": title, "status": status, "detail": detail, "fix": fix, "key": key}
        if status in ("risk", "warn") and key in accepted:
            f.update(status="accepted", accepted_reason=accepted[key].get("reason"), was=status, fix=None)
        findings.append(f)

    conns = net.connections()
    jarvis = [x for x in conns["listening"] if x["port"] == settings.port]
    if jarvis and all(x["reachable_from"] == "this computer only" for x in jarvis):
        add("JARVIS", "JARVIS only listens on this computer", "ok", f"Port {settings.port} is bound to localhost; remote access goes through Tailscale only.")
    elif jarvis:
        add("JARVIS", "JARVIS is reachable from the network", "risk", f"Port {settings.port} is reachable from: {', '.join(sorted({x['reachable_from'] for x in jarvis}))}.")
    ts = net.tailscale(max_age=60)
    if ts.get("installed"):
        add("JARVIS", "Tailscale Funnel " + ("ON" if ts.get("funnel") else "off"), "risk" if ts.get("funnel") else "ok",
            ts.get("note") or "", None)
    exposed = [x for x in conns["exposed"] if x["port"] != settings.port]
    ssh = ssh_config()
    for x in exposed:
        name = {22: "SSH", 80: "web server (HTTP)", 443: "web server (HTTPS)", 1716: "KDE Connect", 3306: "MySQL", 5432: "PostgreSQL",
                5900: "VNC", 3389: "RDP", 445: "SMB file sharing", 139: "SMB file sharing"}.get(x["port"], x["program"])
        fix = None
        if x["port"] == 22:
            fix = {"label": "Stop SSH and disable it at boot", "tool": "security_disable_service", "args": {"name": "ssh"}}
        elif x["port"] in (80, 443) and _run(["systemctl", "is-active", "nginx"], 5)[1].strip() == "active":
            fix = {"label": "Stop nginx and disable it at boot", "tool": "security_disable_service", "args": {"name": "nginx"}}
        elif x["port"] in (80, 443) and _run(["systemctl", "is-active", "apache2"], 5)[1].strip() == "active":
            fix = {"label": "Stop Apache and disable it at boot", "tool": "security_disable_service", "args": {"name": "apache2"}}
        risky = x["port"] == 22 and ssh["password_login"].lower() != "no"
        add("Network", f"{name} is reachable from {x['reachable_from']} (port {x['port']})", "risk" if risky else "warn",
            ("Password logins are allowed, so anyone on your network can try to guess the password." if risky else
             f"Program: {x['program']}. Fine if you use it from other devices; otherwise turn it off."), fix, key=f"port-{x['port']}")
    if ssh["running"]:
        if ssh["root_login"].lower() == "yes":
            add("SSH", "SSH allows root to log in with a password", "risk", "PermitRootLogin yes in sshd_config.")
    fw = firewall()
    add("Network", "Firewall " + ("active" if fw["active"] else "not active"), "ok" if fw["active"] else "warn", fw["note"])
    sf = ssh_failures()
    if sf["failed"]:
        add("Logins", f"{sf['failed']} failed SSH login attempts in 7 days", "risk" if sf["failed"] > 20 else "warn",
            "Top sources: " + ", ".join(f"{ip} ({n})" for ip, n in sf["top_sources"][:5]))
    else:
        add("Logins", "No failed SSH logins in 7 days", "ok", f"{sf['accepted']} successful SSH logins.")
    week = time.time() - 7 * 86400
    jf = db.one("SELECT COUNT(*) AS n FROM login_attempts WHERE ok=0 AND ts>?", (week,))["n"]
    add("JARVIS", f"{jf} failed JARVIS sign-ins in 7 days", "ok" if jf == 0 else "warn" if jf < 10 else "risk",
        "Sign-ins are rate-limited." if jf else "No failed sign-ins.")
    acc = accounts()
    if acc["passwordless_sudo"]:
        add("System", "JARVIS's account has passwordless sudo", "info",
            "You chose this; every root action JARVIS takes still needs your approval (desktop or Face ID).")
    up = updates()
    if up.get("available"):
        add("System", f"{up['available']} package updates available", "warn" if up.get("security") else "info",
            (f"{up['security']} are security updates. " if up.get("security") else "") +
            (f"Package lists are {up['lists_age_days']} days old – check again after 'apt update'." if (up.get("lists_age_days") or 0) > 3 else ""))
    elif up.get("available") == 0:
        add("System", "System packages are up to date", "ok", "")
    loose = [f for f in file_permissions() if not f["ok"]]
    add("JARVIS", "Secrets and configuration are private" if not loose else f"{len(loose)} JARVIS files are readable by other users",
        "ok" if not loose else "risk", ", ".join(f"{f['path']} ({f['mode']})" for f in loose) or "Config, keys and the database are owner-only.",
        {"label": "Make them owner-only", "tool": "security_fix_permissions", "args": {}} if loose else None)
    try:
        ns = db.one("SELECT COUNT(*) AS n FROM webauthn_credentials")["n"]
    except Exception:
        ns = 0
    add("JARVIS", f"Face ID devices enrolled: {ns}", "ok" if ns else "info", "Privileged approvals from the iPhone need Face ID." if ns else "Enrol your iPhone to approve privileged actions remotely.")
    pend = db.one("SELECT COUNT(*) AS n FROM approvals WHERE status='pending'")["n"]
    if pend:
        add("JARVIS", f"{pend} approval request(s) waiting", "info", "Review them in Approvals.")
    weights = {"risk": 15, "warn": 5}
    score = max(0, 100 - sum(weights.get(f["status"], 0) for f in findings))
    order = {"risk": 0, "warn": 1, "accepted": 2, "info": 3, "ok": 4}
    findings.sort(key=lambda f: order[f["status"]])
    return {"score": score, "grade": "good" if score >= 85 else "fair" if score >= 65 else "needs attention", "findings": findings,
            "counts": {k: sum(f["status"] == k for f in findings) for k in order}, "ssh": ssh, "firewall": fw,
            "accounts": acc, "updates": up, "checked_at": time.time()}


def events(days: int = 7, limit: int = 200) -> list[dict]:
    """One timeline: sudo use, SSH logins/failures, JARVIS sign-ins and approval decisions."""
    out = []
    for s in sudo_events(days):
        out.append({"ts": s["ts"], "kind": "sudo", "level": "warn" if s["failed"] else "info", "text": f"{s['user']} ran as root: {s['command']}"})
    for l in _journal(["-t", "sshd", "-t", "sshd-session"], f"-{days}d"):
        if re.search(r"Failed password|Invalid user|Accepted ", l):
            ts = int(l.split(".", 1)[0]) if l[:1].isdigit() else 0
            out.append({"ts": ts, "kind": "ssh", "level": "info" if "Accepted" in l else "warn", "text": l.split(": ", 1)[-1][:200]})
    since = time.time() - days * 86400
    for r in db.query("SELECT username, ip, ok, ts FROM login_attempts WHERE ts>? ORDER BY ts DESC LIMIT 200", (since,)):
        out.append({"ts": r["ts"], "kind": "jarvis-login", "level": "info" if r["ok"] else "warn",
                    "text": f"JARVIS sign-in {'succeeded' if r['ok'] else 'FAILED'} for {r['username']} from {r['ip']}"})
    for r in db.query("SELECT id, action, risk, status, decided_via, decided_at, created_at FROM approvals WHERE created_at>? ORDER BY id DESC LIMIT 200", (since,)):
        out.append({"ts": r["decided_at"] or r["created_at"], "kind": "approval", "level": "warn" if r["status"] in ("rejected", "denied") else "info",
                    "text": f"#{r['id']} {r['action']} ({r['risk']}) – {r['status']}" + (f" via {r['decided_via']}" if r["decided_via"] else "")})
    return sorted(out, key=lambda e: -(e["ts"] or 0))[:limit]


def audit(limit: int = 200, risk: str | None = None, source: str | None = None, q: str | None = None) -> list[dict]:
    sql, args = "SELECT id, actor, source, agent, action, status, risk, created_at, substr(params,1,300) AS params FROM operations WHERE 1=1", []
    if risk:
        sql += " AND risk=?"; args.append(risk)
    if source:
        sql += " AND source=?"; args.append(source)
    if q:
        sql += " AND (action LIKE ? OR params LIKE ?)"; args += [f"%{q}%", f"%{q}%"]
    sql += " ORDER BY id DESC LIMIT ?"; args.append(min(int(limit), 1000))
    return db.query(sql, tuple(args))


# ------------------------------------------------------------------ fixes (each called through an approved tool)
SERVICE_RE = re.compile(r"^[A-Za-z0-9@._-]{1,80}$")
PROTECTED_SERVICES = {"systemd-journald", "dbus", "NetworkManager", "tailscaled", "systemd-logind", "lightdm", "gdm", "sddm", "polkit"}


def disable_service(name: str) -> dict:
    n = name.removesuffix(".service")
    if not SERVICE_RE.match(n) or n.startswith("-"):
        raise ValueError("Invalid service name")
    if n in PROTECTED_SERVICES:
        raise PermissionError(f"{n} is essential to the desktop or remote access and won't be disabled from here.")
    rc, out = _run(["sudo", "-n", "systemctl", "disable", "--now", n], 60)
    if rc != 0:
        raise RuntimeError(out.strip()[:500] or f"systemctl disable --now {n} failed")
    _, state = _run(["systemctl", "is-active", n], 5)
    _, enabled = _run(["systemctl", "is-enabled", n], 5)
    return {"service": n, "active": state.strip(), "enabled": enabled.strip()}


def fix_permissions() -> dict:
    changed = []
    for f in file_permissions():
        if not f["ok"]:
            p = Path(f["path"])
            os.chmod(p, 0o700 if p.is_dir() else 0o600)
            changed.append(f["path"])
    return {"made_owner_only": changed}


def accept(key: str, reason: str) -> dict:
    """Mark a finding as intended (e.g. a web server that serves the owner's site). It stays listed as 'accepted' but no
    longer lowers the score. Undo with unaccept."""
    if not re.fullmatch(r"[a-z0-9-]{1,60}", key or ""):
        raise ValueError("Invalid finding key")
    if not (reason or "").strip():
        raise ValueError("Say why it is intended")
    acc = dict(kv.get("security_accepted", {}) or {})
    acc[key] = {"reason": reason.strip()[:200], "ts": time.time()}
    kv.set("security_accepted", acc)
    _cache.pop("overview", None)
    return {"accepted": key, "reason": reason.strip()[:200]}


def unaccept(key: str) -> dict:
    acc = dict(kv.get("security_accepted", {}) or {})
    acc.pop(key, None)
    kv.set("security_accepted", acc)
    _cache.pop("overview", None)
    return {"unaccepted": key}
