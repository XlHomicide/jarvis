# Changelog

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
- Test suite (56 tests) and live E2E suites; documentation.
### Security
- Privilege escalation, software installs, external or sensitive extension installs and protected-path deployments are
  approvable only at the computer.
### Fixed
- Relocation-safe pip usage; diagnostics `pip check`; `.venv` symlink ignore; UI "null" rendering; static caching.

## 0.1.0 – 2026-12-05: Backend core
- FastAPI core, SQLite, auth, secrets, policy and approvals, OpenAI engine, six agents, voice (Fish Audio), telephony
  (Twilio), file management, diagnostics, updater, scheduler, briefings, web UI.
