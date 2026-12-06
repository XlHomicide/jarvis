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
