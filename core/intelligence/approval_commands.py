"""Approve or deny pending requests by typing or saying it: "approve", "JARVIS, deny 41", "reject request 40".

Same approval system as the on-screen buttons (registry.decide): one request, one decision, recorded with how it was
given (text / voice / button). Strict on purpose – a message is a command only when it is *nothing but* an approval
phrase; anything else ("yes", "ok", "approve the plan and then…") goes to the AI as normal conversation. With several
requests waiting, a bare "approve" is refused and the owner is asked which one (never guessed).
Only the owner's own devices (desktop app, iPhone/web app) can approve this way – never a phone call, email,
automation or the AI itself (it has no tool that approves).
"""
from __future__ import annotations

import json
import re

BLOCKED_SOURCES = {"phone", "email", "sms", "automation", "telegram", "scheduler", "jarvis"}
_WAKE = r"(?:(?:hey|ok|okay)\s+)?jarvis\s*"
_APPROVE = r"(?:yes\s+)?(?:i\s+)?(?:approve|approved|accept|allow)"
_DENY = r"(?:no\s+)?(?:i\s+)?(?:deny|denied|reject|rejected|decline|declined|refuse)"
_OBJ = r"(?:\s+(?:it|that|this|the\s+request|request))?"
_NUM = r"(?:\s+(?:request\s+|number\s+|no\s*|#\s*)?(\d{1,7}))?"
_RX = re.compile(rf"^(?:{_WAKE})?(?:please\s+)?(?:(?P<a>{_APPROVE})|(?P<d>{_DENY})){_OBJ}{_NUM}(?:\s+please)?$")
_NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
              "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
              "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}


def _words_to_digits(s: str) -> str:
    """'approve forty one' -> 'approve 41' (speech recognition sometimes writes numbers as words)."""
    toks, out, i = s.split(), [], 0
    while i < len(toks):
        t = toks[i]
        if t in _TENS:
            v = _TENS[t]
            if i + 1 < len(toks) and toks[i + 1] in _NUM_WORDS and _NUM_WORDS[toks[i + 1]] < 10:
                v += _NUM_WORDS[toks[i + 1]]; i += 1
            out.append(str(v))
        elif t in _NUM_WORDS:
            out.append(str(_NUM_WORDS[t]))
        else:
            out.append(t)
        i += 1
    return " ".join(out)


def parse(text: str) -> tuple[bool, int | None] | None:
    """(approve?, request id or None) when the whole message is an approval command, else None."""
    s = (text or "").lower().strip()
    if len(s) > 60:
        return None
    s = s.replace("#", " # ")
    s = re.sub(r"[^\w#\s]", " ", s)               # punctuation: "JARVIS, approve." -> "jarvis approve"
    s = _words_to_digits(re.sub(r"\s+", " ", s).strip())
    m = _RX.match(s)
    if not m:
        return None
    num = m.group(m.lastindex) if m.lastindex and m.group(m.lastindex) and m.group(m.lastindex).isdigit() else None
    return bool(m.group("a")), int(num) if num else None


def _describe(ap: dict) -> str:
    params = ap["params"] if isinstance(ap["params"], dict) else json.loads(ap["params"] or "{}")
    p = ", ".join(f"{k}={v}" for k, v in params.items())
    return f"#{ap['id']} {ap['action'].replace('_', ' ')}" + (f" ({p[:80]})" if p else "")


def handle(text: str, principal, source: str | None, voice: bool) -> str | None:
    """Decide a pending request if ``text`` is an approval command; returns JARVIS's reply, or None (not a command)."""
    cmd = parse(text)
    if cmd is None:
        return None
    if principal.client not in ("desktop", "remote") or (source or "") in BLOCKED_SOURCES:
        return None                                  # never by phone call, message channels, automations or the AI
    from core.orchestration.registry import registry
    approve, aid = cmd
    word = "approve" if approve else "deny"
    pending = registry.pending()
    if aid is not None and not any(p["id"] == aid for p in pending):
        ap = registry.get_approval(aid)
        return f"Request #{aid} " + (f"is not waiting – it is already {ap['status']}." if ap else "does not exist.")
    if not pending:
        from database.db import db
        props = db.one("SELECT COUNT(*) AS n FROM proposals WHERE status='proposed'")
        extra = (" Evolution proposals are approved on the Evolution page." if props and props["n"] else "")
        return "There's nothing waiting for your approval." + extra
    if aid is None:
        if len(pending) > 1:
            listing = "; ".join(_describe(p) for p in pending[:6])
            return (f"{len(pending)} requests are waiting, so I won't guess which one: {listing}. "
                    f"Say or type “{word} {pending[0]['id']}” with the number you mean.")
        aid = pending[0]["id"]
    target = next((p for p in pending if p["id"] == aid), None)
    if target is None:
        ap = registry.get_approval(aid)
        return f"Request #{aid} " + (f"is not waiting – it is already {ap['status']}." if ap else "does not exist.")
    try:
        out = registry.decide(aid, approve, principal, via="voice" if voice else "text")
    except PermissionError as exc:
        return f"I can't take that approval from this device: {exc}"
    except ValueError as exc:
        return f"Not done: {exc}."
    if not approve:
        return f"Denied {_describe(target)}. I won't do it."
    res = out.get("result") or {}
    if res.get("ok"):
        return f"Approved {_describe(target)} – done."
    return f"Approved {_describe(target)}, but it failed: {res.get('error') or 'unknown error'}"
