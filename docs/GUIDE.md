# JARVIS user guide

1. [Install](#1-install) · 2. [API configuration](#2-openai-api-configuration) · 3. [Launch & desktop shortcut](#3-launch-desktop-shortcut-autostart) ·
4. [Voice](#4-voice-setup) · 5. [Laptop control](#5-laptop-control) · 6. [Bots & projects](#6-bots-and-projects) ·
7. [Storage cleanup](#7-storage-cleanup) · 8. [iPhone / remote access](#8-iphone-and-remote-access) · 9. [Backup & recovery](#9-backup-recovery-and-rollback) ·
10. [Troubleshooting](#10-troubleshooting)

---

## 1. Install

Requirements: Kali Linux (or Debian/Ubuntu) with XFCE on **X11** (Kali's default), Python ≥ 3.11, ~150 MB free.

```bash
git clone https://github.com/XlHomicide/jarvis.git ~/jarvis
cd ~/jarvis
./scripts/install.sh
```

The installer:

* refuses to run as root (JARVIS runs as you; privileged actions are approved one at a time);
* prints an inspection: OS, desktop session, Python, free space, **other JARVIS folders it found (left untouched)**, port usage;
* offers to `apt install` recommended tools: `python3-venv python3-pyatspi xdotool wmctrl x11-utils libnotify-bin
  pulseaudio-utils alsa-utils espeak-ng imagemagick ripgrep playerctl unzip` (use `--no-apt` to skip);
* creates `~/jarvis/.venv` (≈50 MB, with system site-packages so `python3-pyatspi` is visible);
* installs `~/.local/bin/jarvis`, the menu entry and a **desktop shortcut**;
* creates the data directory `~/.local/share/jarvis` and the owner token.

Options: `--voice` (offline speech, ~50 MB), `--autostart` (start at login), `--hotkey` (Super+J = talk),
`--systemd` (user service instead of autostart), `--electron` (optional Electron window, ~200 MB — not needed),
`--yes` (non-interactive).

Put data on USB/persistence storage by exporting `JARVIS_HOME=/path` before installing/running.

## 2. OpenAI API configuration

JARVIS needs an OpenAI API key for its AI brain (without one it still works in **offline command mode** for direct
commands like "open terminal", "how much space do I have left", "check all my bots").

* `jarvis set-key` — hidden prompt, stored encrypted in `~/.local/share/jarvis/secrets/credentials.enc`, or
* HUD → Settings → AI → *OpenAI API key* → Save key → **Test connection**, or
* reuse the key from an old install: `jarvis import-env ~/JARVIS-OS-V.2-main` (shows variable *names* only, asks first,
  never modifies the old file).

Model: Settings → AI → *model* (default `gpt-5-mini`). Press **Fetch models** to list what your key can use.
Optional: a cheaper *fast model* for summaries/planning, a *vision model*, reasoning effort, temperature (ignored
automatically for models that don't support it), token budgets and per-agent overrides (Settings → Agents).
Token usage is shown under Settings → AI.

Environment overrides: `JARVIS_AI__MODEL=gpt-5 jarvis serve`. OpenAI-compatible local servers: set provider
`openai_compatible`, `base_url`, and api mode `chat`.

## 3. Launch, desktop shortcut, autostart

| Action | How |
|---|---|
| Start + open HUD | Desktop icon **JARVIS**, menu entry, or `jarvis launch` |
| Open the HUD again | `jarvis ui` (app-mode Chromium/Chrome window if installed, otherwise your browser) |
| Start in a terminal | `jarvis serve` (Ctrl+C to stop) |
| Status / stop | `jarvis status` · `jarvis stop` · HUD power button |
| Safe mode | `jarvis serve --recovery` (no plugins, voice or bot supervision) |

The HUD runs at `http://127.0.0.1:8770` and is protected by a token; the launcher passes it automatically.
Keyboard: `/` focuses the command bar. The red **STOP** button is the emergency stop; the **AUTO** switch disables all
automation (read-only mode).

## 4. Voice setup

1. Check audio: `jarvis doctor` (lists capture tools, sound server, cards) — or HUD → Settings → Voice → **Test microphone**
   (records 3 s and reports peak/average levels; diagnoses *muted*, *wrong device*, *too quiet*).
2. Pick the microphone in Settings → Voice (device list with mute state) — or leave default.
3. Engines (auto-selected, shown in Settings → Voice → *Engines on this laptop*):
   * **Wake word "Hey JARVIS"** — Vosk (offline; `./scripts/install.sh --voice`) or openWakeWord (`pip install openwakeword numpy`, best accuracy).
   * **Speech recognition** — Vosk (offline) or OpenAI transcription (`gpt-4o-mini-transcribe`).
   * **Speech** — OpenAI TTS (natural, configurable voice/instructions), Piper (offline neural; `pip install piper-tts` + a voice
     `.onnx` in `~/.local/share/jarvis/models`) or eSpeak NG (offline, robotic).
4. Settings → Voice → **Start listening** (or enable *voice → enabled*). Say **"Hey JARVIS, open my terminal."**

Features: continuous conversation (follow-up window without repeating the wake word), push-to-talk (hold the mic
button; click to toggle), barge-in (say "Hey JARVIS" while it speaks), adjustable speed/voice/sensitivity, spoken
alerts for errors, chimes. Hotkey: `./scripts/install.sh --hotkey` binds **Super+J** to `jarvis listen`.

Troubleshooting: if Test microphone says *silent*, unmute with `pactl set-source-mute @DEFAULT_SOURCE@ 0` or
pavucontrol → Input Devices; make sure PipeWire/PulseAudio is running (`systemctl --user status pipewire-pulse`).

## 5. Laptop control

Ask naturally — chat or voice:

* "Open Discord and my Omnix project." · "Open my Downloads folder." · "Open terminal." · "Close Spotify."
* "Switch to Firefox." · "Maximise the terminal." · "Take a screenshot." · "What's on my screen?"
* "Check why Chrome isn't starting." · "What's using all my storage?" · "Check if my Docker containers are running."
* "Restart Omnix." · "Install the missing dependency." · "Fix the problem and test it."

How it works: applications are discovered from `.desktop` files plus built-in roles (terminal → Kali's QTerminal/
xfce4-terminal…, file manager → Thunar…, browser…). JARVIS verifies a new window really appeared (or the process is
running) before saying an app is open, and focuses an existing window instead of opening duplicates. Window control
uses `wmctrl`/`xdotool`; precise GUI interaction uses AT-SPI accessibility (enable *Settings → Accessibility → Enable
assistive technologies* in XFCE). Wayland sessions are detected and reported — window management there is limited.

Add your own names in Settings → Desktop → *app aliases*, e.g. `{"burp": "burpsuite", "notes": "obsidian"}`.

Terminal commands are analysed before running (see [SECURITY.md](SECURITY.md)). Interactive programs (vim, top…) and
anything needing your sudo password are opened in a visible terminal window instead.

The **Command centre** view has a console (risk shown live as you type), running-command list with kill buttons and
an application launcher.

## 6. Bots and projects

**Bots:** Bots view → **Discover bots** scans your home folder (Settings → System → scan roots) for py-cord/discord.py/
nextcord projects, their venvs, `.env` files (key *names* only), systemd units and running processes → **Register**.
Each bot is controlled through its systemd unit, Docker container, or JARVIS' own supervisor (logs captured to
`~/.local/share/jarvis/logs/bots/`). Status is **verified from real processes** (plus optional health checks: HTTP URL,
port, log heartbeat). Crashes notify you; 4 crashes in 5 minutes suspends auto-restart (crash loop). **Diagnose**
recognises common failures (401/invalid token, privileged intents, `database is locked`, missing modules, rate limits…).

"JARVIS, fix my PSN bot" → the Development Agent inspects the project and logs, explains the cause, creates a git
checkpoint / backup, applies the approved edit, runs tests, restarts the bot if authorised and verifies it.

**Projects:** register directories (Projects view or "register ~/projects/omnix as Omnix"). JARVIS indexes files,
symbols and imports and can search, find duplicate commands, analyse dependencies against the venv, syntax-check,
lint (ruff/pyflakes if installed), run tests, make git checkpoints, generate changelogs and compare versions. Every
edit backs the file up first (restore from Projects → or "restore the backup of main.py").

## 7. Storage cleanup

"JARVIS, find out what's taking up my storage." → directory sizes → a **cleanup proposal** listing path, size, last
modified, reason (old backup, duplicate project version, large old file, duplicate, cache, old installer, Trash),
*in use?* (running processes, registered projects, recent changes, JARVIS itself) and proposed action.
Files view → Cleanup reports → tick items → **Move selected to Trash** (recoverable) or delete permanently — both
require explicit approval. Databases, configs, active projects and JARVIS data are protected. The result reports the
verified free-space change (Trash keeps using space until emptied — JARVIS tells you).

## 8. iPhone and remote access

JARVIS listens only on `127.0.0.1`. The recommended way to reach it from your phone is **Tailscale** (WireGuard, free):

1. Install Tailscale on the laptop and iPhone, log in to the same tailnet.
2. On the laptop: `sudo tailscale serve --bg 8770` — this publishes `https://<laptop>.<tailnet>.ts.net` **only inside
   your tailnet** with a valid HTTPS certificate. (Do *not* use `tailscale funnel` — that would make it public.)
3. Settings → Remote: enable remote, add your `*.ts.net` host to *allowed hosts* (JARVIS rejects unknown Host headers).
4. HUD → Security → Remote devices → **Pair new device** → a single-use 8-character code (10 min).
5. On the iPhone open the ts.net URL in Safari → enter the code → **Share → Add to Home Screen** for an app-like PWA.

The phone gets its own revocable token (stored hashed on the laptop) with scopes `chat`, `status`, `control`
(add `approve` / `voice` in Security → devices if you want). Remote devices **cannot run high-risk actions** (unless you
enable it) and can't approve them; they can always press the emergency stop. Pairing attempts are rate-limited; every
remote request is audited. Revoke a phone instantly in Security → Remote devices.

Alternative without Tailscale: Settings → Remote → *bind host* = your LAN/VPN IP → JARVIS serves a second, TLS-only
listener with a self-signed certificate (accept it once on the phone). It refuses to bind to `0.0.0.0`.
Optional push notifications: enable the **ntfy** integration with a private topic and install the ntfy iOS app.

## 9. Backup, recovery and rollback

* **Automatic data backups** every 24 h (Settings → Backups), rotated (7 auto, 10 manual), validated (checksums +
  SQLite integrity). Contents: database (memory, conversations, tasks, projects, bots, audit), settings, plugin
  configs. **Never included:** API keys, tokens, TLS keys.
* Manual: Update centre → **Create backup**, or `jarvis backup create`. List/validate/restore: `jarvis backup list|validate NAME|restore NAME`.
  Restore makes a *pre-restore* backup first; restart JARVIS afterwards.
* **File backups:** every file JARVIS edits is copied to `~/.local/share/jarvis/backups/files/` first (30-day retention).
* **Project backups:** "back up Omnix" → `backups/projects/<name>/…tar.gz` (last 5 kept; venvs/node_modules excluded).
* **Git checkpoints:** non-destructive snapshots under `refs/jarvis/checkpoints/*` (`git stash apply <commit>` to recover).
* **Self-updates:** applied with data backup + file checkpoint + git ref, tests, automatic rollback on failure.
  Undo the last applied update: Update centre → Roll back, or `jarvis rollback` (works with JARVIS stopped).
* **Recovery mode:** `jarvis serve --recovery` starts without plugins, voice or bot supervision.

## 10. Troubleshooting

| Symptom | Fix |
|---|---|
| "Desktop: unavailable" | Start JARVIS from your graphical session (desktop icon/autostart). `jarvis doctor` shows the detected display. |
| Apps don't open / window not verified | `sudo apt install xdotool wmctrl x11-utils`; check the app name with "list applications matching X" |
| AI offline | Settings → AI → Test connection (shows auth/quota/network errors precisely) |
| Port in use | `JARVIS_SERVER__PORT=8780 jarvis serve` or Settings → Server |
| Voice "no capture tool" | `sudo apt install pulseaudio-utils alsa-utils` |
| sudo commands fail | JARVIS never types your password; it offers to open a terminal with the command for you |
| Logs | `~/.local/share/jarvis/logs/jarvis.log` (JSON, rotated, secrets redacted) |
