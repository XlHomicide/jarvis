# JARVIS — Personal AI Operating System

JARVIS is a voice- and chat-driven AI assistant that **operates your Kali Linux (XFCE) laptop**: it launches and
controls applications and windows, runs safety-checked terminal commands, monitors the system, manages your Discord
bots, understands and edits your code projects, cleans up storage (with your approval), remembers useful context
between sessions, and can be reached securely from your iPhone.

OpenAI is the intelligence provider (Responses API, configurable model). Every action passes through a central
permission system — low-risk actions just happen, medium-risk actions ask (configurable), high-risk actions always ask,
catastrophic ones are blocked — and there is an emergency stop.

```
┌──────────────┐  WebSocket/REST   ┌──────────────────────────── backend (Python, FastAPI) ───────────────────────────┐
│  HUD (web)   │◀────────────────▶│ Orchestrator ─▶ 11 agents ─▶ Tool registry ─▶ PermissionManager ─▶ services       │
│ laptop/iPhone│   token auth     │   OpenAI provider · task engine · memory (SQLite FTS) · voice · monitor · plugins │
└──────────────┘                   └────────────────────────────────────────────────────────────────────────────────────┘
```

## Quick start (on the laptop, as your normal user)

```bash
git clone https://github.com/XlHomicide/jarvis.git ~/jarvis && cd ~/jarvis
./scripts/install.sh            # inspects the machine, creates .venv, desktop shortcut (add --voice --autostart --hotkey)
jarvis set-key                   # stores your OpenAI API key encrypted (or: jarvis import-env ~/JARVIS-OS-V.2-main)
jarvis launch                    # starts JARVIS and opens the HUD (same as the desktop icon)
```

Run `jarvis doctor` any time for a full environment report (desktop session, audio, storage, ports, other JARVIS
installs — never prints secrets).

## What it can do

| Area | Highlights |
|---|---|
| Conversation | Streaming chat, multi-turn context with summarisation, persistent memory, voice in/out |
| Laptop control | Launch/close/restart apps by natural name ("discord", "terminal", "vs code") with window verification; focus/min/max/move/close windows; mouse & keyboard; screenshots; vision ("what's on my screen?"); AT-SPI accessibility |
| Terminal | Safety-analysed shell commands, per-task working directory, timeouts, cancellation, sudo never prompts in the background |
| Monitoring | CPU/RAM/swap/temps/disks/network/processes, systemd, Docker, USB + Kali persistence, slowness diagnosis, alerts, storage growth |
| Agents | Main, Planning, Desktop, Terminal, Development, Files, Monitoring, Memory, Security, Research, Self-improvement — real, separately-prompted workers with their own tools and risk ceilings |
| Tasks | Plans complex goals, runs independent steps in parallel, retries with self-correction, live task monitor, cancellation, de-duplication |
| Developer mode | Whole-project indexing, code search, duplicate Discord-command detection, dependency/venv analysis, syntax + static checks, edits with automatic backups, tests, git checkpoints, changelogs |
| Bots | Discovers your bot projects/units, start/stop/restart with verification, live logs, crash + crash-loop detection, auto-restart, log diagnosis (401 token, DB lock, missing module…) |
| Storage | Directory sizes, large/duplicate files, duplicate project versions (e.g. several JARVIS folders), cleanup proposals — nothing deleted without approval, Trash by default, verified free-space change |
| Remote | Device pairing with single-use codes, scoped revocable tokens, rate limiting, audit log; iPhone-installable PWA; designed for Tailscale |
| Self-improvement | Reviews its own code, proposes diffs, applies with backup → tests → automatic rollback; `jarvis rollback` |
| Integrations | Plugin system with declared permissions: Spotify/MPRIS, browser, ntfy phone push, Discord alerts, GitHub |

## Documentation

* [docs/GUIDE.md](docs/GUIDE.md) — installation, launching, desktop shortcut, voice setup, laptop control, iPhone/remote access, backup & recovery
* [docs/SECURITY.md](docs/SECURITY.md) — permission model, risk levels, what is never allowed, privileged helpers
* [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — modules, data flow, extension points
* [docs/IMPLEMENTATION_REPORT.md](docs/IMPLEMENTATION_REPORT.md) — what was built, verification results, known limitations

## Development

```bash
.venv/bin/pip install -r requirements-dev.txt
PYTHONPATH=backend .venv/bin/python -m pytest backend/tests                       # unit + integration
JARVIS_RUN_DESKTOP=1 PYTHONPATH=backend .venv/bin/python -m pytest backend/tests/test_desktop.py   # needs Xvfb + xfwm4
JARVIS_RUN_E2E=1 PYTHONPATH=backend .venv/bin/python -m pytest backend/tests/test_e2e.py           # needs Node + Playwright
```
