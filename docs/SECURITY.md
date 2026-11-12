# JARVIS security model

## Principles

* **One gateway.** Every side effect — from an AI agent, a HUD button, a remote device, voice or a plugin — is a tool
  call through `ToolRegistry.execute`, which validates arguments, classifies risk, asks the `PermissionManager`,
  enforces timeouts and writes the audit log. Agents have no other way to act.
* **Least privilege.** JARVIS runs as your user (the installer refuses root). Privileged commands use `sudo -n`, which
  never prompts in the background; when a password is needed JARVIS offers to open a visible terminal so *you* type it.
* **No trust by network location.** Every HTTP/WebSocket request needs a token — including from `127.0.0.1` (requests
  forwarded by `tailscale serve` also arrive from localhost). Unknown `Host` headers are rejected (DNS-rebinding defence).
* **Honesty.** Tools report `ok` and `verified`; agents are instructed — and the UI shows — that unverified results
  are unconfirmed.

## Risk levels

| Level | Examples | Policy (default) |
|---|---|---|
| **Low** | reading system info, opening apps/folders, reading files, logs, searching, monitoring | runs immediately |
| **Medium** | editing code, installing packages (into a venv), restarting services/bots, moving files, keyboard/mouse control, running scripts/tests | **asks** (can be set to auto/deny; "approve for this task" remembers for 30 min). A human clicking a HUD control is pre-approved; an AI agent acting on your chat request is **not** |
| **High** | deleting files, formatting/partitioning, boot config, firewall, permissions, `sudo`, removing/upgrading system packages, editing JARVIS' own runtime, credential/database files | **always asks**, per action, never remembered; can be set to deny. Remote devices cannot request it (configurable) nor approve it |
| **Blocked** | `rm -rf /`, `rm -rf ~`, recursive chmod/chown of `/`, fork bombs, reading `/etc/shadow` or SSH private keys, JARVIS' secret store | never executed |

Approvals show the exact command/paths/diff, the reasons, the requesting agent and origin, and expire after
180 s (treated as denied).

## Command analysis (`security/command_policy.py`)

Commands are tokenised with `shlex`, split into simple commands (pipes, `;`, `&&`, `||`, subshells), with `$(…)`,
backticks and `bash -c '…'` analysed recursively, and wrappers (`sudo`, `env`, `nohup`, `timeout`, `xargs`, `nice`…)
unwrapped. Each executable is classified (~300 known commands with sub-command awareness: `git reset --hard`,
`docker rm`, `systemctl enable`, `apt purge`, `find -delete`, `curl … | bash`…). Redirections to system paths, block
devices or protected paths escalate risk; unknown programs default to medium; interactive programs are refused in
captured mode. Extra blocked patterns can be added in Settings → Security.

## Paths (`security/path_policy.py`)

Paths are resolved (symlinks, `..`) before checks. Writes to system locations and user-configured protected paths
(`~/.ssh`, `~/.gnupg`, `/etc`, `/boot`, `/usr`…) are high risk; deleting databases, configuration files, active
registered projects, git metadata or JARVIS' own install/data marks the item **protected** and requires an explicit
`allow_protected` approval. Deletion defaults to the freedesktop Trash.

## Secrets

* API keys/tokens live in an encrypted store (Fernet: AES-128-CBC + HMAC-SHA256), key file `chmod 600`, directory
  `chmod 700`, never in settings, logs, memory or backups.
* All log records, audit details, tool results, chat messages and notifications pass through redaction (OpenAI,
  GitHub, Discord, Slack, AWS, Google keys, JWTs, bearer tokens, private keys, `password=`-style assignments).
* Memory refuses content that looks like a credential.
* Child processes get an environment with secret-looking variables removed (bots load their own `.env`).
* Files that look like credentials are readable only with redaction; SSH private keys and the secret store are blocked.

## Remote access

* Device pairing: owner creates an 8-character single-use code (40 bits, 10-minute TTL); attempts are rate-limited
  per IP (5 burst, 10/min) and audited.
* Device tokens are random 256-bit values stored as SHA-256 hashes, scoped (`chat`, `status`, `control`, `approve`,
  `voice`), revocable instantly. The owner token is rejected on the TLS remote listener.
* Remote events are filtered (no terminal output or settings streamed to devices).
* Remote listener refuses `0.0.0.0`; TLS with a generated certificate; recommended transport is Tailscale.

## Emergency controls

* **Emergency stop** (HUD button, `jarvis emergency-stop`, or saying "emergency stop"): cancels every task, kills
  running commands, denies pending approvals and blocks all actions until the owner resumes. Any authenticated device
  may stop; only the owner may resume.
* **Automation switch** (HUD "AUTO" toggle): read-only mode — agents can still look, but nothing that changes state runs.

## Privileged helpers (optional)

To let JARVIS restart a *system* service without a password prompt, grant exactly that command:

```
# sudo visudo -f /etc/sudoers.d/jarvis
kali ALL=(root) NOPASSWD: /usr/bin/systemctl restart omnix.service, /usr/bin/systemctl status omnix.service
```

JARVIS still asks you to approve the action (it is high risk); `sudo -n` then succeeds without a password. Prefer
running bots as **systemd user services** (`systemctl --user`), which need no privileges at all.

## Audit

Every permission decision, executed medium/high action (arguments redacted), pairing, device change, settings change,
secret change, emergency stop and startup/shutdown is recorded (Security → Audit log; retention 180 days).

## Plugins

Plugins declare `max_risk`, capability permissions and secrets in `plugin.json`. The plugin API refuses tools above the
declared risk, secrets that weren't declared, and notification access without the `notify` permission. Plugin tools
still go through the permission system. Load failures are isolated (status `error`). Plugins run in-process — install
only plugins you trust; user plugins live in `~/.local/share/jarvis/plugins`.

## Self-update guard rails

Patches touching `.env`, keys, databases, the secret store or the owner token are refused outright. Changes to the core
runtime (`core/`, `security/`, the tool registry, CLI, requirements, scripts) are classed critical → high risk.
Every applied update has a data backup, a file checkpoint and a git ref, runs the regression suite and rolls back
automatically on failure.
