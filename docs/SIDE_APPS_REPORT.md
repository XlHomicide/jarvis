# Side-applications brief – final report

Branch `feature/modules`, 19 commits from `72c238d` to `ea92350` (plus this report). The work was built in stages. Each stage was tested, committed, pushed and made live only after `GET /api/system/busy` returned `busy: false`.

## 1. What was built

| # | Application | Commit(s) | What it does |
|---|-------------|-----------|--------------|
| 1 | **On-demand navigation** | 72c238d | No permanent sidebar. A ☰ panel appears when summoned. Apps open and close by voice or text ("open File Commander", "close this application", "return to main assistant"). A command spoken on the iPhone moves the iPhone's screen, not the desktop's. |
| 2 | **System Control Centre** | d98bb61 | Live CPU, RAM, disk and temperature, real per-process CPU, services, alerts, and "why is it slow?". |
| 3 | **Network Command Centre** | baca374 | Interfaces with live rates, Wi-Fi, open ports, LAN devices (with maker names), Tailscale with Serve/Funnel state, and diagnostics (ping, DNS, traceroute). |
| 4 | **File Commander** | 27288e2 | Two panels, previews, archives, batch rename, compare and duplicates. Changes go through the approval rules. |
| 5 | **Developer Studio** | 276cc73, 7ed2136 | Editor, project tasks run in the background with live output, git status, diff and fast-forward pull. Writing JARVIS's own code always needs approval at the desktop. |
| 6 | **Security Centre** | 2d5bbe7, 7e69a95 | Measured exposure score, findings with approved fixes, findings marked as "intended", security timeline, audit log, approvals and Face ID. |
| 7 | **Database Manager** | 819fca2…0fc0b65, 1246b38 | SQLite browsing, SQL editor, read-only by default. Changes need approval and take a backup first, and backups can be restored. Includes charts, AI-written queries and diagnostics. Credential stores are never opened. |
| 8 | **Automation Studio** | f084f28 | When-this-then-that rules triggered by schedule, interval, CPU/RAM/disk threshold, new file or a manual run. They run JARVIS tools through the normal approval policy. |
| 9 | **Media Studio** | 8a13d83 | Library with thumbnails, transcription (local Whisper first), video summaries, recorder, Kokoro speech, OpenAI images, audio tools and conversion. Results are always new files. |
| 10 | **Mobile Command Centre** | f574a6e | iPhone pairing guide with QR code, Web Push notifications for approvals, approvals (privileged ones with Face ID), remote commands, background jobs, automation runs and agent actions, signed-in devices with sign-out, approval history, and Tailscale/Funnel connection status. |
| 11 | **AI Model Manager: usage & cost** | ea92350 | Estimated spend per provider, model, feature and day. Month-to-date with a projection. Monthly budget that warns at 80% and 100%. Per-model price overrides. The `ai_usage_report` tool answers "how much have I spent on AI?". |

All 11 open by voice and by text. Each name and its common phrases are in `core/intelligence/ui_apps.py` (`APPS`), and that same registry drives the panel, the AI tools and the instant command parser.

## 2. Files created or modified (59, from `72c238d~1` to `ea92350`)

**New:**
- `agents/`: automation_agent.py, database_agent.py, interface_agent.py, media_agent.py, mobile_agent.py, network_agent.py, security_agent.py
- `backend/api/mobile_routes.py`
- `core/`: ai_usage.py, automations.py, dbmanager.py, devstudio.py, media.py, mobile.py, security_centre.py, computer_control/network.py, intelligence/ui_apps.py
- `web/frontend/js/`: automation.js, commander.js, dbmanager.js, devstudio.js, editor.js, media.js, mobile.js, network.js, security.js, sysctl.js
- `tests/`: test_ai_usage.py, test_automations.py, test_dbmanager.py, test_devstudio.py, test_file_commander.py, test_media.py, test_mobile.py, test_network_centre.py, test_security_centre.py, test_system_centre.py, test_ui_apps.py

**Modified (existing code extended, nothing removed):**
- `agents/`: developer_agent.py, file_agent.py, system_agent.py, `__init__.py`
- `backend/api/`: ai_routes.py, app.py
- `backend/services/notifications.py`
- `core/computer_control/`: files.py, system.py
- `core/intelligence/`: engine.py, router.py
- `core/`: monitoring/monitor.py, orchestration/registry.py, scheduler/scheduler.py
- `database/db.py`: migrations only (added tables `automations`, `automation_runs`, `remote_sessions`, `push_subscriptions`)
- `requirements.txt`
- `web/frontend/`: css/app.css, js/aimodels.js, js/app.js, js/views.js, sw.js

## 3. Dependencies added

- Python (in `.venv`, listed in `requirements.txt`):
  - `pywebpush>=2.0,<3`: Web Push to the iPhone. It brings in `py-vapid`, `http-ece` and `aiohttp`.
  - `segno>=1.6`: QR code for pairing. Pure Python.
- System tools that were already installed and are now used: `ffmpeg`/`ffprobe` (Media Studio), `nmap` (open ports), `nmcli` (Wi-Fi), `traceroute`, `tailscale` (read-only).
- No new frontend libraries. The code is still vanilla JS with no build step.

## 4. Installation / update

```bash
cd ~/Desktop/JARVIS
git pull                                  # branch feature/modules
.venv/bin/pip install -r requirements.txt # adds pywebpush + segno
curl -s -H "Authorization: Bearer $(cat ~/.config/jarvis-core/desktop.token)" 127.0.0.1:8777/api/system/busy   # wait for busy:false
systemctl --user restart jarvis-core      # database migrations run automatically on start
```

Reload the desktop window (Ctrl+R) and the iPhone app, which picks up service-worker cache `jarvis-shell-v22`.

**Setting up the iPhone (one time):**
1. On the desktop, open Mobile Command Centre.
2. On the iPhone, open the Tailscale app on the same tailnet.
3. Scan the QR code (`https://kali.taila0a26f.ts.net`) and sign in.
4. In Safari, tap Share → Add to Home Screen, then open JARVIS from that icon.
5. Face ID is already enrolled. To add a device, use "Add an iPhone (Face ID)".
6. Open Mobile Command Centre on the phone and tap **Turn on notifications**, then **Send a test**.

## 5. Test results

- **Automated:** 365 passed (`pytest tests`, 2026-12-06). Each app has its own test file, covering the security rules: desktop-only operations, approvals from remote devices, the SSRF allow-list for push endpoints, credential stores never opened, new files only, and revoked sessions.
- **Browser (sandboxed copy, headless Chromium):** every app was opened and its main actions clicked, with no JavaScript errors. Screenshots were checked for stages 2–11.
- **Live JARVIS:**

| Test | Result |
|------|--------|
| Voice: Kokoro bm_george said "Jarvis, open the Mobile Command Centre." → local Whisper → voice chat | Transcribed exactly. Replied "Opening Mobile Command Centre." without an AI call. |
| Text: "open the mobile command centre" | Opened. |
| "How much have I spent on AI this month, and which model costs the most?" | "≈ $2.89 … gpt-4.1, ≈ $1.26". Matches `/api/ai/usage` (331 calls, $2.88, projected $15.19). |
| Mobile API on the live service | Tailscale connected, Serve on, Funnel **off**, iPhone (`iphone173`) seen. The QR code renders. The desktop token is refused when it arrives through the proxy (401). |
| Kokoro → MP3 → Whisper (Media Studio) | Word-for-word. |
| Chat "summarise the video …" | Correct bullets. |
| Automation from chat ("notify me every weekday at 18:00 …") | Created and still active. |
| Security Centre "how secure is my computer?" | Measured score with findings. |
| Database question (Face ID vs button approvals) | Correct after the query-guidance fix. |

## 6. Remaining limitations (honest list)

- **Push notifications to the iPhone have not reached a real phone yet.** Turning them on needs a tap on the phone. Encryption, delivery, expiry and preferences are tested against a mocked push service. iOS delivers Web Push only to the home-screen app (iOS 16.4+).
- **No PIN for approvals, by decision:** privileged approvals need the desktop or Face ID. Pairing uses a one-time 6-digit code from the desktop, held only as a hash in memory, limited tries, single use. Remote sign-in is still password plus Tailscale. There is no extra "device must be paired" gate for unprivileged remote use.
- **PostgreSQL is not supported in Database Manager.** No PostgreSQL server runs on this machine, so only SQLite was built. The `psql`/`pg_dump` clients are present, so it can be added once a server exists.
- **Image generation** (Media Studio) has only been tested with a mocked OpenAI reply, because a real image costs money.
- **The microphone recorder and live voice** were tested with synthesised audio, not a person speaking into the microphone.
- **AI costs are estimates** from list prices checked on 2026-12-06. Claude prices come from Anthropic's model documentation. OpenAI prices are the figures most published price lists agree on (gpt-5.5: $5 in / $30 out per 1M). Claude cache writes are counted at the base input rate, a slight underestimate. Unknown models are shown as "price unknown", never as free. The provider's invoice is the truth. Cloud speech recognition (Fish Audio / OpenAI fallback) is not counted. Local Whisper and Kokoro are free.
- **The budget warns but never stops calls**, so the assistant can't break mid-task. You decide what to change.
- **Native windows can't be embedded:** Qt/.NET side tools (BO2 injector, Arise RTM) run as their own windows. Electron cannot embed them.
- **Auto model routing** depends on the configured providers. Only OpenAI has a key, so Claude and Gemini are unused until keys are added.
- **Waiting on the owner:**
  - an AnythingLLM API key
  - an @icloud.com address for iCloud Mail
  - Google sign-in, if wanted

## 7. Confirmations

- **There is no permanent sidebar.** Navigation is a panel that opens only when summoned (☰, "open the sidebar") and closes after use. The main screen is the assistant.
- **Every application opens by voice and by text.** The instant parser handles both without an AI call, and the AI tools (`open_jarvis_app`, `close_jarvis_app`, `jarvis_navigation`) handle mixed requests such as "open System Monitor and tell me why it's slow". Voice was verified end to end above.
- **The security rules held throughout:**
  - No side app bypasses the central registry or the approval rules.
  - Agents cannot approve their own requests.
  - Remote access remains Tailscale-only, with Funnel off.
  - Secrets are never sent to the frontend or written to logs. The VAPID private key is stored encrypted.
  - Kokoro bm_george is the only text-to-speech voice.
  - No project files were deleted.
