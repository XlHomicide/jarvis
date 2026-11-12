"""Installed application discovery (.desktop entries) and natural-name resolution."""

from __future__ import annotations

import configparser
import difflib
import os
import re
import shlex
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

APP_DIRS = [
    "~/.local/share/applications",
    "/usr/local/share/applications",
    "/usr/share/applications",
    "/var/lib/flatpak/exports/share/applications",
    "~/.local/share/flatpak/exports/share/applications",
    "/var/lib/snapd/desktop/applications",
    "/usr/share/kali-menu/applications",
]

# Built-in natural-language roles -> ordered candidate commands.
ROLE_CANDIDATES: dict[str, list[list[str]]] = {
    "terminal": [["exo-open", "--launch", "TerminalEmulator"], ["x-terminal-emulator"], ["qterminal"],
                 ["xfce4-terminal"], ["gnome-terminal"], ["konsole"], ["kitty"], ["alacritty"], ["terminator"],
                 ["xterm"]],
    "file manager": [["exo-open", "--launch", "FileManager"], ["thunar"], ["nautilus"], ["pcmanfm"], ["dolphin"],
                     ["nemo"], ["caja"]],
    "browser": [["exo-open", "--launch", "WebBrowser"], ["x-www-browser"], ["firefox-esr"], ["firefox"],
                ["google-chrome"], ["chromium"], ["brave-browser"]],
    "text editor": [["mousepad"], ["gedit"], ["gnome-text-editor"], ["kate"], ["featherpad"], ["code"], ["xed"]],
    "mail": [["exo-open", "--launch", "MailReader"], ["thunderbird"]],
}

ALIASES: dict[str, str] = {
    "terminal": "terminal", "term": "terminal", "console": "terminal", "shell": "terminal",
    "command line": "terminal", "command prompt": "terminal",
    "file manager": "file manager", "files": "file manager", "file explorer": "file manager",
    "explorer": "file manager", "thunar": "file manager",
    "browser": "browser", "web browser": "browser", "internet": "browser",
    "text editor": "text editor", "editor": "text editor", "notepad": "text editor",
    "email": "mail", "mail": "mail",
}

# Brand names -> executable / desktop-id hints (first match wins).
BRANDS: dict[str, list[str]] = {
    "chrome": ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"],
    "google chrome": ["google-chrome", "google-chrome-stable"],
    "chromium": ["chromium", "chromium-browser"],
    "firefox": ["firefox-esr", "firefox"],
    "discord": ["discord", "Discord", "com.discordapp.Discord", "vesktop", "webcord"],
    "spotify": ["spotify", "com.spotify.Client"],
    "vs code": ["code", "code-oss", "codium", "com.visualstudio.code"],
    "vscode": ["code", "code-oss", "codium", "com.visualstudio.code"],
    "visual studio code": ["code", "code-oss", "codium"],
    "code": ["code", "code-oss", "codium"],
    "burp": ["burpsuite", "burpsuite-community"],
    "burp suite": ["burpsuite"],
    "wireshark": ["wireshark"],
    "metasploit": ["msfconsole"],
    "obs": ["obs", "com.obsproject.Studio"],
    "steam": ["steam", "com.valvesoftware.Steam"],
    "telegram": ["telegram-desktop", "org.telegram.desktop"],
    "slack": ["slack", "com.slack.Slack"],
    "vlc": ["vlc"],
    "gimp": ["gimp"],
    "libreoffice": ["libreoffice"],
    "settings": ["xfce4-settings-manager"],
    "task manager": ["xfce4-taskmanager"],
    "calculator": ["galculator", "gnome-calculator", "qalculate-gtk"],
    "pycharm": ["pycharm", "pycharm-community", "charm"],
}


@dataclass
class DesktopApp:
    id: str
    name: str
    exec: str
    path: str
    generic_name: str = ""
    comment: str = ""
    icon: str = ""
    categories: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    terminal: bool = False
    startup_wm_class: str = ""

    @property
    def executable(self) -> str:
        try:
            parts = shlex.split(self.exec)
        except ValueError:
            parts = self.exec.split()
        parts = [p for p in parts if p != "env" and not re.fullmatch(r"[A-Za-z_]+=.*", p)]
        return os.path.basename(parts[0]) if parts else ""

    def argv(self, files: list[str] | None = None) -> list[str]:
        try:
            parts = shlex.split(self.exec)
        except ValueError:
            parts = self.exec.split()
        out: list[str] = []
        files = files or []
        inserted = False
        for p in parts:
            if p in ("%f", "%u") and files:
                out.append(files[0])
                inserted = True
            elif p in ("%F", "%U") and files:
                out.extend(files)
                inserted = True
            elif p == "%c":
                out.append(self.name)
            elif p == "%i":
                if self.icon:
                    out += ["--icon", self.icon]
            elif re.fullmatch(r"%[fFuUdDnNickvm]", p):
                continue
            else:
                out.append(p.replace("%%", "%"))
        if files and not inserted:
            out.extend(files)
        return out

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "generic_name": self.generic_name, "comment": self.comment,
                "exec": self.exec, "executable": self.executable, "icon": self.icon, "categories": self.categories,
                "terminal": self.terminal, "path": self.path}


def _parse_desktop(path: Path) -> DesktopApp | None:
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.optionxform = str  # type: ignore[assignment]
    try:
        cp.read(path, encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError, OSError):
        return None
    if "Desktop Entry" not in cp:
        return None
    e = cp["Desktop Entry"]
    if e.get("Type", "Application") != "Application":
        return None
    if e.get("NoDisplay", "false").lower() == "true" or e.get("Hidden", "false").lower() == "true":
        return None
    exec_ = e.get("Exec", "")
    if not exec_:
        return None
    try_exec = e.get("TryExec", "")
    if try_exec and not (shutil.which(try_exec) or os.path.exists(try_exec)):
        return None
    return DesktopApp(
        id=path.name[:-8] if path.name.endswith(".desktop") else path.name,
        name=e.get("Name", path.stem), exec=exec_, path=str(path), generic_name=e.get("GenericName", ""),
        comment=e.get("Comment", ""), icon=e.get("Icon", ""),
        categories=[c for c in e.get("Categories", "").split(";") if c],
        keywords=[k.lower() for k in e.get("Keywords", "").split(";") if k],
        terminal=e.get("Terminal", "false").lower() == "true", startup_wm_class=e.get("StartupWMClass", ""),
    )


def _norm(s: str) -> str:
    s = s.lower().strip()
    s = re.sub(r"^(the|my)\s+", "", s)
    s = re.sub(r"\s+(app|application|program)$", "", s)
    return re.sub(r"[^a-z0-9+ ]+", " ", s).strip()


class AppIndex:
    def __init__(self) -> None:
        self._apps: dict[str, DesktopApp] = {}
        self._stamp: tuple = ()
        self._loaded_at = 0.0

    def _dirs(self) -> list[Path]:
        dirs = [Path(os.path.expanduser(d)) for d in APP_DIRS]
        xdg = os.environ.get("XDG_DATA_DIRS", "")
        for d in xdg.split(":"):
            if d:
                dirs.append(Path(d) / "applications")
        seen, out = set(), []
        for d in dirs:
            if d not in seen and d.is_dir():
                seen.add(d)
                out.append(d)
        return out

    def refresh(self, force: bool = False) -> None:
        dirs = self._dirs()
        stamp = tuple((str(d), d.stat().st_mtime) for d in dirs)
        if not force and stamp == self._stamp and time.time() - self._loaded_at < 600:
            return
        apps: dict[str, DesktopApp] = {}
        for d in dirs:
            for f in sorted(d.rglob("*.desktop")):
                app = _parse_desktop(f)
                if app and app.id not in apps:
                    apps[app.id] = app
        self._apps = apps
        self._stamp = stamp
        self._loaded_at = time.time()

    def all(self) -> list[DesktopApp]:
        self.refresh()
        return sorted(self._apps.values(), key=lambda a: a.name.lower())

    def search(self, query: str, limit: int = 8) -> list[tuple[float, DesktopApp]]:
        self.refresh()
        q = _norm(query)
        if not q:
            return []
        scored: list[tuple[float, DesktopApp]] = []
        for app in self._apps.values():
            name = _norm(app.name)
            gen = _norm(app.generic_name)
            exe = app.executable.lower()
            ident = app.id.lower()
            score = 0.0
            if q in (name, exe, ident) or q == ident.split(".")[-1]:
                score = 1.0
            elif name.startswith(q) or exe.startswith(q):
                score = 0.9
            elif q in name.split() or q in app.keywords or q == gen:
                score = 0.8
            elif q in name or q in ident:
                score = 0.7
            elif q in gen or any(q in k for k in app.keywords):
                score = 0.55
            else:
                r = max(difflib.SequenceMatcher(None, q, name).ratio(), difflib.SequenceMatcher(None, q, exe).ratio())
                if r >= 0.78:
                    score = r * 0.7
            if score:
                scored.append((score, app))
        scored.sort(key=lambda x: (-x[0], len(x[1].name)))
        return scored[:limit]

    def find_by_hint(self, hint: str) -> DesktopApp | None:
        self.refresh()
        h = hint.lower()
        for app in self._apps.values():
            if app.id.lower() == h or app.executable.lower() == h or app.id.lower().endswith("." + h):
                return app
        return None


@dataclass
class Resolution:
    kind: str  # desktop | command | role
    label: str
    argv: list[str]
    app: DesktopApp | None = None
    candidates: list[str] = field(default_factory=list)
    match_names: list[str] = field(default_factory=list)  # for window/process matching


def resolve(query: str, index: AppIndex, overrides: dict[str, str]) -> Resolution | None:
    """Turn a natural-language application name into something launchable."""
    q = _norm(query)
    if not q:
        return None
    # user-defined aliases from settings win
    for alias, cmd in overrides.items():
        if _norm(alias) == q and cmd.strip():
            argv = shlex.split(cmd)
            return Resolution("command", alias, argv, match_names=[os.path.basename(argv[0]), alias])
    role = ALIASES.get(q)
    if role:
        for cand in ROLE_CANDIDATES.get(role, []):
            if shutil.which(cand[0]):
                names = [os.path.basename(cand[0])] if cand[0] != "exo-open" else []
                return Resolution("role", role, list(cand), match_names=names + [role])
    hints = BRANDS.get(q, [])
    for h in hints:
        app = index.find_by_hint(h)
        if app:
            return Resolution("desktop", app.name, app.argv(), app=app,
                              match_names=[app.executable, app.startup_wm_class or app.name, h])
        if shutil.which(h):
            return Resolution("command", h, [h], match_names=[h])
        if "." in h and shutil.which("flatpak") and Path(f"/var/lib/flatpak/app/{h}").exists():
            return Resolution("command", h, ["flatpak", "run", h], match_names=[h.split(".")[-1].lower(), h])
    results = index.search(q)
    if results and results[0][0] >= 0.55:
        app = results[0][1]
        return Resolution("desktop", app.name, app.argv(), app=app,
                          candidates=[a.name for _, a in results[1:5]],
                          match_names=[app.executable, app.startup_wm_class or app.name])
    exe = q.replace(" ", "-")
    if shutil.which(exe):
        return Resolution("command", exe, [exe], match_names=[exe])
    return None
