"""TERMINAL TOOLS – JARVIS works in its OWN terminal session ("JARVIS (AI)" tab); it can read and explain any session's output but
never types into yours. Commands are gated by the same risk rules as run_command (chains judged part by part, sudo/destructive
needs approval). Interactive prompts (passwords) are never answered by JARVIS."""
from __future__ import annotations

from core import terminal
from core.orchestration.registry import registry
from security.execution_prefs import classify_with_autonomy

S = "system"
STR = {"type": "string"}


def _p(required=(), **props):
    return {"type": "object", "properties": props, "required": list(required)}


def _risk(a):
    return classify_with_autonomy(a.get("command", ""))


def _escalates(a) -> bool:
    import re
    return bool(re.search(r"(^|[\s;&|(`])(sudo|su|pkexec|doas|run0)(\s|$)", a.get("command", "")))


@registry.tool(S, "terminal_run", "Run one command in JARVIS's own real terminal session (a separate 'JARVIS (AI)' tab – it never types into the owner's terminals). "
               "Defaults to the project directory of the owner's current terminal. Returns the real output and exit code. Use for installs, builds, tests, git, python/node.",
               _p(["command"], command=STR, cwd=STR, timeout={"type": "integer", "description": "seconds, max 900"}),
               risk=_risk, local_approval_only=_escalates)
def terminal_run(a):
    return terminal.ai_run(a["command"], a.get("cwd"), int(a.get("timeout") or 120))


@registry.tool(S, "terminal_sessions", "List open terminal sessions (id, owner user/ai, title, directory, running program).")
def terminal_sessions(a):
    return terminal.list_sessions()


@registry.tool(S, "terminal_read", "Read the recent output of a terminal session (read-only; works for the owner's sessions too). Use it to see errors the owner is facing.",
               _p(session_id={"type": "integer"}, lines={"type": "integer"}))
def terminal_read(a):
    sid = a.get("session_id")
    if sid is None:
        live = [s for s in terminal.list_sessions() if s["alive"] and s["owner"] == "user"] or [s for s in terminal.list_sessions() if s["alive"]]
        if not live:
            raise terminal.TerminalError("No terminal is open.")
        sid = live[0]["id"]
    return terminal.read(int(sid), int(a.get("lines") or 60))


@registry.tool(S, "terminal_diagnose", "Find error lines in a terminal's recent output and explain the likely cause, a fix and whether retrying is safe.",
               _p(session_id={"type": "integer"}))
def terminal_diagnose(a):
    sid = a.get("session_id")
    if sid is None:
        live = [s for s in terminal.list_sessions() if s["alive"]]
        if not live:
            raise terminal.TerminalError("No terminal is open.")
        sid = live[0]["id"]
    return terminal.diagnose(int(sid))
