"""Permission policy, command validation and audit logging.

Every tool an agent can run declares a risk level:

  safe       – read-only (status, search, list). Runs immediately.
  moderate   – reversible changes (create folder, move to recycle bin, open app).
               Runs immediately for the desktop; remote clients need approval.
  dangerous  – destructive / privileged / external side-effects (shell commands,
               installing software, permanent deletion, phone calls, sending
               email, applying updates). Always requires explicit approval.
  forbidden  – never executed (e.g. financial transactions, rm -rf /).

Approvals are stored in the ``approvals`` table and shown on every client.
"""
from __future__ import annotations

import json
import re
import shlex
from typing import Any

from backend.services import kv
from database.db import db, now
from security.auth import Principal

RISK_ORDER = {"safe": 0, "moderate": 1, "dangerous": 2, "forbidden": 3}

# General command-approval autonomy (distinct from evolution.autonomy, which only governs JARVIS's
# self-development engine). Levels only ever affect "moderate" (reversible) actions. "dangerous" and
# "forbidden" always require explicit owner approval at every level – no level can waive that.
GENERAL_AUTONOMY_LEVELS = {
    "supervised": "Ask before a moderate action from a remote device (the original, most cautious behaviour).",
    "autonomous": "Run moderate (reversible) actions immediately from any device, without asking first. "
                  "Dangerous actions (shell commands, installs, deletions, privilege escalation, financial "
                  "operations, credentials, security settings) still always need your approval.",
    "full_autonomy": "Same as Autonomous. There is deliberately no level that waives approval for dangerous "
                      "actions – that floor is not configurable.",
}
GENERAL_AUTONOMY_ORDER = {"supervised": 0, "autonomous": 1, "full_autonomy": 2}


def general_autonomy_level() -> str:
    lvl = kv.get("general_autonomy_level", "supervised")
    return lvl if lvl in GENERAL_AUTONOMY_LEVELS else "supervised"


def set_general_autonomy_level(level: str) -> str:
    if level not in GENERAL_AUTONOMY_LEVELS:
        raise ValueError(f"Level must be one of {sorted(GENERAL_AUTONOMY_LEVELS)}")
    kv.set("general_autonomy_level", level)
    return level

# Commands that may run without approval from the desktop (read-only diagnostics).
READONLY_COMMANDS = {
    "ls", "pwd", "whoami", "id", "uname", "uptime", "df", "du", "free", "ps", "top", "cat", "head", "tail",
    "wc", "grep", "find", "which", "date", "hostname", "ip", "ss", "lsblk", "lscpu", "lsusb", "lspci",
    "systemctl", "journalctl", "docker", "git", "python3", "node", "npm", "pip", "env", "echo", "file", "stat",
    "nproc", "sensors", "ping", "dig", "nslookup", "curl", "tree",
}
# Sub-commands that turn an otherwise read-only tool into a mutating one.
MUTATING_SUBCOMMANDS = {
    "systemctl": {"start", "stop", "restart", "enable", "disable", "mask", "reload", "kill", "daemon-reload"},
    "docker": {"rm", "rmi", "kill", "stop", "start", "restart", "run", "exec", "prune", "pull", "build", "compose", "system", "volume", "network"},
    "git": {"push", "reset", "clean", "checkout", "rebase", "commit", "merge", "pull", "rm", "stash", "branch"},
    "pip": {"install", "uninstall"}, "npm": {"install", "uninstall", "publish", "run", "exec", "ci"},
    "curl": {"-X", "--data", "-d", "-T", "--upload-file", "-o", "-O"},
    "find": {"-delete", "-exec", "-execdir"},
    "python3": {"-c"}, "journalctl": {"--vacuum-size", "--vacuum-time", "--rotate"},
}
FORBIDDEN_PATTERNS = [
    r"\brm\s+-[a-z]*r[a-z]*f?\s+/(\s|$)", r"\brm\s+-[a-z]*f[a-z]*r\s+/(\s|$)", r"--no-preserve-root",
    r"\bmkfs(\.\w+)?\b", r"\bdd\s+.*of=/dev/(sd|nvme|mmcblk)", r":\(\)\s*\{\s*:\|:&\s*\};:", r"\bwipefs\b",
    r"\bfdisk\b|\bparted\b|\bsgdisk\b", r">\s*/dev/(sd|nvme)", r"\bchmod\s+-R\s+777\s+/(\s|$)",
    r"\bshred\b.*\s/dev/", r"/run/live/persistence",
]
SHELL_META = re.compile(r"[;&|`$<>]|\$\(")


def classify_command(command: str) -> tuple[str, str]:
    """Return (risk, reason) for a shell command line."""
    text = command.strip()
    if not text:
        return "forbidden", "Empty command"
    for pat in FORBIDDEN_PATTERNS:
        if re.search(pat, text):
            return "forbidden", f"Matches a protected pattern ({pat}); JARVIS will not run this."
    if re.search(r"(^|\s)(sudo|su|pkexec|doas)\s", " " + text):
        return "dangerous", "Privilege escalation requires approval."
    if SHELL_META.search(text):
        return "dangerous", "Uses shell operators (pipes, redirects, chaining) – requires approval."
    try:
        parts = shlex.split(text)
    except ValueError as exc:
        return "dangerous", f"Could not parse command: {exc}"
    prog = parts[0].rsplit("/", 1)[-1]
    if prog not in READONLY_COMMANDS:
        return "dangerous", f"'{prog}' is not on the read-only allowlist."
    bad = MUTATING_SUBCOMMANDS.get(prog, set())
    if any(p in bad for p in parts[1:]):
        return "dangerous", f"'{prog}' with a mutating option requires approval."
    return "safe", "Read-only command."


def needs_approval(risk: str, principal: Principal) -> bool:
    if risk == "safe":
        return False
    if risk == "moderate":
        if general_autonomy_level() in ("autonomous", "full_autonomy"):
            return False
        return not principal.is_local
    return True  # dangerous (forbidden never reaches execution) – no autonomy level waives this


def audit(principal: Principal, action: str, params: dict[str, Any] | None, status: str,
          result: Any = None, agent: str | None = None, risk: str | None = None) -> int:
    res = result if isinstance(result, str) else json.dumps(result, default=str)[:4000]
    return db.insert(
        "operations", actor=principal.username, source=principal.client, agent=agent, action=action,
        params=json.dumps(params or {}, default=str)[:4000], status=status, result=(res or "")[:4000],
        risk=risk, created_at=now(),
    )
