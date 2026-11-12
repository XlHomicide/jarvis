"""Desktop control service (X11/XFCE first, graceful degradation elsewhere).

Capabilities: application discovery/launch/close/restart with verification,
window listing/focus/minimise/maximise/move/close, mouse and keyboard input,
screenshots, opening files/URLs with default handlers, and AT-SPI
accessibility inspection.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil

from jarvis.services.desktop.apps import AppIndex, Resolution, resolve
from jarvis.services.desktop.session import DisplayInfo, detect
from jarvis.services.terminal import run_exec

log = logging.getLogger("jarvis.desktop")

TERMINAL_CLASSES = {"qterminal", "xfce4-terminal", "xterm", "gnome-terminal", "gnome-terminal-server", "konsole",
                    "terminator", "kitty", "alacritty", "tilix", "urxvt", "st", "lxterminal", "mate-terminal",
                    "x-terminal-emulator", "terminology", "wezterm", "foot"}


@dataclass
class Window:
    id: str
    desktop: int
    pid: int
    x: int
    y: int
    w: int
    h: int
    wm_class: str
    title: str
    process: str = ""
    active: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "desktop": self.desktop, "pid": self.pid, "geometry": [self.x, self.y, self.w, self.h],
                "wm_class": self.wm_class, "title": self.title, "process": self.process, "active": self.active}

    def matches(self, names: list[str]) -> bool:
        hay = f"{self.wm_class} {self.title} {self.process}".lower()
        for n in names:
            n = (n or "").lower().strip()
            if len(n) >= 3 and n in hay:
                return True
        return False

    @property
    def is_terminal(self) -> bool:
        cls = self.wm_class.lower().split(".")
        return bool(set(cls) & TERMINAL_CLASSES) or self.process.lower() in TERMINAL_CLASSES


class DesktopUnavailable(RuntimeError):
    pass


class DesktopService:
    def __init__(self, tmp_dir: Path, screenshot_dir: Path, preferred_backend: str = "auto"):
        self.tmp_dir = tmp_dir
        self.screenshot_dir = screenshot_dir
        self.preferred = preferred_backend
        self.info: DisplayInfo = detect(preferred_backend)
        self.apps = AppIndex()
        self._launched: dict[int, dict[str, Any]] = {}

    def redetect(self, preferred: str | None = None) -> DisplayInfo:
        if preferred:
            self.preferred = preferred
        self.info = detect(self.preferred)
        return self.info

    def env(self) -> dict[str, str]:
        e = dict(os.environ)
        e.update(self.info.env())
        return e

    @property
    def x11(self) -> bool:
        return self.info.backend == "x11" and bool(self.info.display)

    def _require_x11(self, *tools: str) -> None:
        if not self.x11:
            raise DesktopUnavailable(
                f"This action needs an X11 session (current: {self.info.session_type}/{self.info.backend}). "
                + " ".join(self.info.notes))
        missing = [t for t in tools if not shutil.which(t)]
        if missing:
            raise DesktopUnavailable(f"Missing tools: {', '.join(missing)}. Install with: sudo apt install {' '.join(missing)}")

    async def _x(self, *argv: str, timeout: float = 10) -> tuple[int | None, str, str]:
        return await run_exec(list(argv), timeout=timeout, env=self.env())

    # ------------------------------------------------------------ windows
    async def list_windows(self) -> list[Window]:
        self._require_x11("wmctrl")
        rc, out, err = await self._x("wmctrl", "-lpGx")
        if rc != 0:
            # xfwm4 (and others) leave _NET_CLIENT_LIST unset while no client windows exist
            if "client list" in err.lower() and await self._wm_running():
                return []
            raise DesktopUnavailable(f"wmctrl failed: {err.strip() or 'no EWMH window manager?'}")
        active = await self.active_window_id()
        wins: list[Window] = []
        for line in out.splitlines():
            parts = line.split(None, 9)
            if len(parts) < 9:
                continue
            wid, desk, pid, x, y, w, h, cls = parts[:8]
            title = parts[9] if len(parts) > 9 else ""
            try:
                pid_i = int(pid)
            except ValueError:
                pid_i = 0
            proc = ""
            if pid_i > 0:
                try:
                    proc = psutil.Process(pid_i).name()
                except (psutil.Error, OSError):
                    proc = ""
            try:
                desk_i = int(desk)
            except ValueError:
                desk_i = -1
            if desk_i == -1 and cls in ("N/A", "") and not title:
                continue  # panels/desktop
            win = Window(id=wid, desktop=desk_i, pid=pid_i, x=int(x), y=int(y), w=int(w), h=int(h),
                         wm_class=cls, title=title, process=proc)
            win.active = active is not None and int(wid, 16) == active
            wins.append(win)
        return wins

    async def _wm_running(self) -> bool:
        rc, out, _ = await self._x("wmctrl", "-m")
        return rc == 0 and "Name:" in out

    async def active_window_id(self) -> int | None:
        if shutil.which("xdotool"):
            rc, out, _ = await self._x("xdotool", "getactivewindow")
            if rc == 0 and out.strip().isdigit():
                return int(out.strip())
        if shutil.which("xprop"):
            rc, out, _ = await self._x("xprop", "-root", "_NET_ACTIVE_WINDOW")
            m = re.search(r"0x[0-9a-f]+", out)
            if rc == 0 and m:
                return int(m.group(0), 16)
        return None

    async def active_window(self) -> Window | None:
        for w in await self.list_windows():
            if w.active:
                return w
        return None

    async def find_windows(self, query: str) -> list[Window]:
        q = query.strip().lower()
        wins = await self.list_windows()
        if re.fullmatch(r"0x[0-9a-f]+", q):
            return [w for w in wins if int(w.id, 16) == int(q, 16)]
        if q.isdigit():
            pid = int(q)
            return [w for w in wins if w.pid == pid]
        exact = [w for w in wins if q in (w.process.lower(), w.wm_class.lower().split(".")[0], w.wm_class.lower().split(".")[-1])]
        if exact:
            return exact
        names = [q]
        res = resolve(query, self.apps, {})
        if res:
            names += res.match_names
        return [w for w in wins if w.matches(names)]

    async def window_action(self, window_id: str, action: str, geometry: list[int] | None = None) -> dict[str, Any]:
        self._require_x11("wmctrl")
        wid = window_id
        if action == "focus":
            rc, _, err = await self._x("wmctrl", "-ia", wid)
        elif action == "close":
            rc, _, err = await self._x("wmctrl", "-ic", wid)
        elif action == "maximize":
            rc, _, err = await self._x("wmctrl", "-ir", wid, "-b", "add,maximized_vert,maximized_horz")
        elif action == "unmaximize":
            rc, _, err = await self._x("wmctrl", "-ir", wid, "-b", "remove,maximized_vert,maximized_horz")
        elif action == "fullscreen":
            rc, _, err = await self._x("wmctrl", "-ir", wid, "-b", "toggle,fullscreen")
        elif action == "minimize":
            self._require_x11("xdotool")
            rc, _, err = await self._x("xdotool", "windowminimize", str(int(wid, 16)))
        elif action == "restore":
            rc, _, err = await self._x("wmctrl", "-ia", wid)
        elif action == "move_resize":
            if not geometry or len(geometry) != 4:
                raise ValueError("geometry [x, y, width, height] required")
            g = ",".join(str(int(v)) for v in geometry)
            rc, _, err = await self._x("wmctrl", "-ir", wid, "-e", f"0,{g}")
        else:
            raise ValueError(f"unknown window action '{action}'")
        if rc != 0:
            return {"ok": False, "error": err.strip() or f"exit {rc}"}
        await asyncio.sleep(0.35)
        verified = await self._verify_window_action(wid, action)
        return {"ok": True, "verified": verified}

    async def _verify_window_action(self, wid: str, action: str) -> bool | None:
        try:
            wins = {int(w.id, 16): w for w in await self.list_windows()}
        except DesktopUnavailable:
            return None
        key = int(wid, 16)
        if action == "close":
            return key not in wins
        if action in ("focus", "restore"):
            return key in wins and wins[key].active
        if action in ("maximize", "unmaximize", "minimize", "fullscreen") and shutil.which("xprop"):
            rc, out, _ = await self._x("xprop", "-id", wid, "_NET_WM_STATE")
            if rc != 0:
                return None
            if action == "maximize":
                return "MAXIMIZED_VERT" in out
            if action == "unmaximize":
                return "MAXIMIZED_VERT" not in out
            if action == "minimize":
                return "HIDDEN" in out
            return None
        return key in wins

    # --------------------------------------------------------- applications
    def resolve_app(self, query: str, aliases: dict[str, str]) -> Resolution | None:
        return resolve(query, self.apps, aliases)

    async def launch(self, query: str, aliases: dict[str, str], args: list[str] | None = None,
                     files: list[str] | None = None, new_instance: bool = False,
                     verify_timeout: float = 8.0) -> dict[str, Any]:
        if self.info.backend == "none":
            raise DesktopUnavailable("No graphical session detected; cannot launch desktop applications.")
        res = self.resolve_app(query, aliases)
        if res is None:
            suggestions = [a.name for _, a in self.apps.search(query, 5)]
            return {"ok": False, "error": f"I couldn't find an installed application matching '{query}'.",
                    "suggestions": suggestions}
        if not new_instance and not files and self.x11 and shutil.which("wmctrl"):
            existing = [w for w in await self.list_windows() if w.matches(res.match_names)]
            if existing:
                target = existing[0]
                await self.window_action(target.id, "focus")
                return {"ok": True, "verified": True, "status": "already_running", "app": res.label,
                        "window": target.to_dict(),
                        "summary": f"{res.label} was already running — brought its window to the front."}
        argv = res.argv if res.app is None or not files else res.app.argv(files)
        if res.app and res.app.terminal:
            term = self.resolve_app("terminal", aliases)
            if term and term.argv[0] != "exo-open":
                argv = term.argv + ["-e"] + argv
        argv = argv + list(args or [])
        if files and res.app is None:
            argv = argv + list(files)
        return await self.spawn_and_verify(argv, res.label, res.match_names, verify_timeout,
                                           launcher_role=res.kind == "role")

    async def spawn_and_verify(self, argv: list[str], label: str, match_names: list[str],
                               verify_timeout: float = 8.0, launcher_role: bool = False) -> dict[str, Any]:
        before: set[str] = set()
        if self.x11 and shutil.which("wmctrl"):
            try:
                before = {w.id for w in await self.list_windows()}
            except DesktopUnavailable:
                before = set()
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        errlog = self.tmp_dir / f"launch-{int(time.time() * 1000)}.log"
        try:
            with open(errlog, "wb") as fh:
                proc = subprocess.Popen(argv, env=self.env(), stdin=subprocess.DEVNULL, stdout=fh, stderr=fh,
                                        start_new_session=True, cwd=str(Path.home()))
        except FileNotFoundError:
            return {"ok": False, "error": f"Executable not found: {argv[0]}"}
        except OSError as exc:
            return {"ok": False, "error": f"Failed to start {label}: {exc}"}
        self._launched[proc.pid] = {"label": label, "argv": argv, "started": time.time()}
        deadline = time.time() + verify_timeout
        window: Window | None = None
        exit_code: int | None = None
        while time.time() < deadline:
            await asyncio.sleep(0.4)
            exit_code = proc.poll()
            if self.x11 and shutil.which("wmctrl"):
                try:
                    wins = await self.list_windows()
                except DesktopUnavailable:
                    wins = []
                new = [w for w in wins if w.id not in before]
                tree = _descendants(proc.pid)
                for w in new:
                    if w.pid in tree or w.matches(match_names + [label]):
                        window = w
                        break
                if window is None and launcher_role and len(new) == 1:
                    window = new[0]
                if window:
                    break
            if exit_code not in (None, 0):
                break
            if not self.x11 and exit_code is None and time.time() > deadline - verify_timeout + 2.5:
                break
        stderr_tail = ""
        try:
            stderr_tail = errlog.read_text("utf-8", "replace")[-2000:]
        except OSError:
            pass
        finally:
            try:
                errlog.unlink()
            except OSError:
                pass
        if window:
            return {"ok": True, "verified": True, "status": "window_opened", "app": label, "pid": proc.pid,
                    "window": window.to_dict(), "summary": f"{label} is open (window '{window.title}' detected)."}
        alive = proc.poll() is None
        if exit_code not in (None, 0):
            return {"ok": False, "verified": False, "status": "exited", "app": label, "exit_code": exit_code,
                    "error": f"{label} exited immediately with code {exit_code}.", "stderr": stderr_tail}
        procs = _find_processes(match_names)
        if alive or procs:
            return {"ok": True, "verified": not self.x11, "status": "process_running", "app": label,
                    "pid": proc.pid, "processes": procs[:5],
                    "summary": (f"{label} started (process running" + (", but no window detected yet)." if self.x11 else ")."))}
        if exit_code == 0 and launcher_role:
            return {"ok": True, "verified": False, "status": "launcher_exited", "app": label,
                    "summary": f"Launcher for {label} ran successfully, but I could not confirm a new window."}
        return {"ok": False, "verified": False, "status": "unknown", "app": label,
                "error": f"{label} did not appear to start.", "stderr": stderr_tail}

    async def close_app(self, query: str, force: bool = False, timeout: float = 6.0) -> dict[str, Any]:
        res = self.resolve_app(query, {})
        names = [query] + (res.match_names if res else [])
        closed_ids: list[str] = []
        closed_titles: list[str] = []
        if self.x11 and shutil.which("wmctrl"):
            for w in [w for w in await self.list_windows() if w.matches(names)]:
                await self._x("wmctrl", "-ic", w.id)
                closed_ids.append(w.id)
                closed_titles.append(w.title)
        procs = _find_process_objs(names)
        if not closed_ids and not procs:
            return {"ok": True, "verified": True, "closed_windows": [],
                    "summary": f"No running instance of '{query}' was found — nothing to close."}

        def alive(ps: list[psutil.Process]) -> list[psutil.Process]:
            out = []
            for p in ps:
                try:
                    if p.is_running() and p.status() != psutil.STATUS_ZOMBIE:
                        out.append(p)
                except psutil.Error:
                    pass
            return out

        deadline = time.time() + timeout
        while time.time() < deadline:
            await asyncio.sleep(0.4)
            procs = alive(procs)
            if not procs:
                break
        windows_left: list[str] = []
        if closed_ids:
            try:
                current = {w.id for w in await self.list_windows()}
                windows_left = [i for i in closed_ids if i in current]
            except DesktopUnavailable:
                pass
        if procs and (force or not closed_ids):
            for p in procs:
                try:
                    p.terminate()
                except psutil.Error:
                    pass
            _, still = psutil.wait_procs(procs, timeout=4)
            if still and force:
                for p in still:
                    try:
                        p.kill()
                    except psutil.Error:
                        pass
                psutil.wait_procs(still, timeout=3)
            procs = alive(procs)
        if not procs and not windows_left:
            return {"ok": True, "verified": True, "closed_windows": closed_titles,
                    "summary": f"{res.label if res else query} has been closed."}
        if not windows_left and procs:
            return {"ok": True, "verified": False, "closed_windows": closed_titles,
                    "remaining_processes": [p.pid for p in procs],
                    "summary": (f"Window closed, but {query} is still running in the background "
                                f"(likely in the system tray). Ask me to force-close it to terminate the process.")}
        return {"ok": False, "verified": False, "closed_windows": closed_titles,
                "remaining_processes": [p.pid for p in procs], "windows_still_open": windows_left,
                "error": f"{query} did not close (it may be showing a 'save changes' dialog). Use force to terminate."}

    # --------------------------------------------------------------- input
    async def mouse(self, action: str, x: int | None = None, y: int | None = None, button: int = 1,
                    clicks: int = 1, amount: int = 3) -> dict[str, Any]:
        self._require_x11("xdotool")
        cmds: list[list[str]] = []
        if x is not None and y is not None:
            cmds.append(["xdotool", "mousemove", "--sync", str(int(x)), str(int(y))])
        if action == "move":
            pass
        elif action == "click":
            cmds.append(["xdotool", "click", "--repeat", str(max(1, clicks)), "--delay", "80", str(button)])
        elif action == "double_click":
            cmds.append(["xdotool", "click", "--repeat", "2", "--delay", "60", str(button)])
        elif action == "down":
            cmds.append(["xdotool", "mousedown", str(button)])
        elif action == "up":
            cmds.append(["xdotool", "mouseup", str(button)])
        elif action in ("scroll_up", "scroll_down"):
            btn = "4" if action == "scroll_up" else "5"
            cmds.append(["xdotool", "click", "--repeat", str(max(1, amount)), "--delay", "30", btn])
        else:
            raise ValueError(f"unknown mouse action '{action}'")
        for c in cmds:
            rc, _, err = await self._x(*c)
            if rc != 0:
                return {"ok": False, "error": err.strip() or f"xdotool exit {rc}"}
        rc, out, _ = await self._x("xdotool", "getmouselocation", "--shell")
        loc = dict(line.split("=", 1) for line in out.splitlines() if "=" in line) if rc == 0 else {}
        return {"ok": True, "position": {"x": int(loc.get("X", -1)), "y": int(loc.get("Y", -1))} if loc else None}

    async def keyboard(self, text: str | None = None, keys: str | None = None, window_id: str | None = None,
                       delay_ms: int = 12) -> dict[str, Any]:
        self._require_x11("xdotool")
        target = ["--window", str(int(window_id, 16))] if window_id else []
        if window_id:
            await self._x("wmctrl", "-ia", window_id) if shutil.which("wmctrl") else None
            await asyncio.sleep(0.2)
        if text:
            rc, _, err = await self._x("xdotool", "type", "--clearmodifiers", "--delay", str(delay_ms), "--", text,
                                       timeout=max(10, len(text) * delay_ms / 1000 + 5))
            if rc != 0:
                return {"ok": False, "error": err.strip()}
        if keys:
            seq = [k for k in re.split(r"\s+", keys.strip()) if k]
            for k in seq:
                if not re.fullmatch(r"[A-Za-z0-9_+\-]+", k):
                    return {"ok": False, "error": f"invalid key spec '{k}'"}
            rc, _, err = await self._x("xdotool", "key", "--clearmodifiers", *([] if not target else []), *seq)
            if rc != 0:
                return {"ok": False, "error": err.strip()}
        return {"ok": True}

    # -------------------------------------------------------------- screen
    async def screenshot(self, window_id: str | None = None, region: list[int] | None = None) -> dict[str, Any]:
        if self.info.backend == "none":
            raise DesktopUnavailable("No graphical session for screenshots.")
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
        path = self.screenshot_dir / f"screen-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 1000:03d}.png"
        attempts: list[list[str]] = []
        if self.info.backend == "wayland":
            if shutil.which("grim"):
                attempts.append(["grim", str(path)])
            if shutil.which("gnome-screenshot"):
                attempts.append(["gnome-screenshot", "-f", str(path)])
        else:
            if shutil.which("import"):
                if window_id:
                    attempts.append(["import", "-window", window_id, str(path)])
                elif region:
                    x, y, w, h = (int(v) for v in region)
                    attempts.append(["import", "-window", "root", "-crop", f"{w}x{h}+{x}+{y}", "+repage", str(path)])
                else:
                    attempts.append(["import", "-window", "root", str(path)])
            if shutil.which("xfce4-screenshooter") and not window_id and not region:
                attempts.append(["xfce4-screenshooter", "-f", "-s", str(path)])
            if shutil.which("scrot"):
                attempts.append(["scrot", "-o", str(path)])
            if shutil.which("maim"):
                attempts.append(["maim", str(path)])
            if shutil.which("gnome-screenshot"):
                attempts.append(["gnome-screenshot", "-f", str(path)])
        errors = []
        for argv in attempts:
            rc, _, err = await self._x(*argv, timeout=20)
            if rc == 0 and path.exists() and path.stat().st_size > 0:
                w, h = _png_size(path)
                return {"ok": True, "path": str(path), "width": w, "height": h, "tool": argv[0],
                        "bytes": path.stat().st_size}
            errors.append(f"{argv[0]}: {err.strip()[:200] or rc}")
        if not attempts:
            return {"ok": False, "error": "No screenshot tool installed (install imagemagick, scrot or xfce4-screenshooter)."}
        return {"ok": False, "error": "Screenshot failed: " + "; ".join(errors)}

    def prune_screenshots(self, keep: int) -> int:
        files = sorted(self.screenshot_dir.glob("screen-*.png"), key=lambda p: p.stat().st_mtime, reverse=True)
        n = 0
        for f in files[keep:]:
            try:
                f.unlink()
                n += 1
            except OSError:
                pass
        return n

    async def screen_size(self) -> tuple[int, int] | None:
        if shutil.which("xdpyinfo") and self.x11:
            rc, out, _ = await self._x("xdpyinfo")
            m = re.search(r"dimensions:\s+(\d+)x(\d+)", out)
            if m:
                return int(m.group(1)), int(m.group(2))
        if shutil.which("xdotool") and self.x11:
            rc, out, _ = await self._x("xdotool", "getdisplaygeometry")
            if rc == 0 and len(out.split()) == 2:
                a, b = out.split()
                return int(a), int(b)
        return None

    # -------------------------------------------------------- open things
    async def open_path(self, target: str) -> dict[str, Any]:
        if self.info.backend == "none":
            raise DesktopUnavailable("No graphical session to open files in.")
        opener = None
        for cand in (["exo-open"], ["xdg-open"], ["gio", "open"]):
            if shutil.which(cand[0]):
                opener = cand
                break
        if not opener:
            return {"ok": False, "error": "No opener (xdg-open/exo-open/gio) installed."}
        is_url = bool(re.match(r"^[a-z][a-z0-9+.\-]*://", target)) or target.startswith("mailto:")
        if not is_url:
            p = Path(os.path.expanduser(target))
            if not p.exists():
                return {"ok": False, "error": f"Path does not exist: {p}"}
            target = str(p.resolve())
        label = os.path.basename(target.rstrip("/")) or target
        names = [label]
        if not is_url and os.path.isdir(target):
            names += ["thunar", "file manager", "nautilus", "pcmanfm", "dolphin"]
        return await self.spawn_and_verify(opener + [target], label, names, verify_timeout=6.0, launcher_role=True)


def _descendants(pid: int) -> set[int]:
    try:
        p = psutil.Process(pid)
        return {pid} | {c.pid for c in p.children(recursive=True)}
    except psutil.Error:
        return {pid}


def _find_process_objs(names: list[str]) -> list[psutil.Process]:
    wanted = {n.lower() for n in names if n and len(n) >= 3}
    out = []
    me = os.getpid()
    for p in psutil.process_iter(["pid", "name", "exe", "username"]):
        try:
            if p.pid == me or p.info["username"] != psutil.Process().username():
                continue
            name = (p.info["name"] or "").lower()
            exe = os.path.basename(p.info["exe"] or "").lower()
            if name in wanted or exe in wanted:
                out.append(p)
        except (psutil.Error, OSError):
            continue
    return out


def _find_processes(names: list[str]) -> list[dict[str, Any]]:
    return [{"pid": p.pid, "name": p.info.get("name")} for p in _find_process_objs(names)]


def _png_size(path: Path) -> tuple[int, int]:
    try:
        with path.open("rb") as fh:
            head = fh.read(24)
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")
    except OSError:
        pass
    return 0, 0


def kill_pid(pid: int, sig: int = signal.SIGTERM) -> None:
    os.kill(pid, sig)
