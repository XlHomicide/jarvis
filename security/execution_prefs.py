"""Owner-configurable autonomy preferences for the local desktop only.

JARVIS already runs every read-only ("safe") command without asking, and every reversible ("moderate") action
immediately on the desktop (security/policy.py docstring). The one category that still interrupts the owner on
every single run, even locally, is a *mutating subcommand* of an otherwise-trusted program – e.g. "npm install",
"git push", "docker build". This module lets the owner mark specific ones of those as pre-approved ("remember my
execution preferences"), so they run without a prompt from then on – without touching anything else.

What this can never relax, by design (security requirement: never silently disable protection):
  * FORBIDDEN_PATTERNS (rm -rf /, mkfs, dd of=/dev/sd*, fork bombs, …) – always refused, no override exists.
  * privilege escalation (sudo/su/pkexec/doas/run0) – always desktop-approved, never auto-approved.
  * shell metacharacters (pipes, redirects, chaining, command substitution) – always needs approval.
  * anything from a remote client (iPhone/web) – preferences only ever apply to the local desktop principal;
    security.policy.needs_approval() still requires approval for non-local principals regardless.
"""
from __future__ import annotations

import re
import shlex

from backend.services import kv
from security.policy import FORBIDDEN_PATTERNS, MUTATING_SUBCOMMANDS, SHELL_META, classify_command

PREF_KEY = "autonomy_auto_approve"   # list[str] of "prog:subcommand", e.g. "git:push"


def _valid_keys() -> set[str]:
    return {f"{prog}:{sub}" for prog, subs in MUTATING_SUBCOMMANDS.items() for sub in subs}


def categories() -> list[dict]:
    """Every category that can be pre-approved, and whether the owner currently has it enabled."""
    allowed = set(kv.get(PREF_KEY, []))
    return [{"key": key, "program": key.split(":", 1)[0], "subcommand": key.split(":", 1)[1],
             "auto_approved": key in allowed} for key in sorted(_valid_keys())]


def set_auto_approved(key: str, on: bool) -> list[str]:
    valid = _valid_keys()
    if key not in valid:
        raise ValueError(f"Unknown execution category '{key}'.")
    allowed = set(kv.get(PREF_KEY, []))
    if on:
        allowed.add(key)
    else:
        allowed.discard(key)
    kv.set(PREF_KEY, sorted(allowed))
    return sorted(allowed)


# One-click preset: ordinary, local, reversible-by-git/venv development operations. Deliberately excludes anything that
# publishes, deletes history or touches other machines (git push/reset/clean/rm, npm publish, docker, curl uploads).
PRESETS = {
    "development": ["npm:install", "npm:ci", "npm:run", "pip:install", "git:commit", "git:pull", "git:checkout", "git:stash",
                    "git:branch", "git:merge"],
}


def apply_preset(name: str, on: bool = True) -> list[str]:
    if name not in PRESETS:
        raise ValueError(f"Unknown preset '{name}'.")
    allowed = set(kv.get(PREF_KEY, []))
    (allowed.update if on else allowed.difference_update)(PRESETS[name])
    kv.set(PREF_KEY, sorted(allowed))
    return sorted(allowed)


_RISK_ORDER = {"safe": 0, "moderate": 1, "dangerous": 2, "forbidden": 3}


def _split_chain(command: str) -> list[str] | None:
    """Split on ``&&``, ``||``, ``;`` and ``|`` that are outside quotes. None if the command uses anything else that makes
    a shell command unpredictable (redirects, backticks, $(), background &, heredocs, unbalanced quotes)."""
    parts, cur, quote, i = [], [], None, 0
    while i < len(command):
        c = command[i]
        if quote:
            cur.append(c)
            if c == quote:
                quote = None
            elif c == "\\" and quote == '"' and i + 1 < len(command):
                cur.append(command[i + 1]); i += 1
            elif quote == '"' and (c == "`" or command[i:i + 2] == "$("):
                return None
        elif c in "'\"":
            quote = c; cur.append(c)
        elif c in "`<>" or command[i:i + 2] == "$(":
            return None
        elif command[i:i + 2] in ("&&", "||"):
            parts.append("".join(cur)); cur = []; i += 1
        elif c in ";|":
            parts.append("".join(cur)); cur = []
        elif c == "&" or c == "\n":
            return None
        else:
            cur.append(c)
        i += 1
    if quote:
        return None
    parts.append("".join(cur))
    parts = [p.strip() for p in parts]
    return parts if all(parts) else None


def classify_with_autonomy(command: str) -> tuple[str, str]:
    """Risk of a command line. A chain (``a && b; c | d``) is judged part by part and is exactly as risky as its riskiest
    part; sudo, redirects, command substitution and forbidden patterns are never relaxed. ``cd`` is treated as safe
    (it only changes where the following parts run)."""
    text = command.strip()
    for pat in FORBIDDEN_PATTERNS:
        if re.search(pat, text):
            return _classify_single(text)                    # the base classifier reports the protected pattern
    segs = _split_chain(text)
    if segs is None or len(segs) == 1:
        return _classify_single(text)
    worst, why = "safe", "Every part of the chain is read-only."
    for seg in segs:
        if seg.split()[0] == "cd" and len(seg.split()) <= 2:
            continue
        risk, reason = _classify_single(seg)
        if _RISK_ORDER[risk] > _RISK_ORDER[worst]:
            worst, why = risk, f"'{seg}': {reason}"
        if risk == "forbidden":
            break
    return worst, why


def _classify_single(command: str) -> tuple[str, str]:
    """Like security.policy.classify_command, but downgrades a 'dangerous' verdict to 'moderate' (still local-only,
    still audited) when the exact mutating-subcommand category has been pre-approved by the owner. Any other reason
    for "dangerous" (forbidden pattern, sudo, shell metacharacters, unknown program) is returned unchanged."""
    risk, reason = classify_command(command)
    if risk != "dangerous":
        return risk, reason
    # A pre-approved category may only waive the "mutating subcommand" reason. If the command is also gated for any
    # other reason – shell operators/redirects/substitution, privilege escalation – nothing is relaxed.
    if SHELL_META.search(command) or re.search(r"(^|\s)(sudo|su|pkexec|doas|run0)\s", " " + command):
        return risk, reason
    try:
        parts = shlex.split(command.strip())
    except ValueError:
        return risk, reason
    if not parts:
        return risk, reason
    prog = parts[0].rsplit("/", 1)[-1]
    bad = MUTATING_SUBCOMMANDS.get(prog, set())
    hit = next((p for p in parts[1:] if p in bad), None)
    if not hit:
        return risk, reason   # not a mutating-subcommand match (sudo / shell-meta / unknown program): never relaxed
    key = f"{prog}:{hit}"
    if key in set(kv.get(PREF_KEY, [])):
        return "moderate", f"{reason} Auto-approved by your execution preferences for '{key}' (desktop only)."
    return risk, reason
