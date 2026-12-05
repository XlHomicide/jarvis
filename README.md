# JARVIS

A personal AI system for Kali Linux: one core, three ways in.

| Interface | What it is |
|---|---|
| **Background core** | `jarvis-core.service` (systemd user unit). FastAPI + SQLite on `127.0.0.1:8777`: agents, scheduler, voice, approvals, evolution engine. Runs with or without any window open. |
| **Desktop app** | Electron shell (`desktop/`) with tray, global shortcut `Ctrl+Alt+J` (talk), close-to-tray, native notifications, microphone access. Authenticates automatically with a local-only desktop token. |
| **Web app** | The same UI served by the core, mobile-responsive and installable as a PWA on iPhone. Remote access needs password login, HTTPS (Tailscale) and goes through the approval system. |

All three share one backend, database, memory, agents and configuration.

**AI:** OpenAI only (chat + function calling, code generation, research). **Voice:** Fish Audio TTS (free `s2.1-pro-free` model) with OpenAI transcription fallback. **Phone:** Twilio (optional).

## Install

```bash
git clone git@github.com:XlHomicide/jarvis.git ~/Desktop/JARVIS   # or wherever you like
cd ~/Desktop/JARVIS
scripts/install.sh            # venv, deps, config, DB, desktop app, launcher, systemd service
sudo loginctl enable-linger "$USER"   # optional: start at boot before login
```

Put keys in `~/.config/jarvis-core/jarvis.env` (mode 0600, never in the repo) or enter them in **Settings → API keys** (encrypted in the database). See `.env.example`.

## Everyday commands

```bash
scripts/jarvisctl status|start|stop|restart|logs|diagnostics|update|test|e2e|open
scripts/update.sh --check        # validated update pipeline with backup + rollback
scripts/diagnostics.sh           # full health report, works even when the core is down
```

## Features

* **Chat** with tool calling and long-term memory; the permission system (not the model) decides what needs approval.
* **Voice**: wake word, continuous conversation, barge-in, device selection.
* **Computer control**: apps, terminal, processes, services, Docker, screenshots, package installs (approval).
* **Files**: browse/search/read documents, organise, duplicates, cleanup recommendations, recycle bin with undo.
* **Diagnostics** with one-click fixes and re-check. **Monitoring** with threshold alerts.
* **Personal**: tasks, reminders (notify/speak/call), notes, calendar (ICS), morning briefing and evening summary from real data, read-only email summaries.
* **Seven agents**: system, files, research, developer, personal, market (never trades) and evolution, plus agents JARVIS builds itself.
* **Evolution Engine**: capability registry, evidence-based self-analysis, roadmap, self-development on isolated branches, Agent Factory, extension system and marketplace, self-repair, autonomy modes, update channels, sandboxed testing. See [docs/EVOLUTION_ENGINE.md](docs/EVOLUTION_ENGINE.md).
* **Security**: Argon2 + JWT, lockout, encrypted secrets, risk policy, approvals (desktop-only for privileged actions), audit log. See [docs/SECURITY.md](docs/SECURITY.md).

## Layout

```
backend/      FastAPI app (api/), services, integrations, entry point
core/         config, events, intelligence (OpenAI), orchestration, computer control, monitoring, scheduler
agents/       agent tool modules        evolution/   evolution engine (+ sdk/ for extensions)
extensions/   trusted extension library  security/   auth, secrets, policy
database/     SQLite + migrations        memory/ voice/ diagnostics/ updater/
web/frontend/ SPA + PWA                  desktop/    Electron app
systemd/ scripts/ tests/ docs/
```

## Documentation

[Evolution Engine](docs/EVOLUTION_ENGINE.md) · [Agent Factory](docs/AGENT_FACTORY.md) · [Extensions](docs/EXTENSION_SYSTEM.md) ·
[Self-update](docs/SELF_UPDATE.md) · [Self-repair](docs/SELF_REPAIR.md) · [Autonomy modes](docs/AUTONOMY_MODES.md) ·
[Security](docs/SECURITY.md) · [Remote access (iPhone)](docs/REMOTE_ACCESS.md) · [Test results](docs/TEST_RESULTS.md) ·
[Development history](docs/DEVELOPMENT_HISTORY.md) · [Development log](docs/DEVELOPMENT_LOG.md) · [Changelog](CHANGELOG.md)
