"""Detect the graphical session and which automation tools are available."""

from __future__ import annotations

import glob
import os
import pwd
import shutil
from dataclasses import dataclass, field
from pathlib import Path

TOOLS = ["xdotool", "wmctrl", "xprop", "xdpyinfo", "xwininfo", "xdg-open", "exo-open", "gtk-launch", "gio",
         "notify-send", "import", "scrot", "maim", "xfce4-screenshooter", "gnome-screenshot", "grim", "slurp",
         "ydotool", "wtype", "xclip", "xsel", "wl-copy", "playerctl", "pactl", "parec", "pw-record", "arecord",
         "paplay", "pw-play", "aplay", "ffplay", "mpv", "espeak-ng", "espeak", "piper", "xrandr", "convert",
         "smartctl", "lsblk", "docker", "systemctl", "journalctl", "rg", "git", "flatpak", "snap", "loginctl"]


@dataclass
class DisplayInfo:
    session_type: str  # x11 | wayland | tty | none
    display: str = ""
    wayland_display: str = ""
    xauthority: str = ""
    desktop: str = ""
    dbus: str = ""
    backend: str = "none"  # x11 | wayland | none
    tools: dict[str, bool] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def env(self) -> dict[str, str]:
        out: dict[str, str] = {}
        if self.display:
            out["DISPLAY"] = self.display
        if self.wayland_display:
            out["WAYLAND_DISPLAY"] = self.wayland_display
        if self.xauthority:
            out["XAUTHORITY"] = self.xauthority
        if self.dbus:
            out["DBUS_SESSION_BUS_ADDRESS"] = self.dbus
        if self.desktop:
            out["XDG_CURRENT_DESKTOP"] = self.desktop
        rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        if os.path.isdir(rt):
            out["XDG_RUNTIME_DIR"] = rt
        return out

    def to_dict(self) -> dict:
        return {"session_type": self.session_type, "display": self.display, "wayland_display": self.wayland_display,
                "desktop": self.desktop, "backend": self.backend, "tools": self.tools, "notes": self.notes,
                "has_xauthority": bool(self.xauthority)}


def detect(preferred: str = "auto") -> DisplayInfo:
    env = os.environ
    display = env.get("DISPLAY", "")
    wayland = env.get("WAYLAND_DISPLAY", "")
    session_type = env.get("XDG_SESSION_TYPE", "")
    desktop = env.get("XDG_CURRENT_DESKTOP", "") or env.get("DESKTOP_SESSION", "")
    xauth = env.get("XAUTHORITY", "")
    notes: list[str] = []
    runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"

    # When launched from systemd --user or cron the session variables can be missing.
    if not display and not wayland:
        sockets = sorted(glob.glob("/tmp/.X11-unix/X*"))
        if sockets:
            display = ":" + sockets[0].rsplit("X", 1)[-1]
            notes.append(f"DISPLAY not set; using detected X server {display}")
        wl = sorted(glob.glob(os.path.join(runtime, "wayland-*")))
        wl = [w for w in wl if not w.endswith(".lock")]
        if wl:
            wayland = os.path.basename(wl[0])
            notes.append(f"WAYLAND_DISPLAY not set; using detected {wayland}")
    if display and not xauth:
        try:
            home = Path(pwd.getpwuid(os.getuid()).pw_dir)
        except KeyError:
            home = Path.home()
        cand = home / ".Xauthority"
        if cand.exists():
            xauth = str(cand)
    dbus = env.get("DBUS_SESSION_BUS_ADDRESS", "")
    if not dbus and os.path.exists(os.path.join(runtime, "bus")):
        dbus = f"unix:path={os.path.join(runtime, 'bus')}"

    if not session_type:
        session_type = "wayland" if wayland else ("x11" if display else "tty")
    if session_type not in ("x11", "wayland"):
        session_type = "wayland" if wayland else ("x11" if display else "none")

    tools = {t: shutil.which(t) is not None for t in TOOLS}
    backend = "none"
    if preferred in ("x11", "wayland", "none"):
        backend = preferred
    elif session_type == "x11" and display:
        backend = "x11"
    elif session_type == "wayland":
        backend = "wayland"
        if display:
            notes.append("Wayland session with XWayland: X11 tools only see XWayland windows.")
    if backend == "x11":
        for t in ("xdotool", "wmctrl"):
            if not tools.get(t):
                notes.append(f"'{t}' not installed: sudo apt install {t}")
    if backend == "none":
        notes.append("No graphical display detected — desktop control is unavailable.")
    return DisplayInfo(session_type=session_type, display=display, wayland_display=wayland, xauthority=xauth,
                       desktop=desktop, dbus=dbus, backend=backend, tools=tools, notes=notes)
