"""Notifications, backups, settings and speech tools."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from jarvis.ai.tools import RiskAssessment, ToolContext, ToolResult, tool
from jarvis.security.command_policy import Risk
from jarvis.security.secrets import redact_obj
from jarvis.services.files import human

AI_FORBIDDEN_SECTIONS = {"security", "remote", "server"}


@tool("notify", "Send a notification to the user (HUD + desktop popup).", "misc", Risk.LOW, mutates=False)
async def notify(ctx: ToolContext, title: str, body: str = "", level: Literal["info", "success", "warning", "error"] = "info") -> ToolResult:
    ctx.app.notifications.notify(title, body, level=level, category="assistant")
    return ToolResult(True, "notification sent", verified=True)


@tool("speak", "Say something out loud through the speakers (text-to-speech).", "misc", Risk.LOW, mutates=False, timeout=90)
async def speak(ctx: ToolContext, text: str) -> ToolResult:
    r = await ctx.app.voice.speak(text)
    return ToolResult(bool(r.get("ok")), f"spoken with {r.get('engine')}" if r.get("ok") else "", r, error=r.get("error", ""),
                      verified=r.get("ok"))


@tool("create_backup", "Back up JARVIS' database, settings and plugin configs (secrets are excluded).", "misc", Risk.LOW,
      mutates=True, timeout=300)
async def create_backup(ctx: ToolContext, label: str = "manual") -> ToolResult:
    r = await asyncio.to_thread(ctx.app.backups.create, label)
    return ToolResult(r["valid"], f"backup {r['path']} ({human(r['size'])}), validated={r['valid']}", r, verified=r["valid"])


@tool("list_backups", "List JARVIS data backups.", "misc")
async def list_backups(ctx: ToolContext) -> ToolResult:
    rows = ctx.app.backups.list()
    return ToolResult(True, f"{len(rows)} backup(s)", rows)


@tool("validate_backup", "Verify a backup's checksums and database integrity.", "misc", timeout=120)
async def validate_backup(ctx: ToolContext, name: str) -> ToolResult:
    try:
        r = await asyncio.to_thread(ctx.app.backups.validate, name)
    except FileNotFoundError as exc:
        return ToolResult.fail(f"backup not found: {exc}")
    return ToolResult(r["valid"], "valid" if r["valid"] else "INVALID", r, verified=r["valid"])


@tool("restore_backup", "Restore JARVIS data from a backup (a pre-restore backup is made first; restart required).", "misc",
      Risk.HIGH, timeout=300, summary=lambda a: f"restore JARVIS data from backup {a.get('name')}")
async def restore_backup(ctx: ToolContext, name: str) -> ToolResult:
    try:
        r = await asyncio.to_thread(ctx.app.backups.restore, name)
    except (FileNotFoundError, ValueError) as exc:
        return ToolResult.fail(str(exc))
    return ToolResult(r["integrity"] == "ok", "restored; restart JARVIS to reload everything", r, verified=r["integrity"] == "ok")


@tool("get_settings", "Read JARVIS settings (optionally one section).", "misc")
async def get_settings(ctx: ToolContext, section: str = "") -> ToolResult:
    data = ctx.app.settings.as_dict()
    if section:
        if section not in data:
            return ToolResult.fail(f"unknown section {section}; sections: {', '.join(data)}")
        data = {section: data[section]}
    return ToolResult(True, data=redact_obj(data))


def _settings_risk(ctx: ToolContext, args: dict[str, Any]) -> RiskAssessment:
    section = args.get("section", "")
    if section in AI_FORBIDDEN_SECTIONS:
        return RiskAssessment(Risk.BLOCKED, [f"the '{section}' settings can only be changed by you in the Settings panel"])
    return RiskAssessment(Risk.MEDIUM, ["changes JARVIS configuration"], f"set {section}: {args.get('values')}")


@tool("update_settings", "Change JARVIS settings in one section (not security/remote/server — those are user-only).", "misc",
      Risk.MEDIUM, risk_fn=_settings_risk)
async def update_settings(ctx: ToolContext, section: str, values: dict[str, Any]) -> ToolResult:
    if section in AI_FORBIDDEN_SECTIONS:
        return ToolResult.fail("not permitted")
    try:
        new = ctx.app.settings.update({section: values})
    except Exception as exc:
        return ToolResult.fail(f"invalid settings: {exc}")
    return ToolResult(True, f"{section} settings updated", redact_obj(getattr(new, section).model_dump()), verified=True)


@tool("list_notifications", "Recent notifications.", "misc")
async def list_notifications(ctx: ToolContext, unread_only: bool = False, limit: int = 20) -> ToolResult:
    return ToolResult(True, data=ctx.app.notifications.list(min(limit, 100), unread_only))


@tool("audit_log", "Read the security audit log (permission decisions and executed actions).", "misc")
async def audit_log(ctx: ToolContext, limit: int = 50, action: str = "", risk: str = "") -> ToolResult:
    return ToolResult(True, data=ctx.app.audit.list(min(limit, 500), 0, action, risk))
