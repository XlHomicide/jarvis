"""Local computer control for Kali Linux: applications, commands, processes,
services, Docker, screenshots. All entry points are wrapped as agent tools with
risk levels in agents/system_agent.py – nothing here is exposed directly."""
from __future__ import annotations

import configparser
import difflib
import os
import re
import shlex
import shutil
import signal
import subprocess
import time
from pathlib import Path

import psutil

from core.config import settings

APP_DIRS = [Path("/usr/share/applications"), Path.home() / ".local/share/applications",
            Path("/var/lib/flatpak/exports/share/applications")]
ALIASES = {
    "firefox": "firefox-esr", "browser": "firefox-esr", "web browser": "firefox-esr",
    "terminal": "qterminal", "files": "thunar", "file manager": "thunar", "text editor": "mousepad",
    "editor": "mousepad", "burp": "burpsuite", "wireshark": "wireshark", "settings": "xfce4-settings-manager",
    "vscode": "code", "vs code": "code", "spotify": "spotify", "discord": "discord",
}


def gui_env() -> dict:
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")
    env.setdefault("XAUTHORITY", str(Path.home() / ".Xauthority"))
    env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path=/run/user/{os.getuid()}/bus")
    return env


# ------------------------------------------------------------------ applications
def list_apps() -> list[dict]:
    apps: dict[str, dict] = {}
    for d in APP_DIRS:
        if not d.is_dir():
            continue
        for f in d.glob("*.desktop"):
            cp = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                cp.read(f, encoding="utf-8")
                e = cp["Desktop Entry"]
            except (configparser.Error, KeyError, UnicodeDecodeError):
                continue
            if e.get("NoDisplay", "false").lower() == "true" or e.get("Type") != "Application":
                continue
            apps[f.stem] = {"id": f.stem, "name": e.get("Name", f.stem), "exec": e.get("Exec", ""),
                            "icon": e.get("Icon", ""), "categories": e.get("Categories", ""),
                            "comment": e.get("Comment", "")}
    return sorted(apps.values(), key=lambda a: a["name"].lower())


def _resolve_app(name: str) -> dict | None:
    key = ALIASES.get(name.lower().strip(), name.lower().strip())
    apps = list_apps()
    for a in apps:
        if a["id"].lower() == key or a["name"].lower() == key:
            return a
    for a in apps:
        if key in a["id"].lower() or key in a["name"].lower():
            return a
    names = {a["name"].lower(): a for a in apps} | {a["id"].lower(): a for a in apps}
    close = difflib.get_close_matches(key, names.keys(), n=1, cutoff=0.6)
    return names[close[0]] if close else None


def launch_app(name: str, args: list[str] | None = None) -> dict:
    app = _resolve_app(name)
    env = gui_env()
    if app:
        if args:
            cmd = [c for c in shlex.split(app["exec"]) if not c.startswith("%")] + args
            proc = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    start_new_session=True)
        else:
            proc = subprocess.Popen(["gtk-launch", app["id"]], env=env, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, start_new_session=True)
        return {"launched": app["name"], "id": app["id"], "pid": proc.pid}
    exe = shutil.which(ALIASES.get(name.lower(), name))
    if exe:
        proc = subprocess.Popen([exe, *(args or [])], env=env, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        return {"launched": exe, "pid": proc.pid}
    raise FileNotFoundError(f"No installed application matches '{name}'")


def open_target(target: str) -> dict:
    """Open a URL, file or folder with the default handler."""
    if not target.startswith(("http://", "https://")):
        target = str(Path(target).expanduser())
        if not Path(target).exists():
            raise FileNotFoundError(target)
    subprocess.Popen(["xdg-open", target], env=gui_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    return {"opened": target}


def open_terminal(cwd: str | None = None) -> dict:
    term = shutil.which("qterminal") or shutil.which("x-terminal-emulator") or shutil.which("xfce4-terminal")
    if not term:
        raise FileNotFoundError("No terminal emulator found")
    wd = str(Path(cwd or "~").expanduser())
    args = [term, "-w", wd] if term.endswith("qterminal") else [term]
    subprocess.Popen(args, cwd=wd, env=gui_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    return {"terminal": term, "cwd": wd}


PROTECTED_PROCS = {"systemd", "Xorg", "lightdm", "xfwm4", "xfce4-session", "pipewire", "dbus-daemon",
                   "NetworkManager", "sshd", "init", "uvicorn"}


def close_app(name: str, force: bool = False) -> dict:
    name_l = name.lower()
    me = os.getpid()
    killed = []
    for p in psutil.process_iter(["pid", "name", "cmdline", "username"]):
        try:
            if p.pid == me or p.info["username"] != psutil.Process(me).username():
                continue
            pname = (p.info["name"] or "").lower()
            if pname in {x.lower() for x in PROTECTED_PROCS}:
                continue
            cmd = " ".join(p.info["cmdline"] or []).lower()
            if name_l == pname or pname.startswith(name_l) or (len(name_l) > 3 and f"/{name_l}" in cmd.split(" ")[0]):
                p.send_signal(signal.SIGKILL if force else signal.SIGTERM)
                killed.append({"pid": p.pid, "name": p.info["name"]})
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    if not killed:
        raise ProcessLookupError(f"No running process of yours matches '{name}'")
    return {"signalled": killed, "signal": "SIGKILL" if force else "SIGTERM"}


# ------------------------------------------------------------------ commands
def run_command(command: str, cwd: str | None = None, timeout: int = 60) -> dict:
    wd = str(Path(cwd or "~").expanduser())
    start = time.time()
    proc = subprocess.run(command, shell=True, cwd=wd, capture_output=True, text=True,
                          timeout=max(1, min(timeout, 900)), env=gui_env(), executable="/bin/bash")
    out = {"command": command, "cwd": wd, "exit_code": proc.returncode, "succeeded": proc.returncode == 0,
           "stdout": proc.stdout[-8000:], "stderr": proc.stderr[-4000:],
           "duration_s": round(time.time() - start, 2)}
    if proc.returncode and re.search(r"permission denied|operation not permitted|are you root|must be run as root|"
                                     r"a password is required|EACCES", proc.stderr + proc.stdout, re.I):
        out["permission_denied"] = True
        out["note"] = ("Linux denied permission – this did NOT succeed. It needs root: run it again with sudo "
                       "(privileged approval on the desktop or with Face ID).")
    return out


def run_argv(argv: list[str], timeout: int = 30) -> tuple[int, str, str]:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, "", f"{argv[0]}: not found"
    except subprocess.TimeoutExpired:
        return 124, "", f"{argv[0]}: timed out after {timeout}s"


# ------------------------------------------------------------------ processes / services
_proc_cache: dict[int, psutil.Process] = {}
_proc_primed = [0.0]


def processes(sort: str = "cpu", limit: int = 25) -> list[dict]:
    """Processes with real CPU usage: psutil measures CPU between two looks at the same process, so the Process
    objects are kept between calls; the very first call primes them and measures over half a second."""
    alive = {}
    for p in psutil.process_iter():
        alive[p.pid] = _proc_cache.get(p.pid) if p.pid in _proc_cache and _proc_cache[p.pid].is_running() else p
    if time.time() - _proc_primed[0] > 60:
        for p in alive.values():
            try:
                p.cpu_percent(None)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        time.sleep(0.5)
    _proc_primed[0] = time.time()
    _proc_cache.clear()
    _proc_cache.update(alive)
    procs = []
    for p in alive.values():
        try:
            with p.oneshot():
                mi = p.memory_info()
                procs.append({"pid": p.pid, "name": p.name(), "username": p.username(), "status": p.status(),
                              "cpu_percent": round(p.cpu_percent(None), 1), "memory_percent": round(p.memory_percent(), 2),
                              "rss_mb": round(mi.rss / 2**20, 1)})
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    key = "cpu_percent" if sort == "cpu" else "memory_percent"
    procs.sort(key=lambda x: (x.get(key) or 0, x["rss_mb"]), reverse=True)
    return procs[:limit]


def service_status(name: str, user: bool = False) -> dict:
    base = ["systemctl"] + (["--user"] if user else [])
    rc, out, err = run_argv(base + ["show", name, "--no-pager",
                                    "--property=ActiveState,SubState,LoadState,Description,ExecMainStartTimestamp,MainPID"])
    props = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    return {"service": name, "user": user, **props, "error": err.strip() or None}


def failed_services() -> list[str]:
    rc, out, _ = run_argv(["systemctl", "--failed", "--no-legend", "--plain"])
    return [line.split()[0] for line in out.splitlines() if line.strip()]


def service_action(name: str, action: str, user: bool = False) -> dict:
    if action not in {"start", "stop", "restart", "enable", "disable"}:
        raise ValueError("action must be start|stop|restart|enable|disable")
    base = ["systemctl", "--user"] if user else ["sudo", "-n", "systemctl"]
    rc, out, err = run_argv(base + [action, name], timeout=60)
    if rc != 0:
        raise RuntimeError(err.strip() or f"systemctl {action} {name} failed ({rc}). "
                           "System services may need passwordless sudo for JARVIS.")
    return service_status(name, user)


def docker_cmd() -> list[str]:
    rc, _, _ = run_argv(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=15)
    if rc == 0:
        return ["docker"]
    rc, _, _ = run_argv(["sudo", "-n", "docker", "info", "--format", "{{.ServerVersion}}"], timeout=15)
    return ["sudo", "-n", "docker"] if rc == 0 else []


def docker_overview() -> dict:
    base = docker_cmd()
    if not base:
        return {"available": False, "error": "Cannot reach the Docker daemon (is it running? is the user in the docker group?)"}
    fmt = "{{json .}}"
    import json
    def lines(args):
        rc, out, err = run_argv(base + args, timeout=40)
        return [json.loads(l) for l in out.splitlines() if l.strip().startswith("{")]
    return {"available": True, "via_sudo": base[0] == "sudo",
            "containers": lines(["ps", "-a", "--format", fmt]),
            "images": lines(["images", "--format", fmt]),
            "volumes": lines(["volume", "ls", "--format", fmt]),
            "disk": lines(["system", "df", "--format", fmt])}


def docker_logs(container: str, tail: int = 100) -> str:
    base = docker_cmd()
    if not base:
        raise RuntimeError("Docker daemon unavailable")
    rc, out, err = run_argv(base + ["logs", "--tail", str(int(tail)), container], timeout=30)
    return (out + err)[-10000:]


def docker_action(container: str, action: str) -> str:
    if action not in {"start", "stop", "restart"}:
        raise ValueError("action must be start|stop|restart")
    base = docker_cmd()
    if not base:
        raise RuntimeError("Docker daemon unavailable")
    rc, out, err = run_argv(base + [action, container], timeout=120)
    if rc:
        raise RuntimeError(err.strip())
    return out.strip()


# ------------------------------------------------------------------ screenshots
def screenshot() -> dict:
    out = settings.data_dir / "screenshots"
    out.mkdir(exist_ok=True)
    path = out / f"screenshot-{time.strftime('%Y%m%d-%H%M%S')}.png"
    env = gui_env()
    for argv in (["xfce4-screenshooter", "-f", "-s", str(path)], ["import", "-window", "root", str(path)],
                 ["scrot", str(path)], ["gnome-screenshot", "-f", str(path)]):
        if not shutil.which(argv[0]):
            continue
        try:
            subprocess.run(argv, env=env, timeout=20, capture_output=True)
        except subprocess.TimeoutExpired:
            continue
        if path.exists() and path.stat().st_size > 0:
            return {"path": str(path), "size": path.stat().st_size, "tool": argv[0]}
    raise RuntimeError("Screenshot failed: no working screenshot tool / display")


def install_package(package: str) -> dict:
    if not package.replace("-", "").replace(".", "").replace("+", "").isalnum():
        raise ValueError("Invalid package name")
    rc, out, err = run_argv(["sudo", "-n", "apt-get", "install", "-y", package], timeout=900)
    if rc:
        raise RuntimeError((err or out)[-2000:] or f"apt-get failed ({rc}); passwordless sudo may be required")
    return {"installed": package, "output": out[-2000:]}
