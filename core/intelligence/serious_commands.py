"""Serious Mode voice / text commands, answered instantly without an AI round-trip (like approvals and navigation):

  "JARVIS, Serious Mode." · "Enter Serious Mode" · "Serious Mode on"      → activate (spoken confirmation)
  "Serious Mode off" · "Normal Mode" · "exit Serious Mode"                → back to Normal Mode
  "Serious Mode status" · "Is Serious Mode on?"                            → status
  "Serious Mode settings"                                                   → status + opens the settings screen

A command at the start of a longer request ("JARVIS, Serious Mode. Build us a complete application tonight.") switches
the mode and hands the rest of the request to the AI, which then runs in the new mode."""
from __future__ import annotations

import re

_LEAD = r"^\s*(?:(?:hey|ok|okay)\s+)?(?:jarvis[\s,.:;!-]*)?"
_END = r"(?:\s*(?:please|now|jarvis))*\s*(?P<sep>[.!?,;:]+|\s*$|\s+(?=and\s|then\s))"
PATTERNS = [
    ("off", re.compile(_LEAD + r"(?:(?:switch|go|change|return|get)\s+(?:back\s+)?to\s+|back\s+to\s+|enter\s+|activate\s+)?normal\s+mode(?:\s+on)?" + _END, re.I)),
    ("off", re.compile(_LEAD + r"(?:(?:turn|switch)\s+off|exit|leave|disable|deactivate|end|stop|cancel)\s+(?:serious|sirius|serius|cereus)\s+mode" + _END, re.I)),
    ("off", re.compile(_LEAD + r"(?:serious|sirius|serius|cereus)\s+mode\s+off" + _END, re.I)),
    ("status", re.compile(_LEAD + r"(?:(?:serious|sirius|serius|cereus)\s+mode\s+status|is\s+(?:serious|sirius|serius|cereus)\s+mode\s+(?:on|active|enabled)\??|"
                          r"(?:what(?:'s| is)\s+the\s+)?(?:serious|sirius|serius|cereus)\s+mode\s+state)" + _END, re.I)),
    ("settings", re.compile(_LEAD + r"(?:open\s+|show\s+(?:me\s+)?)?(?:serious|sirius|serius|cereus)\s+mode\s+settings" + _END, re.I)),
    ("on", re.compile(_LEAD + r"(?:(?:enter|activate|engage|enable|start|switch\s+to|go\s+to|go\s+into|turn\s+on|use)\s+)?"
                      r"(?:serious|sirius|serius|cereus)\s+mode(?:\s+on)?" + _END, re.I)),
]


def parse(text: str) -> tuple[str, str] | None:
    """(action, rest of the request) or None."""
    t = (text or "").strip()
    for action, rx in PATTERNS:
        m = rx.match(t)
        if m:
            rest = t[m.end():].strip(" \t,.;:!-")
            rest = re.sub(r"^(?:and|then)\s+", "", rest, flags=re.I).strip()
            return action, rest
    return None


def handle(text: str, principal) -> tuple[str, str] | None:
    """Run the command. Returns (reply, rest) – rest is what's left for the AI ("" when the command was everything)."""
    p = parse(text)
    if not p:
        return None
    action, rest = p
    from core import serious_mode
    via = principal.client if principal.client in ("desktop", "remote") else "system"
    if action == "on":
        return serious_mode.activate(principal.username, via)["message"], rest
    if action == "off":
        return serious_mode.deactivate(principal.username, via)["message"], rest
    if action == "settings":
        from core.events import bus
        bus.publish("ui.command", {"client": via, "action": "open", "app": "ai-models", "route": "settings"})
        return serious_mode.describe() + " Opening Serious Mode settings.", rest
    return serious_mode.describe(), rest
