# Evolution Engine

JARVIS can inspect, plan, build, test, install and repair its own capabilities, always inside the
security system: generated code runs in a sandbox first, nothing reaches the live system without passing
validation, and the owner approves according to the autonomy mode and risk policy.

```
            measured evidence                  owner decision
 discover ─────────────► analyse ─► proposals ─► roadmap ─► develop (isolated) ─► validate (sandbox)
    ▲                                                            │                       │
    │                                                            ▼                       ▼
 capability registry ◄── install / deploy (approval) ◄──────── ready ◄───────────── passed
    │                          │
    └── integrity monitor      └── backup → apply → health check → automatic rollback
```

## Components (`evolution/`)

| Module | Responsibility |
|---|---|
| `capabilities.py` | **Capability registry.** `discover()` inspects the *live* system: registered tools and agents, loaded extensions, configured integrations, services, dependencies and modules. Entries carry status, version, dependencies, permissions, test coverage, compatibility, source and limitations. Items that disappear are marked `removed`. Runs at startup, hourly and after every install/remove. |
| `improvement.py` | **Self-analysis + roadmap.** `collect_evidence()` gathers only measured data: tool errors, slow operations, failed tests, log errors, a live memory-retrieval benchmark, OpenAI usage, static analysis, dependency status, untested tools and development history. Unmeasured things (voice latency, UI responsiveness) are reported as *not measured*. `analyse()` asks OpenAI to rank proposals strictly from that evidence; each proposal cites its evidence. Proposals can be approved, rejected or postponed (they come back for review when the postponement expires) and implemented. |
| `development.py` | **Software development engine.** Each task gets a git worktree on `dev/<id>-<slug>` under `~/.local/share/jarvis-core/workspaces`. OpenAI selects the files, writes complete new contents plus tests, and the tree is validated (syntax + full regression suite in the sandbox). On failure the exact failures and previous code are fed back for a minimal fix. Identical failed changes are fingerprinted and never retried; a repeated identical failure escalates to a reasoning model (`gpt-5`). A passing change is committed on its branch and waits for deployment. |
| `factory.py` | **Agent Factory + Extension Factory.** See [AGENT_FACTORY.md](AGENT_FACTORY.md). |
| `extensions.py` | **Extension system + marketplace.** See [EXTENSION_SYSTEM.md](EXTENSION_SYSTEM.md). |
| `testing.py` | **Testing engine**: syntax, dependency, security scan, permission, compatibility, API probe (sandboxed), unit tests (sandboxed), performance budget, full regression suite. Every run is recorded (`test_runs`) with per-stage results; there are no simulated results. |
| `sandbox.py` | bubblewrap: read-only root, private `/tmp`, only the work dir writable, **no network**, separate PID namespace. Falls back to `unshare -rn`; refuses to run if neither works. |
| `repair.py` | **Self-repair.** See [SELF_REPAIR.md](SELF_REPAIR.md). |
| `autonomy.py` | **Autonomy modes 1–4.** See [AUTONOMY_MODES.md](AUTONOMY_MODES.md). |
| `history.py` | **Development memory**: every analysis, proposal, decision, build, test run, install, failure and repair (`dev_history`). |
| `core/orchestration/delegation.py` | **Multi-agent orchestration**: `delegate` runs one agent restricted to its own tools; `coordinate` runs several agents in sequence, sharing findings, then summarises. |

Updates, channels and deployment are in [SELF_UPDATE.md](SELF_UPDATE.md).

## Using it

* **Evolution Centre** (desktop and web, *Evolution* in the sidebar): Dashboard, Roadmap, Capabilities, Discovery,
  Development, Extensions, AI Agents, Updates, Testing, Security and History tabs. Long jobs run in the background
  and stream progress.
* **Chat** ("analyse yourself", "build an extension that…", "create an agent for…", "why did X fail?"): the
  `evolution` agent exposes 34 tools to OpenAI. There is deliberately no tool to approve proposals or change autonomy.
* **API**: `/api/evolution/*` (45 endpoints, authenticated; escalations are desktop-only).

## What runs automatically

| Job | When | Mode |
|---|---|---|
| Capability discovery, extension integrity check (tampered → disabled + alert), postponed-proposal revisit | hourly | all |
| Diagnostics, dependency check, full regression suite → development history + alert on problems | daily | 3, 4 |
| Update check (+ automatic validated stable update if policy = `auto`) | every 6 h | auto-apply only in mode 3 |

Self-analysis is never scheduled (it costs OpenAI tokens); run it from the Evolution Centre or chat.
