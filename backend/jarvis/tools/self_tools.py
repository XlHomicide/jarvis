"""Self-improvement tools: JARVIS reviewing, patching and rolling back itself."""

from __future__ import annotations

from typing import Any

from jarvis.ai.tools import RiskAssessment, ToolContext, ToolResult, tool
from jarvis.security.command_policy import Risk


@tool("jarvis_version", "JARVIS version, install location, git state.", "self")
async def jarvis_version(ctx: ToolContext) -> ToolResult:
    v = await ctx.app.updater.version_info()
    return ToolResult(True, f"JARVIS {v['version']} ({v.get('describe', 'no git')})", v)


@tool("check_for_updates", "Check the git remote for newer JARVIS versions.", "self", timeout=120)
async def check_for_updates(ctx: ToolContext) -> ToolResult:
    r = await ctx.app.updater.check_updates()
    if not r.get("ok"):
        return ToolResult.fail(r.get("error", "check failed"))
    return ToolResult(True, f"{r['behind']} new commit(s) available" if r["behind"] else "JARVIS is up to date", r, verified=True)


@tool("self_review", "Run JARVIS' own static analysis, duplicate detection, TODO scan and regression tests over its codebase.", "self",
      timeout=1000)
async def self_review(ctx: ToolContext) -> ToolResult:
    r = await ctx.app.updater.self_review()
    return ToolResult(True, f"tests: {r['tests']['summary']}; static issues: {r['static_analysis']['count']}; "
                            f"syntax errors: {len(r['syntax']['errors'])}", r)


@tool("run_self_tests", "Run JARVIS' regression test suite and report the real result.", "self", timeout=1000)
async def run_self_tests(ctx: ToolContext) -> ToolResult:
    r = await ctx.app.updater.run_tests()
    return ToolResult(r["ok"], r["summary"], {"exit_code": r["exit_code"], "output_tail": r["output"][-5000:]},
                      error="" if r["ok"] else "tests failed", verified=r["ok"])


@tool("propose_patch", "Propose a change to JARVIS' own code as a unified diff (paths relative to the JARVIS root, e.g. "
      "backend/jarvis/...). Stored for review — nothing is applied.", "self", Risk.LOW, mutates=True)
async def propose_patch(ctx: ToolContext, title: str, description: str, diff: str) -> ToolResult:
    try:
        u = ctx.app.updater.propose(title, description, diff, author=ctx.agent)
    except (ValueError, PermissionError) as exc:
        return ToolResult.fail(str(exc))
    ctx.app.bus.publish("update.proposed", {"id": u["id"], "title": u["title"]})
    ctx.app.notifications.notify("Update proposed", f"{u['title']} ({len(u['files'])} file(s)) — review in the Update Centre.",
                                 category="updates")
    return ToolResult(True, f"proposal {u['id']} saved ({'CRITICAL runtime' if u['critical'] else 'non-critical'})",
                      {k: u[k] for k in ("id", "title", "files", "critical", "status")}, verified=True)


@tool("list_updates", "Proposed/applied/rolled-back JARVIS updates.", "self")
async def list_updates(ctx: ToolContext) -> ToolResult:
    return ToolResult(True, data=ctx.app.updater.list())


def _apply_risk(ctx: ToolContext, args: dict[str, Any]) -> RiskAssessment:
    u = ctx.app.updater.get(args.get("update_id", ""))
    if not u:
        return RiskAssessment(Risk.MEDIUM, ["unknown update"])
    risk = Risk.HIGH if u["critical"] else Risk.MEDIUM
    return RiskAssessment(risk, ["modifies JARVIS' critical runtime" if u["critical"] else "modifies JARVIS code"],
                          f"apply update '{u['title']}' to {', '.join(u['files'][:6])}")


@tool("apply_update", "Apply a proposed JARVIS update: backup → checkpoint → apply → syntax check → regression tests → automatic "
      "rollback on failure. Requires approval.", "self", Risk.MEDIUM, risk_fn=_apply_risk, timeout=1200)
async def apply_update(ctx: ToolContext, update_id: str) -> ToolResult:
    try:
        r = await ctx.app.updater.apply(update_id)
    except (KeyError, ValueError) as exc:
        return ToolResult.fail(str(exc))
    ctx.app.bus.publish("update.status", {"id": update_id, "status": r["status"]})
    if not r["ok"]:
        ctx.app.notifications.notify("Update failed", r.get("error", ""), level="error", category="updates")
    return ToolResult(r["ok"], r.get("summary", r.get("status", "")), r, error=r.get("error", ""), verified=r["ok"])


@tool("rollback_update", "Roll back an applied JARVIS update (latest if no id).", "self", Risk.MEDIUM, timeout=120,
      summary=lambda a: f"roll back update {a.get('update_id') or '(latest)'}")
async def rollback_update(ctx: ToolContext, update_id: str | None = None) -> ToolResult:
    r = await ctx.app.updater.rollback(update_id)
    return ToolResult(r["ok"], f"rolled back {r.get('rolled_back')}" if r["ok"] else "", r, error=r.get("error", ""), verified=r["ok"])
