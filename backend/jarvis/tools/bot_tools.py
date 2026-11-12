"""Discord bot management tools."""

from __future__ import annotations

from typing import Any

from jarvis.ai.tools import RiskAssessment, ToolContext, ToolResult, tool
from jarvis.security.command_policy import Risk
from jarvis.services.files import human


def _fmt(st: dict[str, Any]) -> str:
    extra = []
    if st.get("uptime_s"):
        h = st["uptime_s"] // 3600
        m = (st["uptime_s"] % 3600) // 60
        extra.append(f"up {h}h{m:02d}m")
    if st.get("memory_bytes"):
        extra.append(human(st["memory_bytes"]))
    return f"{st['name']}: {st['state']}" + (f" ({', '.join(extra)})" if extra else "")


@tool("list_bots", "Registered Discord bots and how each is controlled (systemd / docker / managed).", "bots")
async def list_bots(ctx: ToolContext) -> ToolResult:
    rows = ctx.app.bots.list()
    return ToolResult(True, f"{len(rows)} bot(s) registered", rows)


@tool("check_all_bots", "Check the real status of every registered bot (process + health check, uptime, CPU, memory, restarts).",
      "bots", timeout=120)
async def check_all_bots(ctx: ToolContext) -> ToolResult:
    rows = await ctx.app.bots.status_all()
    if not rows:
        return ToolResult(True, "No bots are registered yet. Use discover_bots to find bot projects on this laptop.", [])
    return ToolResult(True, "; ".join(_fmt(r) for r in rows), rows, verified=True)


@tool("bot_status", "Real status of one bot.", "bots")
async def bot_status(ctx: ToolContext, bot: str) -> ToolResult:
    try:
        st = await ctx.app.bots.status(bot)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    return ToolResult(True, _fmt(st), st, verified=True)


@tool("discover_bots", "Scan the laptop for Discord bot projects (py-cord/discord.py/nextcord), their venvs, .env files, "
      "systemd units, docker containers and running processes.", "bots", timeout=240)
async def discover_bots(ctx: ToolContext, roots: list[str] | None = None) -> ToolResult:
    s = ctx.app.settings.current.system
    r = await ctx.app.bots.discover(roots or s.project_scan_roots, s.project_scan_depth)
    return ToolResult(True, f"{len(r['bots'])} bot project(s) found", r)


@tool("register_bot", "Register a bot for management. Provide project_path (launch command auto-detected) and/or an existing "
      "systemd unit or docker container.", "bots", Risk.LOW, mutates=True)
async def register_bot(ctx: ToolContext, name: str, project_path: str = "", command: str = "", systemd_unit: str = "",
                       systemd_scope: str = "user", docker_container: str = "", log_path: str = "",
                       auto_restart: bool = False) -> ToolResult:
    try:
        b = ctx.app.bots.register(name, project_path, command or None, systemd_unit=systemd_unit, systemd_scope=systemd_scope,
                                  docker_container=docker_container, log_path=log_path, auto_restart=auto_restart)
    except (FileNotFoundError, ValueError) as exc:
        return ToolResult.fail(str(exc))
    if project_path:
        try:
            ctx.app.projects.register(name, project_path, description="Discord bot")
            ctx.app.refresh_protected_projects()
        except Exception:
            pass
    return ToolResult(True, f"registered bot {b['name']}", b, verified=True)


@tool("configure_bot", "Change a bot's management settings (auto_restart, start_on_launch, health check, log path, command).",
      "bots", Risk.LOW, mutates=True)
async def configure_bot(ctx: ToolContext, bot: str, auto_restart: bool | None = None, start_on_launch: bool | None = None,
                        log_path: str | None = None, command: str | None = None,
                        health: dict[str, Any] | None = None) -> ToolResult:
    try:
        b = ctx.app.bots.update(bot, auto_restart=auto_restart, start_on_launch=start_on_launch, log_path=log_path,
                                command=command, health=health)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    return ToolResult(True, f"updated {b['name']}", b)


def _bot_risk(action: str):
    def fn(ctx: ToolContext, args: dict[str, Any]) -> RiskAssessment:
        b = ctx.app.bots.get(args.get("bot", ""))
        if b and b.get("systemd_unit") and b.get("systemd_scope") == "system":
            return RiskAssessment(Risk.HIGH, ["system service requires root"], f"{action} bot {b['name']} (system unit)")
        return RiskAssessment(Risk.MEDIUM, [f"{action}s a bot process"], f"{action} bot {args.get('bot')}")
    return fn


@tool("start_bot", "Start a bot and verify it stays running.", "bots", Risk.MEDIUM, risk_fn=_bot_risk("start"), timeout=90)
async def start_bot(ctx: ToolContext, bot: str) -> ToolResult:
    try:
        r = await ctx.app.bots.start(bot)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    return ToolResult(r["ok"], r.get("summary", ""), r, error=r.get("error", ""), verified=r.get("verified"))


@tool("stop_bot", "Stop a bot and verify it stopped.", "bots", Risk.MEDIUM, risk_fn=_bot_risk("stop"), timeout=90)
async def stop_bot(ctx: ToolContext, bot: str) -> ToolResult:
    try:
        r = await ctx.app.bots.stop(bot)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    return ToolResult(r["ok"], r.get("summary", ""), r, error=r.get("error", ""), verified=r.get("verified"))


@tool("restart_bot", "Restart a bot and verify it comes back online.", "bots", Risk.MEDIUM, risk_fn=_bot_risk("restart"), timeout=150)
async def restart_bot(ctx: ToolContext, bot: str) -> ToolResult:
    try:
        r = await ctx.app.bots.restart(bot)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    return ToolResult(r["ok"], r.get("summary", ""), r, error=r.get("error", ""), verified=r.get("verified"))


@tool("bot_logs", "Recent log lines of a bot (journald, docker, or captured log file).", "bots")
async def bot_logs(ctx: ToolContext, bot: str, lines: int = 120) -> ToolResult:
    try:
        r = await ctx.app.bots.logs(bot, max(10, min(lines, 1000)))
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    return ToolResult(bool(r.get("lines")) or not r.get("error"), f"{len(r.get('lines', []))} lines from {r.get('source')}", r,
                      error=r.get("error", ""))


@tool("diagnose_bot", "Diagnose a bot: status, recognised error signatures in logs (401 token, DB lock, missing module, intents…), "
      "latest traceback, venv/.env checks and duplicate instances.", "bots", timeout=120)
async def diagnose_bot(ctx: ToolContext, bot: str) -> ToolResult:
    try:
        r = await ctx.app.bots.diagnose(bot)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    kinds = ", ".join(f["kind"] for f in r["findings"]) or "no known error signatures"
    return ToolResult(True, f"{r['bot']} is {r['status']['state']}; findings: {kinds}", r)


@tool("bot_events", "History of starts, stops, crashes and auto-restarts for a bot.", "bots")
async def bot_events(ctx: ToolContext, bot: str, limit: int = 30) -> ToolResult:
    try:
        return ToolResult(True, data=ctx.app.bots.events(bot, limit))
    except KeyError as exc:
        return ToolResult.fail(str(exc))
