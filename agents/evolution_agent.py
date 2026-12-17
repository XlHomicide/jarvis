"""EVOLUTION AGENT – JARVIS's own development team, exposed to the OpenAI engine as tools.

Lets JARVIS: inspect its capabilities, analyse itself, keep a roadmap, design and build
agents and extensions, generate tests, validate, install/update/remove/roll back
extensions, read/search its own code, prepare upgrades and repairs on isolated branches,
deploy through the validated pipeline, and coordinate specialist agents.
Owner-only decisions (approving proposals, autonomy mode) deliberately have no tool.
"""
from __future__ import annotations

from core.orchestration.registry import registry

E = "evolution"
registry.agent(E, "Evolution Agent", "Self-analysis, capability registry, Agent Factory, extensions, upgrades, self-repair.")
S, I, A = {"type": "string"}, {"type": "integer"}, {"type": "array", "items": {"type": "string"}}


def _p(required=(), **props):
    return {"type": "object", "properties": props, "required": list(required)}


def _install_risk(a):
    from pathlib import Path
    from evolution import extensions
    from evolution.development import get_task
    try:
        if a.get("task_id"):
            m = extensions.load_manifest(Path(get_task(int(a["task_id"]))["workspace"]))
        elif a.get("source", "library") == "library":
            m = extensions.load_manifest(extensions.LIBRARY / a["extension_id"])
        else:
            return "dangerous", "Extension from an external repository – owner approval required."
    except Exception as exc:
        return "dangerous", f"Could not assess extension ({exc}) – approval required."
    return extensions.install_risk(m)


def _install_needs_desktop(a) -> bool:
    """External code or sensitive permissions: approval only at the computer itself (fails closed)."""
    from pathlib import Path
    from evolution import extensions, testing
    from evolution.development import get_task
    try:
        if a.get("task_id"):
            m = extensions.load_manifest(Path(get_task(int(a["task_id"]))["workspace"]))
        elif a.get("source", "library") == "library":
            m = extensions.load_manifest(extensions.LIBRARY / a["extension_id"])
        else:
            return True
    except Exception:
        return True
    return bool(set(m.get("permissions", [])) & testing.SENSITIVE_PERMISSIONS)


# ---------------------------------------------------------------- self-awareness
@registry.tool(E, "inspect_capabilities", "Re-discover and report everything JARVIS can currently do (verified capability registry).")
def inspect_capabilities(a):
    from evolution import capabilities
    d = capabilities.discover()
    return {**capabilities.report(), "discovery": d}


@registry.tool(E, "list_capabilities", "List registry entries of a kind (tool, agent, extension, integration, service, dependency, module).",
               _p(kind=S))
def list_capabilities(a):
    from evolution import capabilities
    return [{k: r[k] for k in ("id", "name", "status", "version", "test_coverage", "limitations")} for r in capabilities.listing(a.get("kind"))]


@registry.tool(E, "analyse_self", "Analyse JARVIS from measured evidence (errors, timings, tests, code, dependencies) and create ranked improvement proposals.",
               _p(count=I, focus=S))
def analyse_self(a):
    from evolution import improvement
    return improvement.analyse(int(a.get("count") or 5), a.get("focus", ""))


@registry.tool(E, "collect_evidence", "Raw measured self-diagnostics used for planning (no AI interpretation).")
def collect_evidence(a):
    from evolution import improvement
    return improvement.collect_evidence(include_dependencies=False)


# ---------------------------------------------------------------- roadmap
@registry.tool(E, "roadmap", "Show the development roadmap (proposals grouped by status).")
def roadmap(a):
    from evolution import improvement
    return improvement.roadmap()


@registry.tool(E, "list_proposals", "List improvement proposals, optionally by status (proposed, approved, rejected, postponed, in_development, implemented).",
               _p(status=S))
def list_proposals(a):
    from evolution import improvement
    return [{k: p[k] for k in ("id", "title", "status", "priority", "risk", "complexity", "benefit")} for p in improvement.proposals(a.get("status"))]


@registry.tool(E, "create_proposal", "Add an improvement proposal to the roadmap (the owner approves/rejects/postpones it).",
               _p(["title", "description"], title=S, description=S, reason=S, benefit=S, plan=S, complexity=S, risk=S, priority=I,
                  delivery={"type": "string", "enum": ["core_change", "extension", "agent", "configuration"]}))
def create_proposal(a, ctx):
    from evolution import improvement
    return improvement.create_proposal(a, source=f"chat:{ctx.principal.client}")


@registry.tool(E, "implement_proposal", "Start developing an APPROVED proposal in an isolated workspace (nothing goes live).",
               _p(["proposal_id"], proposal_id=I), risk="moderate")
def implement_proposal(a):
    from evolution import improvement
    return improvement.implement(int(a["proposal_id"]))


# ---------------------------------------------------------------- agent & extension factory
@registry.tool(E, "propose_agent", "Agent Factory: design a new specialist agent (objectives, tools, permissions) and add it to the roadmap.",
               _p(["request"], request=S))
def propose_agent(a):
    from evolution import factory
    return factory.design_agent(a["request"])


@registry.tool(E, "create_agent", "Agent Factory: generate, test and validate a new specialist agent in an isolated workspace, ready for activation.",
               _p(["request"], request=S, proposal_id=I), risk="moderate")
def create_agent(a):
    from evolution import factory
    return factory.build_agent(a["request"], proposal_id=a.get("proposal_id"))


@registry.tool(E, "create_extension", "Extension Factory: generate an extension (code, manifest, tests) in an isolated workspace and validate it in the sandbox.",
               _p(["request"], request=S, category=S), risk="moderate")
def create_extension(a):
    from evolution import factory
    return factory.build_extension(a["request"], a.get("category"))


@registry.tool(E, "generate_extension_tests", "Generate additional automated tests for a workspace extension and re-validate.",
               _p(["task_id"], task_id=I), risk="moderate")
def generate_extension_tests(a):
    from evolution import factory
    return factory.generate_tests(int(a["task_id"]))


@registry.tool(E, "validate_extension", "Run the full validation suite (syntax, dependencies, security, permissions, compatibility, API, unit, performance) on a workspace extension or an installed one.",
               _p(task_id=I, extension_id=S))
def validate_extension(a):
    from pathlib import Path
    from evolution import extensions, factory, testing
    if a.get("task_id"):
        return factory.validate_task(int(a["task_id"]))
    ext = next((e for e in extensions.installed() if e["id"] == a.get("extension_id")), None)
    if not ext:
        raise KeyError("Give task_id or an installed extension_id")
    return testing.validate_extension(Path(ext["path"]), ext["manifest"])


@registry.tool(E, "install_extension", "Install an extension (from a validated workspace task, the trusted library, or a repository). Approval per permissions & autonomy.",
               _p(task_id=I, extension_id=S, source={"type": "string", "description": "'library' or repository index URL"}),
               risk=_install_risk, local_approval_only=_install_needs_desktop)
def install_extension(a, ctx):
    from evolution import extensions, factory
    if a.get("task_id"):
        return factory.install_task(int(a["task_id"]), ctx.principal)
    folder, _ = extensions.stage_from_marketplace(a["extension_id"], a.get("source", "library"))
    return extensions.install_from_folder(folder, a.get("source", "library"), ctx.principal)


@registry.tool(E, "update_extension", "Update an installed extension to the newest version in its source (validated; previous version kept for rollback).",
               _p(["extension_id"], extension_id=S, source=S), risk=lambda a: _install_risk({**a, "source": a.get("source", "library")}),
               local_approval_only=lambda a: _install_needs_desktop({**a, "source": a.get("source", "library")}))
def update_extension(a, ctx):
    from evolution import extensions
    folder, _ = extensions.stage_from_marketplace(a["extension_id"], a.get("source", "library"))
    return extensions.install_from_folder(folder, a.get("source", "library"), ctx.principal)


@registry.tool(E, "remove_extension", "Remove (unload) an installed extension. Files are kept for restore.",
               _p(["extension_id"], extension_id=S), risk="dangerous")
def remove_extension(a, ctx):
    from evolution import extensions
    return extensions.remove(a["extension_id"], ctx.principal)


@registry.tool(E, "rollback_extension", "Roll an extension back to its previous installed version.",
               _p(["extension_id"], extension_id=S), risk="dangerous")
def rollback_extension(a):
    from evolution import extensions
    return extensions.rollback(a["extension_id"])


@registry.tool(E, "search_extensions", "Search the extension marketplace (trusted library + configured repositories) with install/update status.",
               _p(query=S, category=S))
def search_extensions(a):
    from evolution import extensions
    r = extensions.search(a.get("query", ""), a.get("category"))
    return {"results": [{k: e.get(k) for k in ("id", "name", "version", "category", "description", "source", "trusted",
                                              "installed_version", "update_available", "compatible", "sensitive_permissions")}
                        for e in r["extensions"]], "repository_errors": r["repository_errors"]}


@registry.tool(E, "list_extensions", "Installed extensions with version, status, permissions and integrity.")
def list_extensions(a):
    from evolution import extensions
    return [{k: e[k] for k in ("id", "name", "version", "status", "enabled", "permissions_granted", "integrity_ok", "loaded", "previous_version")}
            for e in extensions.installed()]


# ---------------------------------------------------------------- self-development
@registry.tool(E, "project_structure", "Map of JARVIS's source files with sizes and summaries.")
def project_structure(a):
    from evolution import development
    return development.project_map()


@registry.tool(E, "read_source", "Read a JARVIS source file (with line numbers).", _p(["path"], path=S, start=I, end=I))
def read_source(a):
    from evolution import development
    return development.read_source(a["path"], int(a.get("start") or 1), a.get("end"))


@registry.tool(E, "search_source", "Search JARVIS's source code (git grep).", _p(["query"], query=S))
def search_source(a):
    from evolution import development
    return development.search_source(a["query"])


@registry.tool(E, "prepare_upgrade", "Implement an improvement to JARVIS's own code on an isolated git branch with generated tests; validated by the full test suite. Nothing goes live.",
               _p(["goal"], goal=S, files=A), risk="moderate")
def prepare_upgrade(a):
    from evolution import development
    return development.prepare_core_change(a["goal"], a.get("files"))


@registry.tool(E, "list_dev_tasks", "Development tasks (upgrades, repairs, agents, extensions) and their status.")
def list_dev_tasks(a):
    from evolution import development
    return [{k: t[k] for k in ("id", "kind", "title", "status", "branch", "target", "attempts")} for t in development.tasks(30)]


@registry.tool(E, "show_dev_task", "Details, log and diff of a development task.", _p(["task_id"], task_id=I))
def show_dev_task(a):
    from evolution import development
    t = development.get_task(int(a["task_id"]))
    return {**t, "diff": development.task_diff(int(a["task_id"]))[:12000] if t.get("branch") else None}


def _touches_protected(args) -> bool:
    try:
        from evolution import autonomy, development
        t = development.get_task(int(args["task_id"]))
        return bool(autonomy.touches_protected((t.get("result") or {}).get("changed", [])))
    except Exception:
        return True


@registry.tool(E, "deploy_upgrade", "Deploy a validated development branch: staged tests, DB backup, merge, migrate, restart, health verification and automatic rollback.",
               _p(["task_id"], task_id=I), risk="dangerous", local_approval_only=_touches_protected)
def deploy_upgrade(a):
    from evolution import development
    return development.deploy_task(int(a["task_id"]))


@registry.tool(E, "recent_errors", "Recent application errors (tracebacks from logs, failed operations).")
def recent_errors(a):
    from evolution import repair
    return repair.recent_errors()


@registry.tool(E, "investigate_error", "Investigate an application error: locate the failing component, root cause, explanation and fix strategy (no changes).",
               _p(["error"], error=S))
def investigate_error(a):
    from evolution import repair
    return repair.investigate(a["error"])


@registry.tool(E, "repair_error", "Self-repair: generate a fix + regression test on an isolated branch, validate it; retries with different approaches.",
               _p(["error"], error=S), risk="moderate")
def repair_error(a):
    from evolution import repair
    return repair.repair(a["error"])


@registry.tool(E, "check_upgrades", "Check for available JARVIS updates on the configured channel (stable/beta/development) and extension updates.",
               _p(channel=S))
def check_upgrades(a):
    from evolution import extensions
    from updater.manager import updater
    st = updater.status(channel=a.get("channel"))
    st["extension_updates"] = [e["id"] for e in extensions.search()["extensions"] if e.get("update_available")]
    return st


@registry.tool(E, "development_history", "JARVIS's development memory (upgrades, agents, extensions, failures, repairs, decisions).",
               _p(kind=S, limit=I))
def development_history(a):
    from evolution import history
    return history.recent(int(a.get("limit") or 40), a.get("kind"))


@registry.tool(E, "autonomy_status", "Current autonomy mode and what it allows (read-only; only the owner can change it).")
def autonomy_status(a):
    from evolution import autonomy
    return autonomy.policy()


# ---------------------------------------------------------------- overnight error hunt
@registry.tool(E, "start_overnight_hunt", "Start an overnight error hunt: repeated cycles of diagnostics, dependency checks, the regression "
               "suite and self-repair (investigate always; prepare a fix only in autonomy modes that allow development) until the budget "
               "of hours runs out. Never deploys anything itself – fixes still need deploy_upgrade approval.",
               _p(hours={"type": "number"}), risk="moderate")
def start_overnight_hunt(a, ctx):
    from evolution import overnight
    try:
        return overnight.start(a.get("hours") or 8.0, requested_by=ctx.principal.username, source=ctx.principal.client)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}


@registry.tool(E, "hunt_status", "Status of the current or most recent overnight error hunt (cycles run, findings so far).")
def hunt_status(a):
    from evolution import overnight
    return overnight.status() or {"status": "none"}


@registry.tool(E, "stop_hunt", "Stop the currently running overnight error hunt.")
def stop_hunt(a):
    from evolution import overnight
    return overnight.stop()


# ---------------------------------------------------------------- security & performance audits
@registry.tool(E, "security_audit", "Audit the LIVE system's security posture: secret-looking patterns in tracked files (file:line and "
               "pattern name only, never the matched value), dependency CVEs if a scanner is installed, token/secrets file permissions, "
               "API route authentication coverage, and the autonomy/protected-paths safety rules. Distinct from the sandboxed scan of "
               "newly generated code done before every install.")
def security_audit(a):
    from evolution import security_audit as sa
    return sa.run()


@registry.tool(E, "performance_audit", "Audit JARVIS's own performance: its process RSS/thread/open-file counts with a trend across recent "
               "audits (not a single-sample guess), slow tool calls (over 1s average), and its own systemd services.")
def performance_audit(a):
    from evolution import performance_audit as pa
    return pa.run()


# ---------------------------------------------------------------- orchestration
@registry.tool(E, "delegate_to_agent", "Give a task to one specialist agent (uses only that agent's tools).",
               _p(["agent", "task"], agent=S, task=S))
def delegate_to_agent(a, ctx):
    from core.orchestration.delegation import delegate
    return delegate(a["agent"], a["task"], ctx.principal, conversation_id=ctx.conversation_id)


@registry.tool(E, "coordinate_agents", "Have several specialist agents work on one task in sequence, sharing findings, then summarise.",
               _p(["task", "agents"], task=S, agents=A))
def coordinate_agents(a, ctx):
    from core.orchestration.delegation import coordinate
    return coordinate(a["task"], a["agents"], ctx.principal, ctx.conversation_id)
