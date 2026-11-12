"""Environment inspection ("jarvis doctor").

Performs the pre-flight inspection on the actual laptop: OS, desktop session,
Python/Node, RAM/CPU/disk, USB & persistence, dependencies, Docker, systemd,
existing JARVIS installations, ports in use, databases and configuration —
without ever printing secret values.
"""

from __future__ import annotations

import importlib.util
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

import psutil

from jarvis.core.paths import INSTALL_ROOT, default_home
from jarvis.services.desktop.session import detect

SECRET_KEY_RE = re.compile(r"(?i)(KEY|TOKEN|SECRET|PASSWORD|PASS|CREDENTIAL)")
APT_RECOMMENDED = {
    "xdotool": "xdotool", "wmctrl": "wmctrl", "xprop": "x11-utils", "notify-send": "libnotify-bin",
    "import": "imagemagick", "parec": "pulseaudio-utils", "arecord": "alsa-utils", "espeak-ng": "espeak-ng",
    "rg": "ripgrep", "smartctl": "smartmontools",
}


def _run(cmd: list[str], timeout: float = 5) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return (r.stdout or r.stderr).strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _human(n: float) -> str:
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} PB"


def _dir_size(path: Path, limit: int = 200_000) -> int:
    total = 0
    count = 0
    for root, dirs, files in os.walk(path):
        for f in files:
            count += 1
            if count > limit:
                return total
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


def find_jarvis_installs(roots: list[Path], depth: int = 4) -> list[dict[str, Any]]:
    found = []
    me = INSTALL_ROOT.resolve()
    for root in roots:
        if not root.is_dir():
            continue
        base = len(root.parts)
        for dirpath, dirnames, filenames in os.walk(root):
            d = Path(dirpath)
            if len(d.parts) - base > depth:
                dirnames[:] = []
                continue
            dirnames[:] = [x for x in dirnames if x not in ("node_modules", ".git", "__pycache__", "venv", ".venv", "site-packages",
                                                            ".cache", "proc", "sys")]
            for name in list(dirnames):
                if "jarvis" in name.lower():
                    p = (d / name).resolve()
                    if p == me or str(p).startswith(str(default_home())):
                        continue
                    entry: dict[str, Any] = {"path": str(p), "name": name}
                    try:
                        entry["modified"] = os.path.getmtime(p)
                        names = set(os.listdir(p))
                    except OSError:
                        continue
                    entry["has_env_file"] = ".env" in names
                    entry["has_git"] = ".git" in names
                    entry["python_files"] = sum(1 for n in names if n.endswith(".py"))
                    entry["has_package_json"] = "package.json" in names
                    entry["databases"] = [n for n in names if n.endswith((".db", ".sqlite", ".sqlite3"))]
                    entry["size"] = _dir_size(p)
                    entry["size_h"] = _human(entry["size"])
                    if entry["has_env_file"]:
                        try:
                            keys = [ln.split("=", 1)[0].strip() for ln in (p / ".env").read_text(errors="replace").splitlines()
                                    if "=" in ln and not ln.strip().startswith("#")]
                            entry["env_keys"] = keys  # names only, never values
                        except OSError:
                            pass
                    found.append(entry)
                    dirnames.remove(name)
    return sorted(found, key=lambda e: -e.get("modified", 0))


def inspect_env(scan_home: bool = True) -> dict[str, Any]:
    r: dict[str, Any] = {}
    osr = {}
    try:
        for line in Path("/etc/os-release").read_text().splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                osr[k] = v.strip('"')
    except OSError:
        pass
    r["os"] = {"name": osr.get("PRETTY_NAME", platform.platform()), "id": osr.get("ID"), "kernel": platform.release(),
               "is_kali": osr.get("ID") == "kali", "arch": platform.machine()}
    info = detect()
    r["desktop"] = info.to_dict()
    r["python"] = {"version": sys.version.split()[0], "executable": sys.executable,
                   "venv": sys.prefix != sys.base_prefix,
                   "system_site_packages": (Path(sys.prefix) / "pyvenv.cfg").exists() and
                   "include-system-site-packages = true" in (Path(sys.prefix) / "pyvenv.cfg").read_text()}
    r["node"] = {"version": _run(["node", "--version"]) or None, "npm": _run(["npm", "--version"]) or None}
    vm = psutil.virtual_memory()
    r["hardware"] = {"cpu_model": next((ln.split(":", 1)[1].strip() for ln in Path("/proc/cpuinfo").read_text().splitlines()
                                        if ln.startswith("model name")), platform.processor()) if Path("/proc/cpuinfo").exists() else "",
                     "cores": psutil.cpu_count(), "ram_total": _human(vm.total), "ram_available": _human(vm.available),
                     "swap_total": _human(psutil.swap_memory().total)}
    disks = []
    for part in psutil.disk_partitions():
        if part.mountpoint.startswith(("/snap", "/proc", "/sys", "/run/user")):
            continue
        try:
            u = psutil.disk_usage(part.mountpoint)
        except OSError:
            continue
        disks.append({"mount": part.mountpoint, "device": part.device, "fstype": part.fstype, "total": _human(u.total),
                      "free": _human(u.free), "percent_used": u.percent})
    r["disks"] = disks
    from jarvis.services.monitor import SystemMonitor  # local import keeps doctor light

    r["persistence"] = SystemMonitor.persistence_info()
    r["usb"] = json.loads(_run(["lsblk", "-J", "-o", "NAME,SIZE,TYPE,MOUNTPOINT,RM,TRAN,LABEL"]) or "{}").get("blockdevices", [])
    r["tools"] = {t: bool(shutil.which(t)) for t in ["git", "docker", "systemctl", "xdotool", "wmctrl", "xprop", "notify-send",
                                                     "import", "xfce4-screenshooter", "parec", "pw-record", "arecord", "paplay",
                                                     "aplay", "espeak-ng", "piper", "ffmpeg", "rg", "smartctl", "tailscale",
                                                     "chromium", "google-chrome", "firefox-esr", "qterminal",
                                                     "xfce4-terminal", "thunar", "code", "discord", "spotify", "playerctl"]}
    r["python_modules"] = {m: importlib.util.find_spec(m) is not None for m in
                           ["fastapi", "uvicorn", "openai", "psutil", "pydantic", "cryptography", "pyatspi", "vosk",
                            "openwakeword", "numpy"]}
    docker = {"installed": bool(shutil.which("docker"))}
    if docker["installed"]:
        out = _run(["docker", "info", "--format", "{{.ServerVersion}}"])
        docker["daemon"] = out if out and "error" not in out.lower() and "permission" not in out.lower() else None
        docker["note"] = None if docker["daemon"] else (out[:200] or "daemon not reachable")
    r["docker"] = docker
    sysd = _run(["systemctl", "is-system-running"])
    r["systemd"] = {"available": bool(sysd) and "offline" not in sysd and "not been booted" not in sysd, "state": sysd[:60],
                    "user_manager": bool(_run(["systemctl", "--user", "is-system-running"]))}
    # ports
    listening = []
    try:
        for c in psutil.net_connections(kind="inet"):
            if c.status == psutil.CONN_LISTEN and c.laddr:
                name = ""
                if c.pid:
                    try:
                        name = psutil.Process(c.pid).name()
                    except psutil.Error:
                        pass
                listening.append({"port": c.laddr.port, "address": c.laddr.ip, "process": name})
    except (psutil.AccessDenied, OSError):
        pass
    r["listening_ports"] = sorted(listening, key=lambda x: x["port"])
    from jarvis.core.config import SettingsManager
    from jarvis.core.paths import get_paths

    paths = get_paths()
    s = SettingsManager(paths.settings).current if paths.settings.exists() else None
    port = s.server.port if s else 8770
    r["jarvis"] = {"install_root": str(INSTALL_ROOT), "data_home": str(paths.home), "data_home_exists": paths.home.exists(),
                   "data_size": _human(_dir_size(paths.home)) if paths.home.exists() else "0 B", "port": port,
                   "port_free": _port_free(port), "owner_token_exists": paths.owner_token.exists(),
                   "openai_key_configured": _key_configured(paths)}
    env_vars = sorted(k for k in os.environ if k.startswith(("OPENAI", "JARVIS")))
    r["environment_variables"] = [{"name": k, "set": True} for k in env_vars]  # values never shown
    if scan_home:
        r["existing_jarvis_installs"] = find_jarvis_installs([Path.home()])
    r["recommendations"] = recommendations(r)
    return r


def _port_free(port: int) -> bool:
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _key_configured(paths) -> bool:
    if os.environ.get("OPENAI_API_KEY"):
        return True
    try:
        from jarvis.security.secrets import CredentialStore

        return CredentialStore(paths.secrets).has("OPENAI_API_KEY") if paths.secrets.exists() else False
    except Exception:
        return False


def recommendations(r: dict[str, Any]) -> list[str]:
    rec = []
    missing_apt = sorted({pkg for tool, pkg in APT_RECOMMENDED.items() if not shutil.which(tool)})
    if missing_apt:
        rec.append("Install recommended system tools: sudo apt install " + " ".join(missing_apt))
    if r["desktop"]["backend"] == "wayland":
        rec.append("Wayland session detected: window management is limited. XFCE on X11 gives full desktop control.")
    if r["desktop"]["backend"] == "none":
        rec.append("No graphical session detected from this shell; run JARVIS from your desktop session (or the autostart entry).")
    if not r["python_modules"].get("pyatspi"):
        rec.append("For accessibility-based UI control: sudo apt install python3-pyatspi (venv must use --system-site-packages).")
    if not r["python_modules"].get("vosk"):
        rec.append("For offline speech recognition & wake word: pip install vosk and download vosk-model-small-en-us-0.15 (~40 MB).")
    for d in r["disks"]:
        if d["mount"] == "/" and d["percent_used"] > 90:
            rec.append(f"Root filesystem is {d['percent_used']}% full — free space before installing optional components.")
    if not r["jarvis"]["port_free"]:
        rec.append(f"Port {r['jarvis']['port']} is in use (JARVIS already running, or choose another port with --port).")
    if not r["jarvis"]["openai_key_configured"]:
        rec.append("Configure your OpenAI API key: jarvis set-key  (or Settings → AI in the HUD).")
    if r.get("existing_jarvis_installs"):
        rec.append(f"{len(r['existing_jarvis_installs'])} other JARVIS folder(s) found — JARVIS will not touch them. Use "
                   "`jarvis import-env <path>` to reuse an API key from an old install, and ask JARVIS to compare/clean them up.")
    if r["docker"]["installed"] and not r["docker"].get("daemon"):
        rec.append("Docker CLI found but the daemon isn't reachable (start it, or add your user to the docker group).")
    return rec


def format_report(r: dict[str, Any]) -> str:
    lines = ["JARVIS ENVIRONMENT REPORT", "=" * 60]
    lines.append(f"OS:        {r['os']['name']} (kernel {r['os']['kernel']}, {r['os']['arch']})")
    d = r["desktop"]
    lines.append(f"Desktop:   {d['session_type']} / {d['desktop'] or 'unknown'} → automation backend: {d['backend']}")
    lines.append(f"Python:    {r['python']['version']} ({r['python']['executable']})")
    lines.append(f"Node.js:   {r['node']['version'] or 'not installed'}")
    h = r["hardware"]
    lines.append(f"Hardware:  {h['cpu_model']} · {h['cores']} cores · RAM {h['ram_total']} ({h['ram_available']} free) · swap {h['swap_total']}")
    lines.append("Disks:")
    for x in r["disks"]:
        lines.append(f"  {x['mount']:<22} {x['free']:>10} free of {x['total']:>10} ({x['percent_used']}% used) {x['fstype']}")
    p = r["persistence"]
    lines.append(f"Live/persistence: live={p.get('live_system')} persistence={p.get('persistence')} mounts={len(p.get('mounts', []))}")
    lines.append(f"Docker:    {'installed' if r['docker']['installed'] else 'not installed'}"
                 + (f", daemon {r['docker']['daemon']}" if r['docker'].get('daemon') else ""))
    lines.append(f"systemd:   {r['systemd']['state'] or 'unavailable'} (user manager: {r['systemd']['user_manager']})")
    missing = [t for t, ok in r["tools"].items() if not ok]
    lines.append(f"Tools missing: {', '.join(missing) or 'none'}")
    mods = [m for m, ok in r["python_modules"].items() if not ok]
    lines.append(f"Python modules missing: {', '.join(mods) or 'none'}")
    j = r["jarvis"]
    lines.append(f"JARVIS:    install {j['install_root']} · data {j['data_home']} ({j['data_size']}) · port {j['port']} "
                 f"{'free' if j['port_free'] else 'IN USE'} · OpenAI key {'configured' if j['openai_key_configured'] else 'NOT configured'}")
    if r.get("existing_jarvis_installs"):
        lines.append("Other JARVIS installations found (left untouched):")
        for e in r["existing_jarvis_installs"][:15]:
            lines.append(f"  {e['path']}  {e['size_h']}  .env={'yes' if e['has_env_file'] else 'no'}  git={'yes' if e['has_git'] else 'no'}"
                         f"  py={e['python_files']}  db={','.join(e['databases']) or '-'}")
    if r["listening_ports"]:
        lines.append("Listening ports: " + ", ".join(f"{x['port']}({x['process'] or '?'})" for x in r["listening_ports"][:25]))
    if r["recommendations"]:
        lines.append("")
        lines.append("RECOMMENDATIONS")
        lines += [f"  • {x}" for x in r["recommendations"]]
    return "\n".join(lines)
