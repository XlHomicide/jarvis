# Changelog

## Unreleased: City, Trading Floor, NordVPN & Tor, one navigation
### Added
- **JARVIS City**: interactive isometric city (flat-2D fallback, day/night, pan/zoom/pinch) of every real agent, module and service; lights,
  progress and road traffic come from live state (in-flight tool calls, install jobs, downloads). Pause/resume agents, enable/disable/install
  modules, diagnostics, logs. `core/city.py`, `/api/city`.
- **Trading floor** (paper only): animated floor, live ticker wall, charts, trading stations for open positions, player level/XP, achievements,
  daily challenges, local leaderboard – all derived from the real paper-order history. Real-money tab stays separate.
- **NordVPN** via the official CLI and **Tor** run by JARVIS in user mode (bootstrap read from Tor's control port; "connected" only after the
  Tor Project exit check). One VPN & Privacy page; conflicts between them are refused unless overridden on the desktop. AI tools for both.
- **Kali Terminal**: Copy/Paste/Clear, process status, a separate "JARVIS (AI)" session the assistant uses (read/explain any tab, type only in its own).
- **Microphone manager** (`mic.js`): single request, permission status, retry, unplug handling, stream release; never prompts on page load.
- **Central navigation config** (`core/intelligence/ui_apps.py`) drives the drawer and the circular hub; BACK TO DASHBOARD on every page;
  `scripts/audit.py` + tests fail on duplicate pages/routes/tools/modules or broken links.
- Real-browser test suite (`tests/browser/run_all.sh`).
### Changed
- RTM integration follows your repo as it is now: window titles ("KISHIN REMASTERED…" / "ENKISH GTA RTM"), shipped payload `KISHIN_RTM.bin`.
- Removed duplicates: separate RTM page, Live Monitor page (now a tab in System Monitor), System "Command" tab (use Kali Terminal),
  second Settings menu entry, hard-coded nav lists, the old paper-trading dashboard.
### Fixed
- Microphone permission freezes: Settings no longer triggers a prompt; viewport handler no longer fights scrolling; audio meter runs on a timer.
- Hidden, preloaded Command Centre kept animating at 60 fps; animation loops now stop when a tab is hidden.
- Pre-approved command categories could waive other approval reasons (e.g. redirects); stale Yahoo/CoinGecko quotes are labelled.

## Unreleased: Autonomous Command Centre
### Added
- Circular **Command Hub** (default start screen; switchable in Settings) with live badges, hover/touch states, list view on phones.
- **VPN Manager** over NetworkManager (WireGuard / OpenVPN / NM plug-ins): status verified by public-IP change, connect /
  disconnect / reconnect, profiles, favourites, import (scripts in configs refused), diagnostics, DNS check, history. AI tools `vpn_*`.
- **Trading Centre**: paper trading (virtual account, real quotes, P&L, allocation, risk, charts, reset) and a separate real-broker
  layer (Alpaca adapter, disabled until credentials verify, preview token + explicit confirmation, AI can preview only).
- **Discord Bot Creator**: generates working discord.py / discord.js projects (11 feature sets), editor, dependency install,
  syntax check, run/stop, redacted logs, zip export; tokens kept in the encrypted secret store.
- **Terminal**: real PTY sessions (xterm.js), desktop-only websocket, Ctrl+C, error diagnosis, scrubbed environment.
- **Module discovery**: scans requirements/pyproject/setup.py/package.json, verifies by import, installs missing packages with
  live progress, history and rollback; npm runs with --ignore-scripts; install scripts listed, never auto-run.
- Live Monitor and Voice pages, RTM Tool page, Command Centre preferences in Settings.
- Command chains (`a && b; c | d`) are classified part by part; one-click "Development" execution preset.
- Emergency stop now also sends Ctrl+C to running terminal programs.
### Fixed
- Pages could not scroll once the Command Centre had been preloaded (`main:has(> .cc-view)` ignored the hidden state).
- Phone layouts overflowed horizontally (top bar, long unbreakable error text); cards no longer clip content.
- Viewport height now follows the visible viewport (on-screen keyboard); chat input stays visible.
- Pre-approved command categories could waive other reasons for approval (e.g. `npm install > file`).
- Stock quotes: stooq now blocks scripted access; switched to Yahoo Finance with caching and labelled stale fallback.

## 0.2.0 – 2026-12-05: Evolution Engine
### Added
- Capability registry with live discovery; evidence-based self-analysis; roadmap (approve/reject/postpone/revisit).
- Software development engine: isolated git worktrees, OpenAI code generation, sandboxed regression, iterative repair,
  failed-approach fingerprints, model escalation.
- Agent Factory and Extension Factory; multi-agent delegation and coordination.
- Extension system: manifest, SDK, runtime permission enforcement, install/update/remove/rollback, dependency
  resolution, integrity hashes and monitoring, trusted library (`system-uptime`, `website-monitor`), hash-verified
  external repositories with quarantine.
- Testing engine (syntax, dependency, security, permission, compatibility, API, unit, performance, regression) in a
  bubblewrap sandbox.
- Self-repair (investigate, patch on branch, regression test).
- Autonomy modes 1–4 (owner-only, cannot bypass security).
- Update channels (stable/beta/development), update policy, post-restart health verification with automatic rollback,
  pre-start guard.
- Evolution Centre UI (11 tabs), `/api/evolution/*`, evolution agent (34 tools), scheduled maintenance.
- Electron desktop app (tray, shortcuts, notifications, mic), PWA (manifest, service worker, icons).
- `jarvis-core.service`, `install.sh`, `start.sh`, `stop.sh`, `update.sh`, `diagnostics.sh`, `jarvisctl`, menu launcher.
- Test suite (57 tests) and live E2E suites; documentation.
### Security
- Privilege escalation, software installs, external or sensitive extension installs and protected-path deployments are
  approvable only at the computer.
### Fixed
- Relocation-safe pip usage; diagnostics `pip check`; `.venv` symlink ignore; UI "null" rendering; static caching.

## 0.1.0 – 2026-12-05: Backend core
- FastAPI core, SQLite, auth, secrets, policy and approvals, OpenAI engine, six agents, voice (Fish Audio), telephony
  (Twilio), file management, diagnostics, updater, scheduler, briefings, web UI.
