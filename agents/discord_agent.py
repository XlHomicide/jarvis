"""DISCORD AGENT – create and manage generated Discord bot projects. The bot token can never be set or read through
the AI tools: it is entered by the owner in the Discord Bot Creator and stored encrypted."""
from __future__ import annotations

from core import discord_bots as bots
from core import discord_templates as T
from core.orchestration.registry import registry

D = "discord"
STR = {"type": "string"}


def _p(required=(), **props):
    return {"type": "object", "properties": props, "required": list(required)}


@registry.tool(D, "discord_list_bots", "List the Discord bot projects (language, features, running state, whether a token is saved).")
def discord_list_bots(a):
    return {"bots": bots.list_bots(), "available_features": T.FEATURES}


@registry.tool(D, "discord_create_bot", "Generate a new, working Discord bot project (python = discord.py, javascript = discord.js).",
               _p(["name", "language"], name=STR, language={"type": "string", "enum": ["python", "javascript"]},
                  features={"type": "array", "items": {"type": "string", "enum": list(T.FEATURES)}},
                  description=STR, prefix=STR), risk="moderate")
def discord_create_bot(a):
    return bots.create(a["name"], a["language"], a.get("features") or [], a.get("description") or "", a.get("prefix") or "!")


@registry.tool(D, "discord_check_bot", "Syntax-check every file of a bot project with the real interpreter.", _p(["slug"], slug=STR))
def discord_check_bot(a):
    return bots.check(a["slug"])


@registry.tool(D, "discord_install_bot_deps", "Install a bot project's dependencies (own venv / node_modules).", _p(["slug"], slug=STR),
               risk="dangerous")
def discord_install_bot_deps(a):
    return bots.install_deps(a["slug"])


@registry.tool(D, "discord_start_bot", "Start a bot (needs its token saved by the owner and dependencies installed).", _p(["slug"], slug=STR),
               risk="moderate")
def discord_start_bot(a):
    return bots.start(a["slug"])


@registry.tool(D, "discord_stop_bot", "Stop a running bot.", _p(["slug"], slug=STR), risk="moderate")
def discord_stop_bot(a):
    return bots.stop(a["slug"])


@registry.tool(D, "discord_bot_logs", "Recent log lines of a bot (token redacted).", _p(["slug"], slug=STR, lines={"type": "integer"}))
def discord_bot_logs(a):
    return bots.logs(a["slug"], int(a.get("lines") or 100))
