# JARVIS 3.0 — implementation report

## 1. Starting point and environment

* The `XlHomicide/jarvis` repository contained only a stub README, and none of the GitHub repositories reachable from the
  build session was an earlier JARVIS. Previous versions (e.g. *JARVIS-OS-V.2-main*) live on the laptop, so the
  inspection Part 1 asks for is built into the product: `scripts/install.sh` and `jarvis doctor` detect other JARVIS
  folders (size, `.env` present, git, databases), leave them untouched, and offer `jarvis import-env` to reuse an API key.
* **Development and verification were done in a cloud Linux container (Ubuntu 24.04), not on the Kali laptop.** The
  desktop layer was verified on a real X server with **xfwm4 (XFCE's window manager)** under Xvfb. Hardware-dependent
  paths (microphone, speakers, real applications like Discord/Spotify, systemd as PID 1) could not be exercised here.
  See §5.

## 2. What was built

~15.5k lines of Python (backend + CLI), ~3k lines of HUD JS/CSS, ~2k lines of tests.

| Requirement (prompt part) | Implementation |
|---|---|
| 2 Core architecture | Modular backend (`core`, `security`, `ai`, `agents`, `tasks`, `tools`, `services`, `api`), typed, structured JSON logging with redaction and rotation, pydantic settings with env overrides, SQLite + numbered migrations, token auth, background workers, graceful shutdown, health/status endpoints, version tracking |
| 3 OpenAI engine | Official SDK, **Responses API** (streaming, function tools, structured JSON output, hosted web search for the Research agent) + Chat Completions mode; configurable model/fast/vision models, temperature, reasoning effort; retries; rate-limit/auth/quota/model error translation; automatic removal of parameters a model rejects; token usage tracking; context budgeting + conversation summarisation |
| 4 Laptop control | App discovery from `.desktop` files + roles (terminal, file manager, browser…) + brand names; launch/close/restart **with window/process verification** and focus-instead-of-duplicate; window list/focus/min/max/fullscreen/move/close with state verification; mouse/keyboard (xdotool); screenshots; vision screen description; AT-SPI find/tree/act; open files/folders/URLs; display auto-detection (X11/Wayland/none, recovers DISPLAY/XAUTHORITY/DBUS when started outside the session) |
| 4 Terminal | Secure executor: static risk analysis, sanitised env, process groups, timeouts, output caps (head+tail), streaming output, per-task cwd, cancellation (per run/task/all), `sudo -n` only, interactive programs redirected to a visible terminal |
| 5 Monitoring | CPU (per core, freq, load, temperature), memory, swap, disks (removable flag), disk I/O, network rates/interfaces/listening ports, battery, processes, systemd (system+user, failed units, watched services), Docker, USB + Kali persistence, SMART (where permitted), slowness diagnosis, storage-growth history, alerts with cooldowns; adaptive sampling |
| 6 Multi-agent | 11 agents with separate prompts, tool sets and risk ceilings; delegation with depth/loop/budget limits; Planning agent produces JSON plans; live agent-state panel |
| 7 Voice | Capture via parec/pw-record/arecord; energy VAD; wake word (Vosk grammar or openWakeWord "hey_jarvis"); STT (Vosk or OpenAI); TTS (OpenAI, Piper, eSpeak NG); continuous follow-up, push-to-talk (HUD + `jarvis listen` hotkey), barge-in, chimes, spoken alerts; device listing, mic test with diagnosis; browser recording + `/api/voice/transcribe` for the iPhone |
| 8 HUD | Original design: animated reactor visualiser reacting to state/audio, boot sequence driven by real subsystem status, shutdown animation, chat with streaming + live tool chips, system dashboard, agent network, task monitor, approval modal, toasts/notifications, 12 views (Command, System, Bots, Projects, Files, Command centre, Tasks, Memory, Integrations, Security, Updates, Settings), 4 themes, compact/reduced-motion, responsive phone layout |
| 9 Memory | SQLite + FTS5, kinds/projects/tags/importance/pinning/expiry, search blending relevance+importance+recency, edit/delete/export/import, secret refusal, automatic extraction and relevance injection |
| 10 Developer mode | Project registry + indexing (files, symbols, imports), overview tree, code search (ripgrep or Python), duplicate Discord commands / functions / bodies, dependency vs requirements vs venv, syntax (py/json/toml/yaml/js) and static analysis, edits with backups + diff + syntax verification, tests (pytest/npm auto-detect), git status/diff/log/commit/checkpoints, changelog, version compare, venv creation, dependency install into venv |
| 11 Bots | Discovery (code, venv, `.env` key names, systemd units, containers, running processes), systemd/docker/managed control with verification, live logs, uptime/CPU/RAM, health checks, crash + crash-loop detection, auto-restart with back-off, events, diagnosis of known failure signatures |
| 12 Files | Search, directory sizes, large files, duplicates (size→head hash→full hash), duplicate project versions, cleanup reports (path/size/date/reason/in-use/action), Trash (freedesktop spec or gio), protected paths, organise Downloads, USB/persistence |
| 13 Tasks | Plan → dependency-ordered parallel execution → self-correcting retry → evidence-only synthesis; live monitor; cancellation; de-duplication; file locks |
| 14 Remote | Pairing codes, hashed scoped device tokens, revocation, rate limiting, audit, Host checks, TLS remote listener (refuses 0.0.0.0), event filtering, PWA (manifest, service worker, icons), browser voice |
| 15 Self-update | Version/git info, update check, self-review (syntax, lint, duplicates, TODOs, tests), patch proposals with preview, approval, data backup + checkpoint + git ref, apply, bytecode invalidation, regression tests, automatic rollback, history, `jarvis rollback`, recovery mode |
| 16 Plugins | Manifest (name, description, version, max risk, permissions, secrets, config, dependencies), isolated loading, enforced declarations, health, enable/disable/config in UI; built-ins: Media/Spotify (MPRIS), Browser, ntfy push, Discord alerts, GitHub |
| 17 Security | See [SECURITY.md](SECURITY.md) |
| 18 Settings | 14 sections, generated UI from the backend schema (every field persisted and validated), API key/model/voice/agent extras |
| 19 Backups | Online SQLite snapshot + settings + plugin configs, manifest checksums, integrity validation, rotation, scheduled, restore with pre-restore backup; secrets excluded |
| 20 Notifications | Stored history, HUD toasts, native `notify-send`, duplicate collapsing, voice announcement, plugin forwarding (phone/Discord) |
| 21 Performance | Measured idle: **0.2 % CPU, 59 MB RSS, 2 threads**; install footprint ~50 MB venv + 3.8 MB source; graceful degradation when AI/voice/desktop/DB pieces fail |
| 23 Delivery | `install.sh` (inspection, root refusal, storage checks, apt suggestions, venv, launcher, menu + desktop shortcut with XFCE trust, optional autostart/hotkey/systemd/voice/Electron), `jarvis` CLI, docs |

## 3. Verification

`111 passed, 0 failed, 0 skipped` (all suites, including desktop and E2E):

| Suite | Tests | What is exercised |
|---|---|---|
| `test_security.py` | 53 | 42 command classifications (low→blocked), interactive/privilege detection, redaction, env sanitising, encrypted store, path policy, pairing/expiry/revocation/hashing, rate limiting, permission decisions incl. approval approve/deny/remember/timeout, emergency stop, automation switch |
| `test_core.py` | 8 | migrations, settings persistence + per-key recovery + env overrides, memory (dedupe, search, secret refusal, export/import, prune), terminal (exit codes, timeout, cwd persistence, secret isolation, output caps, cancellation, sudo never prompting), tool registry (validation, loop stop, risk ceilings, blocked commands, verified results), backups (contents exclude secrets, restore, tamper detection, rotation), notifications, monitor + alerts |
| `test_api.py` | 14 | auth, Host header + security headers, offline chat with real data, high-risk approval deny/approve over HTTP (file really trashed / really kept), emergency stop, automation switch, regression test for AI actions not inheriting HUD pre-approval, settings/secrets (values never returned), device pairing + scopes + revocation + brute-force limit, WebSocket auth and chat events, memory API |
| `test_ai.py` | 12 | Real OpenAI SDK against a protocol-faithful fake server: streaming + tool call + verified answer, multi-turn, delegation to the Terminal agent, complex task (plan, parallel independent steps, dependency ordering), de-duplication, cancellation, loop prevention, unsupported-parameter recovery, bad-key fallback to offline mode, Chat Completions mode, model listing/transcription/speech, memory extraction + summarisation, fast path |
| `test_services.py` | 7 | storage analysis + cleanup report + approved Trash with free-space report, protected paths, Downloads organisation, developer mode end-to-end (register, index, search, syntax, duplicates, deps, checkpoint, edit with backup, broken edit detected and restored, tests pass/fail reported truthfully, changelog, backup, own-runtime edits = high risk), file locks, bot lifecycle (discover, start verified, logs without secrets, stop, crash detection + notification, 401 diagnosis, crash-loop suspension), self-update (forbidden files refused, apply + tests, failing patch auto-rolled back, explicit rollback), plugins (honest dependency status, enable/disable, over-reaching plugin isolated) |
| `test_voice.py` | 7 | eSpeak NG synthesis, VAD on real synthesized speech, full wake→listen→STT→JARVIS→TTS→follow-up→idle state machine with real audio frames, push-to-talk, text-for-speech conversion, honest engine availability, capture command selection |
| `test_desktop.py` | 9 | On Xvfb + **xfwm4**: X11 detection, launch with window verification, duplicate → focus, maximise/unmaximise/move/minimise/focus/close with state verification, "terminal" role, **real keystrokes reaching an app**, typing `rm -rf` into a terminal escalates to HIGH, mouse position, full/window screenshots, failure reporting, voice-style "open xterm", AT-SPI |
| `test_e2e.py` | 1 | Real server process + Chromium: boot log, token stripped from URL, chat round trip with tool chips, high-risk console command → approval modal → deny → **directory still exists**, emergency stop/resume, theme persists across reload, all 12 views without JS errors, phone layout without overflow, lock screen for unpaired devices |

Also verified manually in the container: `install.sh` refuses root; as an unprivileged user it inspects, detects a
legacy JARVIS folder, builds the venv (49 MB), installs launcher/menu/desktop entry, creates the token;
`import-env` imports the legacy key without printing it; secret files are 0700/0600 and encrypted; `serve`/`status`/
`ask`/`stop` work; `doctor` reports correctly.

Bugs found and fixed during verification (selection): HUD chat events racing the HTTP response; canvas overflow;
mobile horizontal overflow; **agent actions inheriting HUD pre-approval and bypassing the automation switch**;
interactive commands being sent for approval; xfwm4's missing `_NET_CLIENT_LIST` on an empty desktop; strict
`git apply` on AI-style hunks; stale `.pyc` after same-size self-updates; project-version grouping missing
`JARVIS-OS-V.2-main`; test runner picking an interpreter without pytest; missing WebSocket dependency.

## 4. Required configuration

| Item | Where | Needed for |
|---|---|---|
| OpenAI API key | `jarvis set-key` / Settings → AI | AI conversation, agents, planning, vision, OpenAI voice |
| Model choice (default `gpt-5-mini`) | Settings → AI → Fetch models | quality/cost trade-off |
| Recommended apt packages | installer prompt | window control, notifications, audio, TTS, screenshots |
| Vosk model (optional) | `install.sh --voice` | offline wake word + speech recognition |
| Tailscale (optional) | see GUIDE §8 | iPhone access |
| ntfy topic / Discord webhook / GitHub token (optional) | Integrations | phone push, Discord alerts, GitHub |

## 5. Known limitations (honest)

* **Not run on the actual Kali laptop.** Real microphone capture, speakers, Discord/Spotify/Chrome windows, PipeWire,
  systemd-as-init service control and Kali persistence detection are implemented with the standard Linux tools but were
  not exercised on real hardware. Run `jarvis doctor` and Settings → Voice → Test microphone on the laptop first.
* **No real OpenAI call was made** (no key in the build environment; api.openai.com unreachable). The integration is
  tested against a protocol-faithful fake of the Responses and Chat Completions streaming APIs through the official SDK.
  The first real request will confirm model availability for your key (Settings → AI → Test connection).
* **Vosk wake word/STT not exercised** — the model host was blocked in the build environment; the frame pipeline and
  state machine were tested with real synthesized speech and stub recognisers.
* Wayland: window management via wmctrl/xdotool only sees XWayland windows; Kali XFCE defaults to X11.
* Plugins run in-process (permission-checked, not sandboxed).
* Web Push to iOS is not implemented; use the ntfy integration (or the open PWA) for phone notifications.
* Electron shell is optional and untested beyond file creation (default launcher uses an app-mode browser window).
