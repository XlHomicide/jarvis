# Security

## Network & authentication
* Core binds to `127.0.0.1:8777` only; remote access via Tailscale HTTPS ([REMOTE_ACCESS.md](REMOTE_ACCESS.md)).
* **Desktop token** (`~/.config/jarvis-core/desktop.token`, 0600): accepted only from loopback *without* proxy headers.
  The Electron preload hands it only to the core's own origin.
* **Remote**: owner password (Argon2, ≥10 chars), JWT (HS256, `jwt.secret` 0600), revocation on logout, lockout after
  5 failures / 15 min. Owner setup is loopback-only.
* Security headers: strict CSP (`script-src 'self'`, no inline scripts), `X-Frame-Options: DENY`, `nosniff`,
  `no-referrer`; API responses `no-store`.

## Secrets
* `~/.config/jarvis-core/jarvis.env` (0600) or Settings → API keys (Fernet-encrypted in the DB, key in `secrets.key`
  0600). Secrets are masked in the UI and only settable from the desktop. Never committed (`.gitignore`, verified
  before every commit).

## Actions: risk policy and approvals
* Every action, from chat, UI buttons, agents, extensions or the phone, goes through `registry.execute`:
  `safe` runs; `moderate` needs approval from remote clients; `dangerous` always needs approval; `forbidden` is refused
  (disk formatting, `dd` to devices, `rm -rf /`, partitioning, touching Kali persistence, trading).
* Shell commands are classified per call (read-only allowlist; sudo, pipes and redirects are dangerous).
* **Desktop-only approval**: any root/privilege escalation (`sudo`, `su`, `pkexec`, `doas`), software installs,
  service control, applying updates, extension installs from external sources or with sensitive permissions, and
  deployments touching protected paths. **The remote interface can never obtain root.**
* Audit log of every action and decision (actor, source, risk, result), visible under Approvals / Evolution → Security.

## Files
* Operations confined to allowed folders (default `~`); protected names (`.ssh`, `.gnupg`, keyrings, …) refused.
* Deletion goes to a JARVIS recycle bin with undo; permanent deletion is dangerous (approval).

## Evolution engine
* Generated or downloaded code is validated in a bubblewrap sandbox with no network and a read-only filesystem, and
  must pass a security scan, permission check and its own tests before installation.
* Extensions get only the capabilities their manifest declares (enforced at runtime), cannot reach private networks,
  cannot call admin, update or install tools, and are integrity-monitored hourly.
* Downloaded extensions require a SHA-256 match, are quarantined and are never trusted automatically.
* JARVIS cannot change its autonomy mode or approve its own proposals (no tools exist for it), and protected paths can
  only be changed with desktop approval.

## Verified by tests
`tests/test_policy.py`, `test_auth.py`, `test_registry.py` (including remote sudo approval refused), `test_api.py`
(remote escalation blocked), `test_evolution.py` (malicious extension blocked, tampering detected, private network
blocked) and E2E scenarios 5, 8 and 12.
