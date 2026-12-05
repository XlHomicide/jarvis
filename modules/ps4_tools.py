"""PS4 modding tools (the owner's own projects) as optional JARVIS modules: install, update, open.

* BO2 PS4 Injector – github.com/XlHomicide/Black-ops2-injector-for-kali-linux- (Python / PySide6)
* Arise Outfit RTM  – github.com/XlHomicide/RTM-tool-for-kali-               (.NET 8 / Avalonia)

Both talk to the owner's own jailbroken PS4 (GoldHEN / ps4debug). JARVIS only installs and opens them; every
console operation happens inside the tool's own window, under the owner's control – there is deliberately no AI tool
that injects, writes game memory or edits outfits. Disabled until the owner enables them. No sudo is ever run:
missing system packages are reported with the exact command to run.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from modules.base import MODULES_DIR, Field, Module, ModuleError, run_logged
from modules.manager import manager


LAUNCH_WAIT_S = 20   # how long launch() waits for the app's window before reporting "started, no window yet"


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

    def launch(self) -> dict:
        """Open the tool's window on this computer's desktop, and verify it is still running after a moment."""
        ok, why = self.check_installed()
        if not ok:
            raise ModuleError(f"{self.name} is not installed: {why}")
        already = self.running_pids()
        if already:
            return {"opened": False, "already_open": True, "pids": already}
        env = dict(os.environ)
        env.setdefault("DISPLAY", ":0")
        log = (MODULES_DIR / self.id) / "app.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "ab") as fh:
            proc = subprocess.Popen([str(self.path() / self.launcher)], cwd=self.path(), env=env, stdout=fh, stderr=fh,
                                    stdin=subprocess.DEVNULL, start_new_session=True)
        # report only what is verified: a live process is "started"; "window_shown" needs an actual window
        deadline = time.time() + LAUNCH_WAIT_S
        window = None
        while time.time() < deadline:
            time.sleep(1)
            if proc.poll() is not None:
                tail = log.read_text(errors="replace")[-600:].strip()
                raise ModuleError(f"{self.name} exited at once (code {proc.returncode}). Last output: {tail or '(none)'}")
            window = self.window_title()
            if window:
                break
        return {"started": True, "window_shown": bool(window), "window": window, "pid": proc.pid,
                "note": None if window else "Process is running but its window has not appeared yet (still loading – "
                                            "slow when the disk is busy). Check again in a moment.",
                "log": str(log)}

    def window_title(self) -> str | None:
        """Title of a visible X11 window belonging to the app (or None)."""
        for pid in self.running_pids():
            r = subprocess.run(["xdotool", "search", "--onlyvisible", "--pid", str(pid)], capture_output=True, text=True,
                               timeout=10, env={**os.environ, "DISPLAY": os.environ.get("DISPLAY", ":0")})
            for w in r.stdout.split():
                t = subprocess.run(["xdotool", "getwindowname", w], capture_output=True, text=True, timeout=10).stdout.strip()
                if t:
                    return t
        return None

    def selftest(self):
        ok, detail = self.check_connection()
        return {"ok": ok, "detail": detail}


# ----------------------------------------------------------------------------- BO2 PS4 Injector
BO2_SYSTEM_PKGS = ["python3-venv", "libegl1", "libgl1", "libxkbcommon-x11-0", "libxcb-cursor0", "libxcb-icccm4",
                   "libxcb-keysyms1", "libxcb-shape0", "libfontconfig1", "libdbus-1-3"]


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

    def instructions(self):
        return ("Open it from here or ask JARVIS to open the BO2 injector; then connect to your PS4 inside the tool. "
                "Compiling .gsc source needs gsc-tool (see the tool's README) – JARVIS does not build it.")


# ----------------------------------------------------------------------------- Arise Outfit RTM
def _dotnet() -> str | None:
    cand = Path.home() / ".dotnet/dotnet"
    return str(cand) if cand.exists() else shutil.which("dotnet")


class AriseRtm(DesktopApp):
    id = "arise-rtm"
    name = "Arise Outfit RTM"
    description = ("Your Linux port of the Arise RTM outfit editor for GTA V (PS4 1.57) on your own GoldHEN console: "
                   "edits your character's outfits live over ps4debug. Outfit-only.")
    homepage = "https://github.com/XlHomicide/RTM-tool-for-kali-"
    requirements = "PS4 with GoldHEN, FW 14.00/14.02, GTA V 1.57; .NET 8 SDK only to (re)build"
    agent = "ps4_tools"
    launch_tool = "open_arise_rtm"
    repo_url = "https://github.com/XlHomicide/RTM-tool-for-kali-.git"
    default_dir = "~/RTM-tool-for-kali-"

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

    def instructions(self):
        return ("Open it from here or ask JARVIS to open the Arise tool; connect to your PS4 inside the tool. "
                "Changing outfits while online can get your account flagged by Rockstar – your call.")


bo2 = manager.register(Bo2Injector())
arise = manager.register(AriseRtm())


@manager.tool("bo2-injector", "open_bo2_injector",
              "Open the owner's BO2 PS4 Injector window on this computer's desktop (it does nothing to the console by itself).",
              {"properties": {}})
def open_bo2_injector(a):
    return bo2.launch()


@manager.tool("arise-rtm", "open_arise_rtm",
              "Open the owner's Arise Outfit RTM (GTA V outfit editor) window on this computer's desktop.",
              {"properties": {}})
def open_arise_rtm(a):
    return arise.launch()
