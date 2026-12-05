# Development log

Chronological record of how JARVIS was built, including errors, root causes and fixes (rule 21: investigate, fix,
verify, never repeat a failed command unchanged).

## 2026-12-05: preparation
* Full system cleanup of the Kali live USB (report kept locally in `docs/CLEANUP_REPORT.md`, gitignored because it
  lists personal files). Deletions were approved item by item.
* Port 8765 was taken by the existing Omnix app → JARVIS uses **8777**; Omnix untouched.

## Backend core (commit `db4520e`)
* FastAPI core, SQLite (WAL, migrations), Argon2/JWT auth, Fernet secrets, risk policy, approvals, event bus,
  OpenAI engine with tool calling, six agents (72 tools), voice, telephony, diagnostics, updater, scheduler.
* `desktop.token` was not created on first start → created in the lifespan handler.
* `pkill -f backend.main` killed its own shell → use `pkill -f "[p]ython -m backend.main"`.
* The model refused approval-gated actions instead of calling the tool → system prompt: the permission system decides,
  never the model. Verified in a fresh conversation.
* Fish Audio returned **402** for paid models → free TTS model `s2.1-pro-free`; ASR falls back to OpenAI
  `gpt-4o-mini-transcribe` with a one-hour back-off after 401/402/403.

## Evolution Engine
* Migration 2: capabilities, extensions, test_runs, proposals, dev_tasks, dev_history.
* The project folder was **moved from `~/JARVIS` to `~/Desktop/JARVIS`** while files were being written; four new
  files landed in a recreated stray `~/JARVIS`. Detected through the running server's cwd, consolidated, stray folder
  removed. The move also broke the virtualenv's console-script shebangs → JARVIS now calls `python -m pip`
  (updater, diagnostics), and the venv paths were rewritten. Diagnostics' `pip check` had been silently failing.
* `website-monitor` swallowed `PermissionDenied` as "site down" (found by its own test) → permission errors propagate.
* Extension tool schemas lacked `"type": "object"` → normalised on load.
* **E2E 4 failed**: the factory regenerated everything on each retry and the model's hand-counted test expectations
  were wrong in a new way every time → retries now send previous files plus exact failures and ask for a minimal fix;
  test expectations must be trivially verifiable. Passed afterwards.
* **E2E 9 failed**: `.jarvis-test-data` persisted between regression runs, so a test's user already existed and masked
  the model's correct fix → every regression run starts from a clean database; the test is idempotent.
* **Deployment E2E failed** three times, for three root causes: (1) the bin/pip shebang, see above; (2) `.gitignore` had
  `.venv/`, which does not match a *symlink*, so `git add -A` committed the clone's venv link and checkout deleted it →
  pattern `.venv`; (3) the clone lived under `/tmp`, which the sandbox replaces with a private tmpfs → work dir moved.
  Then 4/4.
* **E2E 1/6 failed** on a repeat run: tool count double-counted shared tools (test bug), and the Agent Factory reused the
  previous run's still-installed agent → E2E now cleans up via approval-gated removal (also covers removal live). Found
  a real validator bug on the way: `check_api` read `summary["agent"]` instead of `agents`.
* **E2E 9 failed again**: the model repeated the same wrong fix four times → repeated identical failures are detected,
  stated explicitly, and escalate to `gpt-5`.
* Desktop app: the window stayed blank because Chromium's GPU process cannot launch on this system (error 1002) →
  hardware acceleration off and in-process GPU by default (`JARVIS_GPU=1` to opt out). npm 12 blocks install scripts →
  `npm install-scripts approve electron`.
* UI: `replaceChildren(null)` rendered the text "null" → null-safe `set()` helper; stale cached JS after updates →
  `Cache-Control: no-cache` for the shell, `no-store` for the API.
* **Security gap found while documenting**: `run_command` with `sudo` was approvable from a remote client →
  privilege escalation and sensitive or external extension installs are now desktop-approval-only (tests added).
* **Final E2E 6 failed**: a generated agent declared a tool schema with `oneOf` at the top level; OpenAI rejected the whole
  tool list. The validator now enforces OpenAI's schema rules (API stage), and the factory prompt states them. Re-run passed.
* Service renamed `jarvis-core.service` so it cannot collide with the older project's `jarvis-upgrade-discovery`
  units (left untouched).

## Open items (need the owner)
* `sudo loginctl enable-linger kali` to start at boot before login.
* `sudo tailscale up` + `tailscale serve --bg 8777` for iPhone access; create the owner password in Settings.
* Optional keys: Twilio (calls), IMAP (email), Fish voice id.
* GitHub push needs the SSH key unlocked (`ssh-add ~/.ssh/id_ed25519`) and present on the GitHub account.
