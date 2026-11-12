# Architecture

```
jarvis/
├── backend/jarvis/
│   ├── __main__.py          CLI: serve, launch, ui, doctor, set-key, import-env, ask, listen, backup, rollback, token…
│   ├── app.py               FastAPI factory, security middleware, local + optional TLS remote listener
│   ├── app_context.py       builds and wires every subsystem; lifecycle, maintenance, emergency stop
│   ├── doctor.py            environment inspection
│   ├── core/                paths · config (pydantic settings, env overrides) · db (SQLite WAL, migrations, retry)
│   │                        events (pub/sub) · logging (JSON, rotation, redaction) · state · http compat
│   ├── security/            command_policy · path_policy · permissions · auth (tokens, pairing, rate limit)
│   │                        secrets (redaction, encrypted credential store) · audit
│   ├── ai/                  provider (OpenAI Responses + Chat Completions, streaming, retries) · tools (registry)
│   ├── agents/              definitions (11 agents) · runner (LLM↔tools loop) · orchestrator · fallback (offline/fast path)
│   ├── tasks/               engine (plan → parallel steps → retry → synthesis) · locks (per-file)
│   ├── tools/               ~120 tools: system, desktop, terminal, files, dev, bots, memory, web, self, misc
│   ├── services/            terminal · desktop (session, apps, windows/input/screen, AT-SPI) · monitor · files
│   │                        projects · bots · memory · backups · updater · notifications · plugins · voice/
│   └── api/                 routes (REST) · ws (event stream) · deps (auth helpers)
├── frontend/                vanilla-JS HUD + PWA (no build step): app, api, store, hud/ (reactor, boot), ui/, views/
├── plugins/                 built-in integrations: media (MPRIS/Spotify), browser, ntfy, discord_webhook, github
├── scripts/                 install.sh · jarvis (launcher) · systemd/jarvis.service
├── desktop/                 jarvis.desktop · electron/ (optional shell)
└── docs/
```

## Request flow

1. **HUD / iPhone / voice / CLI** sends a message (`POST /api/chat` or WebSocket `chat`).
2. **Orchestrator** stores it, then: emergency-stop check → **fast path** (unambiguous "open X", time, screenshot) →
   if AI unavailable, **offline router** → otherwise builds context (persona + rules + environment + registered
   projects/bots + relevant memories + conversation summary + recent turns) and runs the **main agent**.
3. **Agent runner** streams the model's reply (`chat.delta` events) and executes tool calls. Read-only calls in one
   turn run in parallel; anything that acts runs sequentially. Each call goes through the **tool registry**:
   validate → risk (static or computed, e.g. command analysis) → **PermissionManager** (may raise an approval in the
   HUD and wait) → execute with timeout → audit → `tool.start/end` events.
4. Specialist work is handed off with `delegate_to_agent` (depth/loop/budget limits) or `run_complex_task`, which
   creates a **task**: the Planning Agent returns a JSON plan; steps run by dependency order (bounded parallelism),
   each delegated to its agent; failures are retried once with the error as feedback; the main agent writes a report
   strictly from step evidence.
5. The final message is stored with its action list; summaries and memory extraction run in the background;
   voice requests are spoken.

## Loop & conflict prevention

* Per-request budget: max tool calls (40), wall-clock limit (15 min), max delegations (12), identical-call repetition
  detector (4×), agent depth (2), no self/ancestor delegation, per-agent step limits.
* Per-file async locks for edits; identical running tasks are de-duplicated.

## Data

SQLite (`~/.local/share/jarvis/jarvis.db`, WAL) with numbered migrations: conversations, messages, tasks,
agent_activity, memories (+FTS5), approvals, permission_rules, audit_log, devices, pairing_codes, projects,
project_files, bots, bot_events, updates, errors, notifications, usage, metrics, cleanup_reports, file_backups, kv.
Retention jobs prune old messages, metrics, audit records, notifications, file backups and screenshots; logs rotate.

## Adapters & extension points

* **AI provider**: Responses API by default; Chat Completions for OpenAI-compatible servers; unsupported parameters
  are detected from API errors and dropped automatically per model.
* **Tools**: decorate an async function with `@tool(name, description, category, risk, risk_fn=…)` — its signature
  becomes the JSON schema.
* **Plugins**: `plugin.json` + `plugin.py` with `setup(api)`; `api.tool(...)`, `api.config()`, `api.secret()`,
  `api.notify()`, `api.on_notification()`; optional `health(api)`.
* **Agents**: add an `AgentSpec` (instructions, tools/categories, max risk, step limit).
* **Voice engines**: wake (`feed(frame) -> bool`), STT (`finish(pcm) -> text`), TTS (`synthesize(text) -> wav`).

## Why a web HUD instead of Electron

A single dependency-free frontend serves both the laptop window and the iPhone PWA, needs no build tooling, and avoids
shipping a second ~200 MB Chromium runtime on a storage-constrained machine. `jarvis ui` opens it as a chromeless
app window (Chromium/Chrome `--app`), falling back to Firefox or the default browser. An optional Electron shell is in
`desktop/electron` for anyone who prefers it.

## Performance

Idle: the monitor samples every 30 s with no client connected (3 s with the HUD open); the HUD reactor throttles to
25 fps when idle and pauses when hidden; modules are imported lazily; database access is batched; voice capture is a
system tool pipe processed in one thread with pure-Python VAD.
