"""JARVIS applications and on-demand navigation – the documented interface between the assistant and its side apps.

Every JARVIS application is one entry in ``APPS``: an id, the page (route) that shows it, a display name, the phrases
people use for it, and what it does. The same registry drives:

* the summoned navigation panel (GET /api/ui/apps – there is no permanently visible sidebar);
* plain voice / text commands, answered instantly without an AI round-trip (``parse`` / ``handle``):
  "open the sidebar", "hide navigation", "open File Commander", "pull up System Monitor", "close this application",
  "return to main assistant";
* the AI tools ``open_jarvis_app`` / ``close_jarvis_app`` / ``jarvis_navigation`` for mixed requests
  ("open System Monitor and tell me why my computer is slow");
* the live context the AI sees: which application is open on each device (``set_open`` / ``open_apps``).

Navigation is delivered as a ``ui.command`` event tagged with the requesting device kind ("desktop" or "remote"), so a
command spoken on the iPhone moves the iPhone's screen, not the desktop's. Opening an application never grants any
permission: every action inside it still goes through the central registry and its approvals.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field, replace as _replace

from core.events import bus


@dataclass(frozen=True)
class App:
    id: str
    route: str
    name: str
    icon: str
    aliases: tuple[str, ...] = ()
    description: str = ""
    group: str = "Applications"
    desktop_only: bool = False
    nav: bool = True                 # listed in the navigation drawer (False = reachable by voice/text only)
    hub: int | None = None           # position on the circular hub (clockwise from the top); None = not on the hub
    hub_label: str = ""              # short label on the hub (defaults to the name)
    district: str = ""               # JARVIS City district the building stands in (see DISTRICTS)
    words: tuple[str, ...] = field(default=(), compare=False)


APPS: list[App] = [
    App("hub", "hub", "Command Hub", "◎", ("hub", "command hub", "circular menu", "radial menu", "main menu", "navigation hub"),
        "Circular navigation around the JARVIS core: every application one tap away.", "JARVIS"),
    App("voice", "speech", "Voice Centre", "♪", ("voice centre", "voice", "voice settings", "speech", "text to speech", "tts", "microphone"),
        "Voice engine status, voice selection, speed, volume and a live speech test.", "JARVIS"),
    App("terminal", "terminal", "Kali Terminal", "›_", ("terminal", "kali terminal", "shell", "console", "command line", "bash"),
        "Real terminal sessions on this Kali machine (desktop only).", "Applications", True),
    App("vpn", "vpn", "VPN Centre", "⛨", ("vpn centre", "vpn manager", "vpn", "vpn manager", "wireguard", "openvpn", "my vpn", "connect vpn"),
        "Connect, disconnect and verify your VPN through NetworkManager.", "Applications"),
    App("trading", "trading", "NEXUS EXCHANGE – Trading Centre", "↗", ("nexus exchange", "nexus", "trading centre", "trading", "trading centre", "trading center", "paper trading", "broker", "portfolio"),
        "Paper trading with virtual money, and real broker accounts kept strictly separate.", "Applications"),
    App("discord", "discord", "Discord Bot Factory", "✎", ("discord bot factory", "bot factory", "discord bot creator", "discord", "discord bot", "discord bot creator", "bot creator", "make a bot"),
        "Generate, edit, run and export Discord bots in Python or JavaScript.", "Applications"),
    App("city", "city", "JARVIS City", "⌂", ("jarvis city", "city", "the city", "main dashboard", "main city", "home city"),
        "The main dashboard: a 3D city where every building is one JARVIS application. Click a building to enter it.", "JARVIS"),
    App("headquarters", "headquarters", "JARVIS Headquarters", "⌂", ("jarvis headquarters", "headquarters", "hq", "agent city", "system city",
        "living city", "system overview", "overview of jarvis"),
        "System overview: health, active agents, running modules, current tasks, recent activity – every building shows real live state.", "JARVIS"),
    App("tor", "tor", "Tor Centre", "◍", ("tor", "tor centre", "tor center", "tor network", "onion", "tor proxy", "tor status"),
        "Tor: installation check, start/stop, bootstrap progress, circuit and exit information, configuration and diagnostics.", "Applications"),
    App("assistant", "command", "AI Assistant", "◎", ("assistant", "main assistant", "command centre", "command center",
        "home", "main screen", "home screen", "jarvis"), "The main JARVIS assistant screen.", "JARVIS"),
    App("dashboard", "dashboard", "Dashboard", "◉", ("dashboard", "overview"), "Status overview.", "JARVIS"),
    App("chat", "chat", "Chat History", "✦", ("chat", "conversations", "chat history"), "Conversations with JARVIS.", "JARVIS"),
    App("approvals", "approvals", "Approvals", "⚑", ("approvals", "approval queue", "pending approvals", "requests"),
        "Pending and past approval requests.", "JARVIS"),
    App("system", "system", "System Monitor", "⌁", ("system control centre", "system control center", "system control",
        "system monitor", "system centre", "system center", "system", "processes", "task manager", "performance",
        "system performance"), "Processes, applications, Docker, commands and background jobs.", "Applications"),
    App("devstudio", "devstudio", "Developer Studio", "⌨", ("developer studio", "dev studio", "code editor", "editor", "ide",
        "developer", "my code", "code"), "Code editor, project files, git, run tasks and AI help.", "Applications"),
    App("security", "security", "Security Centre", "⛨", ("security centre", "security center", "security", "security check",
        "audit log", "security events"), "Exposure, logins, sudo, firewall, updates, audit log and approved fixes.", "Applications"),
    App("media", "media", "Media Studio", "♫", ("media studio", "media", "my media", "media library", "my photos", "my pictures",
        "my videos", "my music", "screenshots", "voice recorder"), "Media library, transcription, video summaries, speech, images, audio tools and conversion.", "Applications"),
    App("mobile", "mobile", "Mobile Command Centre", "▯", ("mobile command centre", "mobile command center", "mobile centre",
        "mobile center", "mobile", "my phone", "my iphone", "iphone", "phone pairing", "pair my phone", "paired devices",
        "signed in devices", "remote devices"), "iPhone pairing, notifications, approvals with Face ID, connection and remote tasks.",
        "Applications"),
    App("automation", "automation", "Automation Studio", "⟲", ("automation studio", "automations", "my automations", "automation",
        "workflows"), "When-this-then-that rules: schedules, thresholds, new files → JARVIS actions.", "Applications"),
    App("database", "database", "Database Manager", "⛁", ("database manager", "databases", "database", "my databases", "sqlite",
        "db manager"), "Browse and query SQLite databases; approved, backed-up changes.", "Applications"),
    App("network", "network", "Network Operations Centre", "⇄", ("network operations centre", "network operations center", "network command centre", "network command center", "network centre",
        "network center", "network", "my network", "network monitor", "wifi", "wi-fi", "tailscale", "network devices",
        "connections", "open ports"), "Interfaces, Wi-Fi, connections, open ports, LAN devices, Tailscale and diagnostics.", "Applications"),
    App("files", "files", "File Commander", "▤", ("file commander", "files", "file manager", "my files", "file browser"),
        "Two-panel file manager: previews, archives, search, properties, organise, undo.", "Applications"),
    App("downloads", "downloads", "Downloads Centre", "⇩", ("downloads centre", "downloads", "download manager", "my downloads", "downloads panel"),
        "Download files with live progress: speed, ETA, pause/resume, cancel, retry, checksum verification.", "Applications"),
    App("ai-models", "settings", "AI Model Manager", "✧", ("ai model manager", "ai models", "my ai models", "models",
        "model manager", "ai settings", "ai providers"), "AI providers, models, Auto routing, usage, cost and budget.", "Applications"),
    App("diagnostics", "diagnostics", "Diagnostics", "✚", ("diagnostics", "health check", "system diagnostics"),
        "System and JARVIS health checks with fixes.", "Applications"),
    App("perfmon", "perfmon", "Performance Monitor", "⏱", ("performance monitor", "performance", "perf monitor",
        "latency", "speed", "how fast", "benchmarks"),
        "Real measurements: startup time, tab-switch time, chat time-to-first-token, voice time-to-first-audio and system load.",
        "Applications"),
    App("modules", "modules", "Modules", "▣", ("modules", "integrations", "module manager"),
        "Optional modules: install, configure, health.", "Applications"),
    App("sideapps", "sideapps", "PS4 Tools", "▥", ("side applications", "side apps", "ps4 tools", "bo2 injector",
        "arise", "arise rtm", "black ops injector", "rtm", "rtm tool", "my rtm", "enkish rtm", "gta rtm"), "Your own PS4 tools – the Black Ops 2 Injector and the ENKISH GTA RTM application – launched and supervised by JARVIS.", "Applications"),
    App("evolution", "evolution", "Self-Development Centre", "⧉", ("self-development centre", "self development centre", "evolution", "evolution centre", "evolution center",
        "self development", "upgrades"), "Self-development tasks, extensions and history.", "Applications"),
    App("agents", "agents", "Agent Headquarters", "⬡", ("agent headquarters", "agents", "ai agents", "agent list"), "JARVIS's specialist agents and tools.", "Applications"),
    App("cyber", "cyber", "Cybersecurity", "⚔", ("cybersecurity", "cyber", "security testing", "hexstrike", "cyber centre",
        "cyber center", "pentest", "penetration testing", "security assessment", "vulnerability scan", "vulnerability scanner"),
        "Authorized security testing: HexStrike service, tools, target scope, assessments, findings and reports.", "Applications"),
    App("osint", "osint", "OSINT Centre", "⌖", ("osint", "osint centre", "osint center", "open source intelligence",
        "username search", "username lookup", "domain intelligence", "investigation", "investigations", "recon",
        "reconnaissance"),
        "Lawful open-source intelligence: username and domain/infrastructure research, investigation cases, evidence and reports.", "Applications"),
    App("github", "github", "GitHub Manager", "⑂", ("github", "github manager", "repository manager", "repo manager",
        "repositories", "github repos", "find a tool", "search github", "assess repo", "repository assessment"),
        "Discover, inspect and assess open-source GitHub repositories (activity, licence, dependencies, security, compatibility) before integration.", "Applications"),
    App("registry", "registry", "Tool Registry", "⊞", ("tool registry", "tools registry", "tool intelligence",
        "capabilities", "all tools", "what tools", "what can you do", "tool catalogue", "tool catalog"),
        "Every capability JARVIS can draw on: AI tools, integrated modules and installed tool binaries, with status, permissions and versions.", "Applications"),
    App("devices", "devices", "Devices", "⎋", ("devices", "device pairing", "pair a device", "run on device",
        "universal command execution", "cross-device execution"),
        "Pair devices you own and run shell or Python jobs on them – OS-detected, owner-approved to pair, then logged every time.", "Applications"),
    App("forensics", "forensics", "Digital Forensics", "⌗", ("digital forensics", "forensics", "forensic", "file analysis",
        "file metadata", "hash file", "file hash", "integrity check", "evidence", "chain of custody"),
        "Read-only file examination: hashes, type, metadata, strings, signature scan, integrity baselines, evidence cases and reports.", "Applications"),
    App("threat", "threat", "Threat Intelligence", "☣", ("threat intelligence", "threat intel", "ioc", "iocs",
        "indicators of compromise", "cve lookup", "reputation", "yara", "sigma", "detection rules", "malware intelligence"),
        "IOC extraction, CVE lookup, indicator reputation and YARA/Sigma rule management. A match is a signal, not proof.", "Applications"),
    App("aidev", "aidev", "AI Development", "⌬", ("ai development", "ai development centre", "ai development center",
        "dev centre", "development centre", "project analysis", "analyse project", "code intelligence"),
        "Project analysis plus JARVIS's development capability: Developer tools, multi-agent orchestration, repository manager, local models and build history.", "Applications"),
    App("research", "research", "Research Centre", "❖", ("research centre", "research center", "research",
        "data intelligence", "csv analysis", "analyse csv", "text analysis", "pdf extract", "research report",
        "knowledge"),
        "Organise research into projects with sourced findings and reports, plus CSV/text/PDF data-intelligence tools.", "Applications"),
    App("operations", "operations", "Operations Centre", "◫", ("operations centre", "operations center", "operations", "live operations", "running tasks", "task manager of jarvis", "execution history"),
        "Live tasks, active processes, pending, completed and failed operations, history and logs – with stop/pause/resume where the system supports it.", "Applications"),
    App("agentnet", "agentnet", "AI Agent Network", "⬢", ("agent network", "ai agent network", "specialist agents", "delegate task", "delegate to agents", "agent tasks"),
        "Main, Coding, Research, Cybersecurity, System Administration and Automation agents working through one shared task system.", "Applications"),
    App("intel", "intel", "Intelligence & Memory", "◈", ("intelligence and memory", "intelligence centre", "intelligence center", "project memory", "my projects", "project decisions", "unfinished work"),
        "Project-aware persistent memory: projects, decisions, previous instructions, unfinished work and context retrieval.", "Applications"),
    App("remote", "remote", "Remote Command Centre", "⇆", ("remote command centre", "remote command center", "remote commands", "remote control", "laptop status", "tailnet devices"),
        "Your laptop from your other devices over Tailscale: device status, live metrics, application status and remote commands.", "Applications"),
    App("tasks", "tasks", "Tasks & Notes", "☑", ("tasks", "notes", "to do", "todo", "to-do list"), "Your tasks and notes.", "Personal"),
    App("calendar", "calendar", "Calendar", "▦", ("calendar", "my calendar", "schedule"), "Your calendar.", "Personal"),
    App("briefing", "briefing", "Briefing", "☀", ("briefing", "daily briefing", "morning briefing"), "Daily briefing.", "Personal"),
    App("memory", "memory", "Memory", "◈", ("memory", "memories", "what you remember"), "What JARVIS remembers.", "Personal"),
    App("market", "market", "Markets & News", "↗", ("markets", "market", "news", "markets and news", "stocks", "crypto"),
        "Prices, watchlist and headlines.", "Personal"),
    App("calls", "calls", "Calls", "☏", ("calls", "phone calls", "call log"), "Phone calls.", "Personal"),
    App("notifications", "notifications", "Notifications", "◔", ("notifications", "alerts"), "Notifications.", "JARVIS"),
    App("updates", "updates", "Self-Upgrade Centre", "⟳", ("self-upgrade centre", "self upgrade centre", "updates", "update centre", "update center"), "JARVIS updates and rollback.", "JARVIS"),
    App("settings", "settings", "Settings", "⚙", ("settings", "preferences", "configuration"), "Settings.", "JARVIS"),
]
# ---- JARVIS City districts: id -> (display name, [app ids]). The 3D city and the voice layer read this; nothing else defines it.
DISTRICTS: dict[str, tuple[str, list[str]]] = {
    "central": ("Central District", ["headquarters", "assistant", "hub", "voice", "agents", "operations", "agentnet", "intel", "dashboard", "approvals", "notifications", "chat", "settings"]),
    "development": ("Development District", ["evolution", "updates", "modules", "downloads", "terminal", "system", "devstudio", "aidev", "files", "database",
                                             "automation", "diagnostics", "perfmon", "registry", "devices"]),
    "network": ("Network District", ["vpn", "tor", "network", "remote", "mobile"]),
    "security": ("Security & Intelligence District", ["security", "cyber", "osint", "forensics", "threat", "github", "research"]),
    "entertainment": ("Entertainment District", ["media", "sideapps"]),
    "business": ("Business District", ["trading", "discord", "market"]),
    "personal": ("Personal District", ["tasks", "calendar", "briefing", "memory", "calls"]),
}
_DISTRICT_OF = {aid: d for d, (_, ids) in DISTRICTS.items() for aid in ids}

# ---- the ONE navigation configuration --------------------------------------------------------------------------------
# HUB: circular main dashboard, clockwise from the top: id -> (hub label). Order here IS the order on screen.
HUB_ORDER = [("dashboard", "Dashboard"), ("assistant", "AI Assistant"), ("voice", "Voice Centre"), ("terminal", "Kali Terminal"),
             ("city", "JARVIS City"), ("agents", "Agent HQ"), ("modules", "Modules"), ("downloads", "Downloads"),
             ("vpn", "VPN Centre"), ("trading", "NEXUS Exchange"), ("discord", "Discord Bot Factory"),
             ("sideapps", "PS4 Tools"), ("settings", "Settings"), ("system", "System Monitor")]
# reachable by voice/text but not shown as a second menu entry (same page as another item)
NAV_HIDDEN = {"ai-models"}
_hub = {aid: (i, label) for i, (aid, label) in enumerate(HUB_ORDER)}
APPS[:] = [_replace(a, nav=a.id not in NAV_HIDDEN, hub=_hub[a.id][0] if a.id in _hub else None,
                                              hub_label=_hub[a.id][1] if a.id in _hub else "", district=_DISTRICT_OF.get(a.id, "")) for a in APPS]
BY_ID = {a.id: a for a in APPS}
# every page that is a building must belong to exactly one district ("city" itself is the dashboard, "ai-models" is an alias of Settings)
NOT_BUILDINGS = {"city", "ai-models"}

# Applications from the side-application brief that are not built yet: named honestly instead of opening a mock-up.
PLANNED: dict[str, str] = {}

_open: dict[str, tuple[str, float]] = {}       # device kind -> (app id, since)
_lock = threading.Lock()


def _norm(t: str) -> str:
    t = t.lower().strip()
    t = re.sub(r"[^\w\s&'-]", " ", t)
    t = re.sub(r"^(hey |ok |okay )?jarvis\b", " ", t)
    t = re.sub(r"\b(please|can you|could you|would you|for me|now|the|my|up)\b", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def find(name: str) -> App | None:
    """The application a name refers to: exact name/alias first, then the longest alias contained in the text."""
    n = _norm(name)
    if not n:
        return None
    for a in APPS:
        if n == a.id or n == _norm(a.name) or n in (_norm(x) for x in a.aliases):
            return a
    if planned(name):                         # "mobile command centre" must not open a screen whose alias it contains
        return None
    best = None
    for a in APPS:
        for al in (a.name, *a.aliases):
            k = _norm(al)
            if k and re.search(rf"\b{re.escape(k)}\b", n) and (best is None or len(k) > best[0]):
                best = (len(k), a)
    return best[1] if best else None


def planned(name: str) -> str | None:
    n = _norm(name)
    return next((v for k, v in sorted(PLANNED.items(), key=lambda kv: -len(kv[0])) if re.search(rf"\b{re.escape(k)}\b", n)), None)


OPEN_VERBS = r"(open|pull|show|launch|start|bring|go to|switch to|take me to|display|view)"
_NAV = r"(sidebar|side bar|navigation|nav|menu|app menu|application menu|apps menu|applications)"


def parse(text: str) -> dict | None:
    """A whole-utterance navigation command, or None (anything else goes to the AI)."""
    n = _norm(text)
    if not n or len(n) > 80:
        return None
    if re.fullmatch(rf"{OPEN_VERBS}( me)? {_NAV}|{_NAV}( please)?", n):
        return {"action": "sidebar", "visible": True}
    if re.fullmatch(rf"(hide|close|dismiss|collapse|put away) {_NAV}", n):
        return {"action": "sidebar", "visible": False}
    if re.fullmatch(r"(return|go back|back|go home|get back) to (main )?(assistant|jarvis|home|main screen|command centre|command center)"
                    r"|(main )?assistant|go home|home screen|main screen", n):
        return {"action": "open", "app": "assistant"}
    if re.fullmatch(r"(close|exit|quit|dismiss|leave)( this| current| that)? (application|app|window|page|screen|program)|close (this|it|that)", n):
        return {"action": "close"}
    m = re.fullmatch(rf"{OPEN_VERBS}( me)? (.+)", n)
    if m:
        # the whole target must be an application name ("files in Downloads" is a question for the AI, not navigation)
        target = re.sub(r"\s+(app|application|window|page|screen|panel|centre|center)$", "", m.group(m.lastindex)).strip()
        for a in APPS:
            names = {_norm(x) for x in (a.name, a.id, *a.aliases)}
            if target in names or re.sub(r"\s+(app|application)$", "", m.group(m.lastindex)) in names:
                return {"action": "open", "app": a.id}
        full = m.group(m.lastindex).strip()
        for k, v in PLANNED.items():
            if k in (target, full) or _norm(v) in (target, full):
                return {"action": "planned", "name": v}
    return None


def navigate(action: dict, client: str) -> str:
    """Send the navigation to the requesting device kind and return what JARVIS says."""
    kind = "desktop" if client == "desktop" else "remote"
    if action["action"] == "sidebar":      # there is no sidebar any more: navigation IS the city
        if action["visible"]:
            bus.publish("ui.command", {"client": kind, "action": "open", "app": "city", "route": BY_ID["city"].route})
            return "Opening JARVIS City – every application is a building."
        return "There is no sidebar any more; JARVIS City is the navigation."
    if action["action"] == "close":
        cur = current(kind)
        bus.publish("ui.command", {"client": kind, "action": "open", "app": "assistant", "route": BY_ID["assistant"].route})
        name = BY_ID[cur].name if cur and cur in BY_ID and cur != "assistant" else None
        return f"Closed {name}. Back to the main assistant." if name else "You're on the main assistant."
    if action["action"] == "planned":
        return (f"{action['name']} isn't built yet – it's planned in the next stages of the side-application work, so "
                f"there is nothing real to open.")
    app = BY_ID[action["app"]]
    if app.desktop_only and kind != "desktop":
        return f"{app.name} only opens on the desktop."
    bus.publish("ui.command", {"client": kind, "action": "open", "app": app.id, "route": app.route})
    return "Back to the main assistant." if app.id == "assistant" else f"Opening {app.name}."


def handle(text: str, client: str) -> str | None:
    action = parse(text)
    return navigate(action, client) if action else None


def set_open(client: str, route: str) -> str | None:
    kind = "desktop" if client == "desktop" else "remote"
    app = next((a for a in APPS if a.route == route and a.id != "ai-models"), None)
    with _lock:
        _open[kind] = (app.id if app else route, time.time())
    return app.id if app else None


def current(kind: str) -> str | None:
    with _lock:
        v = _open.get(kind)
    return v[0] if v else None


def open_apps() -> str:
    """One line for the AI's live context."""
    with _lock:
        items = dict(_open)
    if not items:
        return ""
    parts = [f"{'desktop' if k == 'desktop' else 'iPhone/remote'}: {BY_ID[v[0]].name if v[0] in BY_ID else v[0]}" for k, v in items.items()]
    return "Open JARVIS application – " + "; ".join(parts)


def listing(client: str) -> list[dict]:
    """The navigation configuration as served to the web app (drawer + circular hub). One entry per page."""
    kind = "desktop" if client == "desktop" else "remote"
    return [{"id": a.id, "route": a.route, "name": a.name, "icon": a.icon, "group": a.group, "description": a.description,
             "nav": a.nav, "hub": a.hub, "hub_label": a.hub_label or a.name, "desktop_only": a.desktop_only,
             "district": a.district, "district_name": DISTRICTS[a.district][0] if a.district in DISTRICTS else "", "building": a.id not in NOT_BUILDINGS}
            for a in APPS if not (a.desktop_only and kind != "desktop")]
