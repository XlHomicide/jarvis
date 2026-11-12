"""Secure terminal tools."""

from __future__ import annotations

import os
from typing import Any

from jarvis.ai.tools import RiskAssessment, ToolContext, ToolResult, tool
from jarvis.security.command_policy import Risk
from jarvis.services.terminal import TerminalService


def _cmd_risk(ctx: ToolContext, args: dict[str, Any]) -> RiskAssessment:
    a = ctx.app.command_policy.analyze(args.get("command", ""))
    where = f" (in {args['cwd']})" if args.get("cwd") else ""
    if a.interactive and not a.blocked:
        # never ask the user to approve something that cannot work in a captured session
        return RiskAssessment(Risk.BLOCKED, ["interactive program — it needs a real terminal; use open_terminal instead"],
                              f"run: {args.get('command', '')}")
    return RiskAssessment(a.risk, a.reasons, f"run: {args.get('command', '')}{where}")


@tool("run_command", "Execute a shell command (bash) and return its exit code and output. Every command is safety-analysed; "
      "risky ones need the user's approval. Interactive programs are refused — use open_terminal for those. The working "
      "directory persists per task (cd works across calls).", "terminal", Risk.LOW, risk_fn=_cmd_risk, timeout=3700,
      params={"command": "the exact shell command", "cwd": "working directory (optional)",
              "timeout_s": "max seconds before the command is killed"})
async def run_command(ctx: ToolContext, command: str, cwd: str | None = None, timeout_s: int | None = None) -> ToolResult:
    analysis = ctx.app.command_policy.analyze(command)
    if analysis.blocked:
        return ToolResult.fail("Blocked: " + "; ".join(analysis.reasons))
    if analysis.interactive:
        return ToolResult.fail("This is an interactive program and can't run in a captured session. Use open_terminal with "
                               "this command so the user can interact with it.", {"analysis": analysis.to_dict()})
    if cwd:
        cwd = os.path.expanduser(cwd)
        if not os.path.isdir(cwd):
            return ToolResult.fail(f"Working directory does not exist: {cwd}")
    term: TerminalService = ctx.app.terminal
    timeout = min(timeout_s or ctx.app.settings.current.security.command_timeout_s, 3600)
    session_key = ctx.task_id or ctx.request_id or "default"
    res = await term.run(command, cwd=cwd, timeout=timeout, task_id=ctx.task_id, agent=ctx.agent,
                         session_key=session_key, privileged=analysis.privileged)
    data = res.to_dict(max_chars=7000)
    data["risk"] = analysis.risk.label
    if analysis.privileged and TerminalService.needs_password(res):
        return ToolResult(False, error="This command needs your sudo password, which I never handle in the background. "
                          "Offer to open a terminal with the command (open_terminal) so the user can type the password.",
                          data=data, verified=False)
    if res.timed_out:
        return ToolResult(False, error=f"Command timed out after {timeout}s and was terminated.", data=data, verified=False)
    if res.cancelled:
        return ToolResult(False, error="Command was cancelled.", data=data, verified=False)
    ok = res.exit_code == 0
    summary = f"exit code {res.exit_code} in {res.duration:.1f}s"
    return ToolResult(ok, summary, data, error="" if ok else f"command failed with exit code {res.exit_code}", verified=ok)


@tool("analyze_command", "Security analysis of a shell command without running it (risk level, reasons, privilege, interactivity).",
      "terminal")
async def analyze_command(ctx: ToolContext, command: str) -> ToolResult:
    a = ctx.app.command_policy.analyze(command)
    return ToolResult(True, f"{a.risk.label} risk" + (f": {'; '.join(a.reasons[:3])}" if a.reasons else ""), a.to_dict())


@tool("list_running_commands", "Commands JARVIS is currently running, with recent output.", "terminal")
async def list_running_commands(ctx: ToolContext) -> ToolResult:
    rows = ctx.app.terminal.list_running()
    return ToolResult(True, f"{len(rows)} running", rows)


@tool("cancel_command", "Terminate one of JARVIS' own running commands by run_id.", "terminal", Risk.LOW, mutates=False)
async def cancel_command(ctx: ToolContext, run_id: str) -> ToolResult:
    ok = await ctx.app.terminal.cancel(run_id)
    return ToolResult(ok, "cancelled" if ok else "", error="" if ok else f"no running command {run_id}", verified=ok)


@tool("command_history", "Recently executed commands with exit codes.", "terminal")
async def command_history(ctx: ToolContext, limit: int = 20) -> ToolResult:
    return ToolResult(True, data=ctx.app.terminal.history[-max(1, min(limit, 200)):])
