"""PS4 modding tools (the owner's own projects) as optional JARVIS modules: install, update, open.

* BO2 PS4 Injector – github.com/XlHomicide/Black-ops2-injector-for-kali-linux- (Python / PySide6)
* ENKISH GTA RTM    – github.com/XlHomicide/RTM-tool-for-kali-               (.NET 8 / Avalonia)

Both talk to the owner's own jailbroken PS4 (GoldHEN / ps4debug). JARVIS only installs and opens them; every
console operation happens inside the tool's own window, under the owner's control – there is deliberately no AI tool
that injects, writes game memory or edits outfits. Disabled until the owner enables them. No sudo is ever run:
missing system packages are reported with the exact command to run.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import time
import tomllib
from pathlib import Path

from modules.base import MODULES_DIR, Field, Module, ModuleError, run_logged
from modules.manager import manager


LAUNCH_WAIT_S = 20   # how long launch() waits for the app's window before reporting "started, no window yet"
STOP_WAIT_S = 8      # how long stop() waits for the app to close after asking it to
LOG_TAIL = 400       # lines of log returned to the Side Applications workspace
SCREEN_SIZE = (1280, 800)   # size of an app's in-JARVIS screen (the viewer scales it to the panel)


def _tail(path: Path, lines: int = LOG_TAIL) -> list[str]:
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - 256_000))
            return fh.read().decode(errors="replace").splitlines()[-lines:]
    except OSError:
        return []


def _git(path: Path, *args: str, timeout: int = 60) -> tuple[int, str]:
    p = subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout or p.stderr).strip()


class DesktopApp(Module):
    """A desktop program from a git checkout: installed = launcher works; opened on demand (no service)."""
    kind = "desktop-app"
    repo_url = ""
    default_dir = ""        # the owner's existing checkout, used when present
    launcher = "run.sh"

    def __init__(self) -> None:
        self.fields = [Field("path", "Folder of the tool's git checkout", default=self._default_path(),
                             help="Your existing checkout is used if it is there; otherwise Install clones it here.")]

    def _default_path(self) -> str:
        p = Path(self.default_dir).expanduser()
        return str(p if p.exists() else (MODULES_DIR / self.id) / "src")

    def path(self) -> Path:
        return Path(self.cfg("path") or self._default_path()).expanduser()

    # -- checks
    def check_configured(self):
        return True, "the console IP is set inside the tool itself"

    def check_running(self):
        if not self.running_pids():
            return None, "not open – opened on demand"
        t = self.window_title()
        return None, (f"open: “{t}”" if t else "starting (process running, no window yet)")

    def check_connection(self):
        ok, why = self.check_installed()
        return (True, "ready to open") if ok else (False, why)

    def is_app_process(self, exe: str, argv: list[str]) -> bool:
        raise NotImplementedError

    def running_pids(self) -> list[int]:
        """PIDs of the real app: matched on the process's actual executable and arguments, not on text in some
        command line (a shell command that merely mentions the tool must not count as 'open')."""
        out = []
        for d in Path("/proc").iterdir():
            if not d.name.isdigit():
                continue
            try:
                exe = os.readlink(d / "exe")
                argv = (d / "cmdline").read_bytes().split(b"\0")
                argv = [x.decode(errors="replace") for x in argv if x]
            except OSError:
                continue
            if argv and self.is_app_process(exe, argv):
                out.append(int(d.name))
        return out

    def version(self):
        rc, out = _git(self.path(), "log", "-1", "--format=%h %cs") if (self.path() / ".git").exists() else (1, "")
        return out if rc == 0 else None

    # -- lifecycle
    def _ensure_checkout(self, progress) -> Path:
        path = self.path()
        if (path / ".git").exists():
            progress(f"Using the existing checkout at {path}")
            return path
        if path.exists() and any(path.iterdir()):
            raise ModuleError(f"{path} exists but is not a git checkout – set another folder in Configure.")
        path.parent.mkdir(parents=True, exist_ok=True)
        run_logged(["git", "clone", "--depth", "1", self.repo_url, str(path)], progress, timeout=1800)
        return path

    def update(self, progress):
        path = self.path()
        if not (path / ".git").exists():
            raise ModuleError("Not installed from git – run Install first.")
        rc, dirty = _git(path, "status", "--porcelain", "--untracked-files=no", timeout=300)
        if dirty:
            raise ModuleError(f"{path} has uncommitted changes; JARVIS will not pull over your work. Commit or stash them first.")
        before = self.version()
        run_logged(["git", "-C", str(path), "pull", "--ff-only"], progress, timeout=1800)
        res = self.install(progress)
        res["updated"] = f"{before} → {self.version()}"
        return res

    def launch(self, where: str = "desktop") -> dict:
        """Open the tool, unchanged, and verify it is still running after a moment.
        where="desktop": its own window on this computer's desktop. where="jarvis": on the app's private screen,
        which the Side Applications page shows live inside the JARVIS window (mouse and keyboard go to the app)."""
        ok, why = self.check_installed()
        if not ok:
            raise ModuleError(f"{self.name} is not installed: {why}")
        already = self.running_pids()
        if already:
            run = self.last_run() or {}
            return {"opened": False, "already_open": True, "pids": already,
                    "where": "jarvis" if run.get("display") == self.screen_display() else "desktop"}
        env = {**os.environ, **self.launch_env()}
        env.setdefault("DISPLAY", ":0")
        if where == "jarvis":
            env["DISPLAY"] = self.start_screen()["display"]
        log = self.log_path()
        log.parent.mkdir(parents=True, exist_ok=True)
        if log.exists() and log.stat().st_size > 2_000_000:      # keep one previous run's log
            log.replace(log.with_suffix(".log.1"))
        with open(log, "ab") as fh:
            fh.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} opened from JARVIS =====\n".encode())
            fh.flush()
            proc = subprocess.Popen([str(self.path() / self.launcher)], cwd=self.path(), env=env, stdout=fh, stderr=fh,
                                    stdin=subprocess.DEVNULL, start_new_session=True)
        self._proc = proc
        self._record({"pid": proc.pid, "started": time.time(), "ended": None, "exit_code": None,
                      "stopped_by_jarvis": False, "display": env["DISPLAY"]})
        # report only what is verified: a live process is "started"; "window_shown" needs an actual window
        deadline = time.time() + LAUNCH_WAIT_S
        window = None
        while time.time() < deadline:
            time.sleep(1)
            if proc.poll() is not None:
                self._record({"ended": time.time(), "exit_code": proc.returncode})
                run_out = log.read_text(errors="replace").rsplit("opened from JARVIS =====\n", 1)[-1]   # this run only
                tail = run_out[-600:].strip()
                raise ModuleError(f"{self.name} exited at once (code {proc.returncode}). Last output: {tail or '(none)'}")
            window = self.window_title()
            if window:
                break
        if window and where == "jarvis":
            self.fit_window()
        return {"started": True, "window_shown": bool(window), "window": window, "pid": proc.pid, "where": where,
                "note": None if window else "Process is running but its window has not appeared yet (still loading – "
                                            "slow when the disk is busy). Check again in a moment.",
                "log": str(log)}

    def launch_env(self) -> dict:
        """Extra environment the app needs when JARVIS (a systemd service) starts it – a service does not read ~/.zshrc."""
        return {}

    window_hint = ""        # start of the app's window title, for toolkits that do not set _NET_WM_PID (Avalonia)
    window_hints: tuple[str, ...] = ()      # several possible title starts (an app whose splash and main window are named differently)

    def _title_pattern(self) -> str:
        hints = self.window_hints or ((self.window_hint,) if self.window_hint else ())
        return "^(" + "|".join(re.escape(x) for x in hints) + ")" if hints else ""

    def _windows(self, visible_only: bool = True) -> list[tuple[str, str]]:
        """(window id, title) of visible X11 windows that belong to the app. Matched by process id; when the toolkit
        does not record one, by the app's own window title – and only while the app's own process is running."""
        pids = self.running_pids()
        if not pids:
            return []
        if self.app_display() == self.screen_display():          # its private screen: only this app draws there
            return [(w, t) for w, t, mapped in _x11("list", self.screen_display()) or [] if mapped]
        env = {**os.environ, "DISPLAY": self.app_display()}

        def name(w):
            return subprocess.run(["xdotool", "getwindowname", w], capture_output=True, text=True, timeout=10, env=env).stdout.strip()
        out = []
        for pid in pids:
            r = subprocess.run(["xdotool", "search", *(["--onlyvisible"] if visible_only else []), "--pid", str(pid)], capture_output=True, text=True,
                               timeout=10, env=env)
            out += [(w, name(w)) for w in r.stdout.split()]
        if not out and self._title_pattern():
            r = subprocess.run(["xdotool", "search", *(["--onlyvisible"] if visible_only else []), "--name", self._title_pattern()],
                               capture_output=True, text=True, timeout=10, env=env)
            out = [(w, name(w)) for w in r.stdout.split()]
        return [(w, t) for w, t in out if t]

    def window_title(self) -> str | None:
        """Title of an X11 window belonging to the app (or None). A window that exists but is minimised or hidden is still the
        app's window – reported with a note, so a running app is not shown as 'starting' for hours."""
        wins = self._windows()
        if wins:
            return wins[0][1]
        hidden = self._windows(visible_only=False)
        return f"{hidden[0][1]} (minimised or hidden)" if hidden else None

    def selftest(self):
        ok, detail = self.check_connection()
        return {"ok": ok, "detail": detail}

    # -- Side Applications workspace: state, stop, focus, logs, settings, diagnostics
    _proc: subprocess.Popen | None = None

    # ---- the app's private screen, shown inside the JARVIS window -------------------------------------------------
    display_no = 0          # X display number of the app's own screen (Xvnc, local connections only)

    def screen_display(self) -> str:
        return f":{self.display_no}"

    def screen_port(self) -> int:
        return 5900 + self.display_no

    def app_display(self) -> str:
        """The X display the running app is on (its private screen, or the desktop)."""
        run = self.last_run() or {}
        return run.get("display") or os.environ.get("DISPLAY", ":0")

    def _screen_file(self) -> Path:
        return (MODULES_DIR / self.id) / "screen.json"

    def screen_pid(self) -> int | None:
        """PID of this app's own Xvnc – verified by executable and display number, never assumed from the file."""
        try:
            pid = json.loads(self._screen_file().read_text())["pid"]
            exe = os.path.basename(os.readlink(f"/proc/{pid}/exe"))
            argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        except (OSError, ValueError, KeyError):
            return None
        xvnc = os.path.basename(os.path.realpath(shutil.which("Xvnc") or "Xvnc"))   # Xtightvnc / Xtigervnc
        return pid if exe in ("Xvnc", xvnc) and self.screen_display().encode() in argv else None

    def start_screen(self) -> dict:
        """Start the app's private screen (Xvnc) if it is not running. Password-protected, reachable only from this
        computer (JARVIS relays it to the page through its own signed-in connection)."""
        pid = self.screen_pid()
        if pid:
            return {"display": self.screen_display(), "pid": pid, "started": False}
        if not shutil.which("Xvnc") or not shutil.which("vncpasswd"):
            raise ModuleError("Showing the app inside JARVIS needs a VNC X server (Xvnc). Install with: sudo apt install tightvncserver")
        lock = Path(f"/tmp/.X{self.display_no}-lock")
        if lock.exists():
            raise ModuleError(f"X display {self.screen_display()} is already used by another program, so {self.name} cannot get its own screen.")
        d = MODULES_DIR / self.id
        d.mkdir(parents=True, exist_ok=True)
        password = os.urandom(6).hex()[:8]                        # VNC passwords are at most 8 characters
        pw = d / "screen.passwd"
        enc = subprocess.run(["vncpasswd", "-f"], input=password.encode(), capture_output=True, timeout=10).stdout
        pw.write_bytes(enc)
        pw.chmod(0o600)
        w, h = SCREEN_SIZE
        log = open(d / "screen.log", "ab")
        proc = subprocess.Popen(["Xvnc", self.screen_display(), "-geometry", f"{w}x{h}", "-depth", "24",
                                 "-localhost", "-rfbport", str(self.screen_port()), "-nolisten", "tcp",
                                 "-rfbauth", str(pw), "-alwaysshared", "-desktop", self.name],   # TightVNC + TigerVNC
                                stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
        self._screen_file().write_text(json.dumps({"pid": proc.pid, "password": password}))
        self._screen_file().chmod(0o600)
        sock = Path(f"/tmp/.X11-unix/X{self.display_no}")
        end = time.time() + 15
        while time.time() < end:
            if proc.poll() is not None:
                raise ModuleError(f"The private screen for {self.name} failed to start (code {proc.returncode}): "
                                  + (d / "screen.log").read_text(errors="replace")[-400:])
            if sock.exists():
                try:
                    socket.create_connection(("127.0.0.1", self.screen_port()), timeout=1).close()
                    return {"display": self.screen_display(), "pid": proc.pid, "started": True}
                except OSError:
                    pass
            time.sleep(0.3)
        raise ModuleError(f"The private screen for {self.name} did not come up within 15 s.")

    def screen_info(self) -> dict | None:
        pid = self.screen_pid()
        if not pid:
            return None
        data = json.loads(self._screen_file().read_text())
        return {"display": self.screen_display(), "port": self.screen_port(), "password": data["password"]}

    def stop_screen(self) -> bool:
        pid = self.screen_pid()
        if not pid:
            return False
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        return True

    def fit_window(self) -> bool:
        """Make the app's window fill its private screen (there is no window manager there to maximise it)."""
        if self.app_display() != self.screen_display():
            return False
        wins = self._windows()
        for w, _t in wins:
            _x11("fit", self.screen_display(), w)
        return bool(wins)

    def log_path(self) -> Path:
        return (MODULES_DIR / self.id) / "app.log"

    def _run_file(self) -> Path:
        return (MODULES_DIR / self.id) / "run.json"

    def _record(self, upd: dict) -> None:
        f = self._run_file()
        cur = self.last_run() or {}
        cur.update(upd)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(cur))

    def last_run(self) -> dict | None:
        try:
            return json.loads(self._run_file().read_text())
        except (OSError, ValueError):
            return None

    def app_state(self) -> dict:
        """stopped | starting | running | crashed | not_installed – each from a real check, never assumed."""
        pids = self.running_pids()
        run = self.last_run() or {}
        if self._proc is not None and self._proc.poll() is not None and run.get("pid") == self._proc.pid \
                and run.get("exit_code") is None:
            self._record({"ended": time.time(), "exit_code": self._proc.returncode})
            run = self.last_run() or {}
        where = "jarvis" if run.get("display") == self.screen_display() else "desktop"
        if pids:
            win = self.window_title()
            return {"state": "running" if win else "starting", "pids": pids, "window": win, "where": where,
                    "since": run.get("started") if run.get("pid") in pids else None}
        self.stop_screen()          # the app closed (from its own window or by JARVIS): free its private screen
        ok, why = self.check_installed()
        if not ok:
            return {"state": "not_installed", "detail": why}
        code = run.get("exit_code")
        if run.get("stopped_by_jarvis"):
            return {"state": "stopped", "last_exit": code, "ended": run.get("ended")}
        if code not in (None, 0) and code != -signal.SIGTERM:
            return {"state": "crashed", "last_exit": code, "ended": run.get("ended"),
                    "detail": self.explain_crash(code)}
        return {"state": "stopped", "last_exit": code, "ended": run.get("ended")}

    def explain_crash(self, code: int) -> str:
        """Turn an exit code into the real reason where the app's own output says why."""
        tail = "\n".join(_tail(self.log_path(), 60)).lower()
        if re.search(r"you must install|framework[^\n]*was not found|install missing framework|aka\.ms/dotnet", tail):
            return (f"exit code {code}: the .NET 8 runtime was not found by the program. Install it (sudo apt install dotnet-runtime-8.0) or "
                    "install .NET 8 under ~/.dotnet – JARVIS sets DOTNET_ROOT for it automatically when ~/.dotnet exists.")
        if "cannot open display" in tail or "xopendisplay" in tail:
            return f"exit code {code}: the program could not open a display (no desktop session available to JARVIS)."
        return f"last run ended with exit code {code} – see the log"

    def stop(self) -> dict:
        """Ask the app to close (SIGTERM to the app's own processes only – matched exactly, never by name)."""
        pids = self.running_pids()
        if not pids:
            return {"stopped": False, "detail": "not running"}
        for pid in pids:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        end = time.time() + STOP_WAIT_S
        while time.time() < end and self.running_pids():
            time.sleep(0.3)
        left = self.running_pids()
        if not left:
            self.stop_screen()
        self._record({"ended": time.time(), "stopped_by_jarvis": True,
                      "exit_code": self._proc.poll() if self._proc is not None else None})
        if left:
            return {"stopped": False, "still_running": left,
                    "detail": f"{self.name} did not close within {STOP_WAIT_S}s (it may be asking to save). Close it in its window."}
        return {"stopped": True, "pids": pids}

    def focus(self) -> dict:
        wins = self._windows()
        if not wins:
            return {"focused": False, "detail": "no open window"}
        env = {**os.environ, "DISPLAY": self.app_display()}
        r = subprocess.run(["xdotool", "windowactivate", wins[-1][0]], capture_output=True, text=True, timeout=10, env=env)
        return {"focused": r.returncode == 0, "window": wins[-1][1], **({"detail": r.stderr.strip()} if r.returncode else {})}

    def own_logs(self) -> list[Path]:
        return []

    def logs(self, lines: int = LOG_TAIL) -> dict:
        out = {"jarvis_capture": {"path": str(self.log_path()), "lines": _tail(self.log_path(), lines)}}
        for p in self.own_logs():
            out[p.name] = {"path": str(p), "lines": _tail(p, lines)}
        return out

    def app_settings(self) -> dict:
        return {}

    def diagnose(self) -> dict:
        ok, why = self.check_installed()
        return {"checks": [{"name": "Installed", "ok": ok, "detail": why}]}


# ----------------------------------------------------------------------------- BO2 PS4 Injector
BO2_SYSTEM_PKGS = ["python3-venv", "libegl1", "libgl1", "libxkbcommon-x11-0", "libxcb-cursor0", "libxcb-icccm4",
                   "libxcb-keysyms1", "libxcb-shape0", "libfontconfig1", "libdbus-1-3"]


def _x11(cmd: str, display: str, *args: str):
    """Run the libX11 helper (modules/x11win.py) in its own process; None if it fails."""
    import sys
    try:
        r = subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("x11win.py")), cmd, display, *args],
                           capture_output=True, text=True, timeout=15)
        return json.loads(r.stdout) if r.returncode == 0 else None
    except (subprocess.TimeoutExpired, ValueError, OSError):
        return None


def _missing_debs(pkgs: list[str]) -> list[str]:
    p = subprocess.run(["dpkg-query", "-W", "-f=${Package} ${db:Status-Status}\n", *pkgs], capture_output=True, text=True)
    ok = {l.split()[0] for l in p.stdout.splitlines() if l.endswith(" installed")}
    return [x for x in pkgs if x not in ok]


class Bo2Injector(DesktopApp):
    id = "bo2-injector"
    name = "BO2 PS4 Injector"
    description = ("Your Black Ops II (PS4) injector: loads mod menu payloads into BO2 on your own GoldHEN-jailbroken PS4 "
                   "(GoldHEN plugin, ps4debug ELF, GSC). Offline/local use only.")
    homepage = "https://github.com/XlHomicide/Black-ops2-injector-for-kali-linux-"
    requirements = "PS4 with GoldHEN; Python 3.11+, PySide6 (in the tool's own .venv); Qt system libraries"
    agent = "ps4_tools"
    launch_tool = "open_bo2_injector"
    display_no = 51
    window_hint = "BO2 PS4 Injector"
    repo_url = "https://github.com/XlHomicide/Black-ops2-injector-for-kali-linux-.git"
    default_dir = "~/Black-ops2-injector-for-kali-linux-"

    def is_app_process(self, exe, argv):
        venv = str(self.path() / ".venv/bin")
        return (argv[0].startswith(venv) or exe.startswith(venv)) and argv[1:3] == ["-m", "bo2inject"]

    def check_installed(self):
        py = self.path() / ".venv/bin/python"
        if not (self.path() / "bo2inject").is_dir():
            return False, f"no checkout at {self.path()}"
        if not py.exists():
            return False, "the tool's .venv is missing"
        r = subprocess.run([str(py), "-I", "-c", "import importlib.util as u,sys;sys.exit(0 if u.find_spec('PySide6') else 1)"],
                           capture_output=True, timeout=300)
        if r.returncode:
            return False, "PySide6 is not installed in the tool's .venv"
        missing = _missing_debs(BO2_SYSTEM_PKGS)
        if missing:
            return False, f"missing system packages: {' '.join(missing)}"
        return True, f"installed at {self.path()}"

    def version(self):
        init = self.path() / "bo2inject/__init__.py"
        m = re.search(r"__version__\s*=\s*['\"]([^'\"]+)", init.read_text()) if init.exists() else None
        return m.group(1) if m else super().version()

    def install_plan(self):
        missing = _missing_debs(BO2_SYSTEM_PKGS)
        return {"supported": True, "needs_sudo": bool(missing), "download_mb": 250,
                "steps": [f"Use your checkout at {self.path()} (or clone {self.homepage})",
                          "Private .venv in the checkout with PySide6 (no system pip)",
                          "Default config to ~/.config/bo2-injector/ (kept if present), payload folder ~/bo2-payloads"],
                "notes": (f"First install the Qt system libraries yourself: sudo apt-get install -y {' '.join(missing)}"
                          if missing else "System libraries are present.")}

    def install(self, progress):
        missing = _missing_debs(BO2_SYSTEM_PKGS)
        if missing:
            raise ModuleError("System packages needed first (JARVIS does not run sudo). In a terminal run: "
                              f"sudo apt-get install -y {' '.join(missing)}")
        path = self._ensure_checkout(progress)
        py = path / ".venv/bin/python"
        if not py.exists():
            run_logged(["python3", "-m", "venv", str(path / ".venv")], progress, timeout=600)
        run_logged([str(py), "-m", "pip", "install", "-q", "-r", str(path / "requirements.txt")], progress, timeout=3600)
        cfg = Path.home() / ".config/bo2-injector/config.toml"
        if not cfg.exists() and (path / "config/config.toml").exists():
            cfg.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(path / "config/config.toml", cfg)
            progress(f"Default config written to {cfg}")
        (Path.home() / "bo2-payloads").mkdir(exist_ok=True)
        (path / self.launcher).chmod(0o755)
        ok, why = self.check_installed()
        if not ok:
            raise ModuleError(f"Install finished but the check failed: {why}")
        return {"installed": self.version(), "path": str(path)}

    def _config(self) -> tuple[Path | None, dict]:
        """The injector's own config, in its own search order: $BO2INJECT_CONFIG, user file, bundled default."""
        for p in (os.environ.get("BO2INJECT_CONFIG"), Path.home() / ".config/bo2-injector/config.toml",
                  self.path() / "config/config.toml"):
            if p and Path(p).exists():
                try:
                    return Path(p), tomllib.loads(Path(p).read_text())
                except (OSError, tomllib.TOMLDecodeError) as exc:
                    return Path(p), {"_error": f"cannot read: {exc}"}
        return None, {}

    def own_logs(self):
        state = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "bo2-injector"
        return [p for p in (state / "injector.log",) if p.exists()]

    def app_settings(self):
        path, cfg = self._config()
        games = {k: {"name": v.get("name", k), "title_ids": v.get("title_ids", []),
                     "supported_versions": v.get("supported_versions", [])} for k, v in (cfg.get("games") or {}).items()}
        state = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "bo2-injector"
        hist = state / "history.jsonl"
        return {"config_file": str(path) if path else None, "error": cfg.get("_error"),
                "console": cfg.get("console", {}), "ps4debug": cfg.get("ps4debug", {}), "games": games,
                "menu_library": cfg.get("menu_library") or str(self.path() / "library"),
                "history_entries": sum(1 for _ in open(hist, errors="replace")) if hist.exists() else 0,
                "note": "Edited inside the injector (its Settings tab saves to the config file above)."}

    def diagnose(self):
        res = super().diagnose()
        path, cfg = self._config()
        res["checks"].append({"name": "Config", "ok": bool(path) and "_error" not in cfg,
                              "detail": cfg.get("_error") or (str(path) if path else "no config file")})
        host = (cfg.get("console") or {}).get("host", "")
        if not host:
            res["checks"].append({"name": "Console", "ok": None, "detail": "No PS4 IP set yet – set it in the injector's Settings."})
            return res
        ok, _ = self.check_installed()
        if not ok:
            return res
        # the injector's own read-only probe: reachability, GoldHEN, ps4debug, running game Title ID / version
        try:
            r = subprocess.run([str(self.path() / self.launcher), "status"], cwd=self.path(), capture_output=True,
                               text=True, timeout=120, stdin=subprocess.DEVNULL)
            text = (r.stdout + ("\n" + r.stderr if r.stderr else "")).strip()
            res["checks"].append({"name": f"Console {host} (injector's own status probe)", "ok": r.returncode == 0,
                                  "detail": text[-3000:] or f"exit code {r.returncode}"})
        except subprocess.TimeoutExpired:
            res["checks"].append({"name": f"Console {host}", "ok": False, "detail": "status probe timed out after 120s"})
        return res

    def instructions(self):
        return ("Open it from here or ask JARVIS to open the BO2 injector; then connect to your PS4 inside the tool. "
                "Compiling .gsc source needs gsc-tool (see the tool's README) – JARVIS does not build it.")


# ----------------------------------------------------------------------------- ENKISH GTA RTM (the owner's own app)
def _dotnet() -> str | None:
    cand = Path.home() / ".dotnet/dotnet"
    return str(cand) if cand.exists() else shutil.which("dotnet")


class AriseRtm(DesktopApp):
    id = "arise-rtm"                       # id kept so existing settings and tool names keep working
    name = "ENKISH GTA RTM"
    description = ("Your own RTM application (XlHomicide/RTM-Tool-for-kali-): a native Linux app for GTA V on your own GoldHEN-jailbroken "
                   "PS4 – Dashboard, Outfit Studio, Vehicle Studio, Story Mode Studio, Memory Inspector, Console Manager, Payload Centre "
                   "and Mod Menu Creator. JARVIS launches and supervises it; every console operation happens inside its own window.")
    homepage = "https://github.com/XlHomicide/RTM-tool-for-kali-"
    requirements = "PS4 with GoldHEN, GTA V; .NET 8 SDK only to (re)build"
    agent = "ps4_tools"
    launch_tool = "open_arise_rtm"
    display_no = 52
    window_hints = ("KISHIN", "ENKISH", "Arise Outfit RTM")      # main window "KISHIN REMASTERED – KISHIN RTM …", splash "ENKISH GTA RTM"
    repo_url = "https://github.com/XlHomicide/RTM-tool-for-kali-.git"
    default_dir = "~/RTM-tool-for-kali-"

    def launch_env(self):
        dn = _dotnet()
        env = {"AVALONIA_TELEMETRY_OPTOUT": "1", "DOTNET_CLI_TELEMETRY_OPTOUT": "1"}
        if dn and Path(dn).parent != Path("/usr/share/dotnet"):
            env["DOTNET_ROOT"] = str(Path(dn).resolve().parent)       # the apphost finds .NET 8 here, not in the service's environment
        return env

    def is_app_process(self, exe, argv):
        built = str(self.path() / "publish/AriseOutfitRtm.Gui")
        return exe == built or (Path(argv[0]).name == "dotnet" and "AriseOutfitRtm.Gui" in " ".join(argv[1:4]))

    def check_installed(self):
        if not (self.path() / "AriseOutfitRtm.sln").exists():
            return False, f"no checkout at {self.path()}"
        exe = self.path() / "publish/AriseOutfitRtm.Gui"
        if exe.exists() and os.access(exe, os.X_OK):
            return True, f"self-contained build at {exe}"
        return False, "not built yet (Install builds it with .NET 8)"

    def install_plan(self):
        return {"supported": True, "needs_sudo": not _dotnet(), "download_mb": 150,
                "steps": [f"Use your checkout at {self.path()} (or clone {self.homepage})",
                          "If ./publish has no build: ./build.sh publish (restore, build, run its test suite, publish)"],
                "notes": ("Uses the .NET SDK at " + _dotnet()) if _dotnet() else
                         "Needs the .NET 8 SDK to build: sudo apt-get install -y dotnet-sdk-8.0"}

    def install(self, progress):
        path = self._ensure_checkout(progress)
        exe = path / "publish/AriseOutfitRtm.Gui"
        if not exe.exists():
            dn = _dotnet()
            if not dn:
                raise ModuleError("The .NET 8 SDK is needed to build it (JARVIS does not run sudo). In a terminal run: "
                                  "sudo apt-get install -y dotnet-sdk-8.0")
            env = {**os.environ, "PATH": f"{Path(dn).parent}:{os.environ.get('PATH', '')}",
                   "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "AVALONIA_TELEMETRY_OPTOUT": "1"}
            run_logged(["bash", str(path / "build.sh"), "publish"], progress, env=env, timeout=5400)
        else:
            progress(f"Using the existing build in {path / 'publish'}")
        (path / self.launcher).chmod(0o755)
        ok, why = self.check_installed()
        if not ok:
            raise ModuleError(f"Install finished but the check failed: {why}")
        return {"installed": self.version(), "path": str(path)}

    def update(self, progress):
        # a pull may change the source: rebuild so ./publish matches it
        exe = self.path() / "publish/AriseOutfitRtm.Gui"
        path = self.path()
        if not (path / ".git").exists():
            raise ModuleError("Not installed from git – run Install first.")
        rc, dirty = _git(path, "status", "--porcelain", "--untracked-files=no", timeout=300)
        if dirty:
            raise ModuleError(f"{path} has uncommitted changes; JARVIS will not pull over your work. Commit or stash them first.")
        before = self.version()
        run_logged(["git", "-C", str(path), "pull", "--ff-only"], progress, timeout=1800)
        if self.version() != before and exe.exists():
            progress("Source changed – rebuilding ./publish")
            dn = _dotnet()
            if not dn:
                raise ModuleError("Updated the source, but the .NET 8 SDK is needed to rebuild: sudo apt-get install -y dotnet-sdk-8.0")
            env = {**os.environ, "PATH": f"{Path(dn).parent}:{os.environ.get('PATH', '')}",
                   "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "AVALONIA_TELEMETRY_OPTOUT": "1"}
            run_logged(["bash", str(path / "build.sh"), "publish"], progress, env=env, timeout=5400)
        return {"updated": f"{before} → {self.version()}"}

    def _payloads(self) -> list[Path]:
        d = self.path() / "publish/payload"
        return sorted(d.glob("*.bin")) if d.is_dir() else []

    def _presets_dir(self) -> Path:
        return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "arise-outfit-rtm" / "presets"

    def _profile_dir(self) -> Path:
        built = self.path() / "publish/profile"     # the app loads profile/ next to its executable
        return built if built.exists() else self.path() / "profile"

    def app_settings(self):
        prof = self._profile_dir()
        game = {}
        try:
            for line in (prof / "game.ini").read_text(errors="replace").splitlines():
                if "=" in line and not line.lstrip().startswith((";", "#")):
                    k, v = line.split("=", 1)
                    game[k.strip()] = v.strip()
        except OSError:
            pass
        pre = self._presets_dir()
        presets = sorted(p.stem for p in pre.glob("*")) if pre.exists() else []
        payloads = self._payloads()
        return {"profile_dir": str(prof), "game": game, "offsets_file": (prof / "offsets.ini").exists(),
                "presets_dir": str(pre), "presets": presets, "payload": str(payloads[0]) if payloads else None, "payloads": [p.name for p in payloads],
                "note": "The PS4 IP is typed in the tool's window each session; presets are saved by the tool itself."}

    def diagnose(self):
        res = super().diagnose()
        prof = self._profile_dir()
        for f in ("game.ini", "offsets.ini"):
            res["checks"].append({"name": f"Profile {f}", "ok": (prof / f).exists(), "detail": str(prof / f)})
        pls = self._payloads()
        res["checks"].append({"name": "Payload(s) shipped with the app", "ok": bool(pls),
                              "detail": ", ".join(p.name for p in pls) if pls else f"no .bin in {self.path() / 'publish/payload'}"})
        res["checks"].append({"name": "Console", "ok": None,
                              "detail": "The console connection is made inside the tool (Connect PS4) – JARVIS does not probe it."})
        return res

    def instructions(self):
        return ("Open it from here or ask JARVIS to open the RTM tool; connect to your PS4 inside the tool. "
                "Live changes while online can get your account flagged by Rockstar – your call.")


bo2 = manager.register(Bo2Injector())
arise = manager.register(AriseRtm())


@manager.tool("bo2-injector", "open_bo2_injector",
              "Open the owner's BO2 PS4 Injector (it does nothing to the console by itself). where='desktop' (default): "
              "its own window on the desktop; where='jarvis': inside JARVIS (Side Applications page).",
              {"properties": {"where": {"type": "string", "enum": ["desktop", "jarvis"]}}})
def open_bo2_injector(a):
    return bo2.launch(a.get("where") or "desktop")


@manager.tool("arise-rtm", "open_arise_rtm",
              "Open the owner's ENKISH GTA RTM application. where='desktop' (default): its own window on the "
              "desktop; where='jarvis': inside JARVIS (Side Applications page).",
              {"properties": {"where": {"type": "string", "enum": ["desktop", "jarvis"]}}})
def open_arise_rtm(a):
    return arise.launch(a.get("where") or "desktop")
