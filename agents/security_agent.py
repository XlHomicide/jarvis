"""SECURITY AGENT – the Security Centre's tools. Reading is safe; every fix is privileged (approval at the computer or
with Face ID) and none runs automatically."""
from __future__ import annotations

from core import security_centre as sc
from core.orchestration.registry import registry

SEC = "security"


@registry.tool(SEC, "security_overview", "Security check of this computer and JARVIS: exposed services, SSH, firewall, failed logins, "
               "sudo, updates, file permissions, Tailscale Funnel, Face ID – with a score and suggested fixes.")
def security_overview(a):
    return sc.overview(fresh=True)


@registry.tool(SEC, "security_events", "Security timeline: root (sudo) use, SSH logins and failures, JARVIS sign-ins and approval decisions.",
               {"type": "object", "properties": {"days": {"type": "integer"}}})
def security_events(a):
    return sc.events(int(a.get("days") or 7), 100)


@registry.tool(SEC, "audit_log", "JARVIS's audit log of actions (who/what/when, risk, source device), optionally filtered.",
               {"type": "object", "properties": {"risk": {"type": "string", "enum": ["safe", "moderate", "dangerous"]},
                                                 "source": {"type": "string", "enum": ["desktop", "remote", "api", "voice"]},
                                                 "query": {"type": "string"}, "limit": {"type": "integer"}}})
def audit_log(a):
    return sc.audit(int(a.get("limit") or 50), a.get("risk"), a.get("source"), a.get("query"))


@registry.tool(SEC, "security_disable_service", "Stop a system service now and disable it at boot (e.g. an SSH or web server you don't use). "
               "Privileged – always needs the owner's approval.",
               {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
               risk="dangerous", local_approval_only=True)
def security_disable_service(a):
    return sc.disable_service(a["name"])


@registry.tool(SEC, "security_fix_permissions", "Make JARVIS's configuration, secrets and data owner-only (chmod 600/700).", risk="dangerous")
def security_fix_permissions(a):
    return sc.fix_permissions()


@registry.tool(SEC, "security_accept_finding", "Mark a Security Centre finding as intended (by its key from security_overview, e.g. "
               "'port-80' for a web server that serves the owner's site), with the reason. It stays listed but no longer lowers the score.",
               {"type": "object", "properties": {"key": {"type": "string"}, "reason": {"type": "string"}}, "required": ["key", "reason"]},
               risk="moderate")
def security_accept_finding(a):
    return sc.accept(a["key"], a["reason"])


@registry.tool(SEC, "security_unaccept_finding", "Count a previously accepted Security Centre finding again.",
               {"type": "object", "properties": {"key": {"type": "string"}}, "required": ["key"]})
def security_unaccept_finding(a):
    return sc.unaccept(a["key"])
