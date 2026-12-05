# Self-updating engine

## Channels and policy (Evolution Centre → Updates, or `scripts/update.sh`)

| Channel | Source | |
|---|---|---|
| `stable` (default) | newest `v*` release tag | recommended |
| `beta` | `origin/beta` | desktop-only to select |
| `development` | `origin/main` | desktop-only to select |

| Policy | Behaviour |
|---|---|
| `notify` (default) | check every 6 h, notify the owner |
| `download` | check and pre-fetch; the owner applies |
| `auto` | apply validated **stable** updates automatically, and only in autonomy mode 3 (desktop-only to enable) |

## Pipeline (`updater/manager.py`); the same path is used for updates and self-developed upgrades

1. Stage the target in a separate git worktree (the running tree is never touched).
2. Install dependencies; run the **full test suite on the staged version** → any failure aborts, nothing changes.
3. **Back up the database** and record the current commit as the rollback point.
4. Merge, run migrations, write a verification marker, restart `jarvis-core.service`.
5. **Post-restart verification** (at core startup): database integrity, all core agents present, tool count. Healthy →
   update marked `verified`. Unhealthy → code reset to the previous commit, database restored, owner alerted
   (critical), service restarted.
6. **Pre-start guard** (`updater/verify.py`, systemd `ExecStartPre`, imports nothing from JARVIS): if the core fails to
   start 3 times after an update it restores the previous commit and database by itself.
7. Manual rollback of any applied update: Updates → history (desktop-only).

Deploying a self-developed branch (`deploy_upgrade`) always needs approval; if it touches protected paths (security,
updater, sandbox, testing, extension system, API, registry, database, systemd, installer) approval is desktop-only.

## Verified

`tests/e2e/deploy_e2e.py` runs the real pipeline in a disposable clone: (A) validated deploy → verified;
(B) failing tests → aborted, HEAD unchanged; (C) injected health failure → code and database rolled back
(canary row restored); (D) repeated start failures → pre-start guard rollback. See [TEST_RESULTS.md](TEST_RESULTS.md).
