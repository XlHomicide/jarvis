"""Cybersecurity agent – authorized security testing through HexStrike, under JARVIS's scope/approval controls.

Tools that only report status, manage scope or control the service are always present. Tools that actually run security
tools or assessments are registered through the module manager, so they are hidden and refused whenever the HexStrike
service is not operational. Risk: passive tools are safe; active scans are moderate (they run on the desktop but need
approval from a remote device) and only ever touch in-scope targets; adding a target to scope and starting/stopping the
service are moderate and desktop-only. No credential-attack, persistence, destructive or exploit tool is exposed."""
from __future__ import annotations

from core import hexstrike
from core.orchestration.registry import registry

CY = "cyber"
S = {"type": "string"}


def _p(req, **props):
    return {"type": "object", "properties": props, "required": req}


def _tool_risk(a):
    t = hexstrike.CATALOG.get(a.get("tool", ""))
    if not t:
        return "safe", "Unknown tool (will be refused)."
    if t.classification == "passive":
        return "safe", f"Passive {t.category} ({t.name})."
    return "moderate", f"{t.name} actively probes the target ({t.category}); in-scope targets only."


# ------------------------------------------------------------- always available: status, scope, service control
@registry.tool(CY, "cyber_status", "Cybersecurity status: whether the HexStrike service is installed/running, the approved "
               "target scope, how many tools are available, and recent runs.", _p([]))
def cyber_status(a):
    ok, why = hexstrike.operational()
    return {"operational": ok, "detail": why, "scope": hexstrike.scope(), "tool_count": len(hexstrike.CATALOG),
            "recent_runs": hexstrike.runs(8)}


@registry.tool(CY, "cyber_tools", "List the security tools JARVIS can run, grouped by category, with their classification "
               "(passive/active) and whether the service is reachable. Credential attacks and destructive tools are not offered.", _p([]))
def cyber_tools(a):
    return hexstrike.discover()


@registry.tool(CY, "cyber_scope", "Show the approved target scope (hosts, domains, CIDRs). Active scanning is only allowed "
               "against these targets and this machine.", _p([]))
def cyber_scope(a):
    return {"scope": hexstrike.scope(),
            "note": "This machine (loopback) is always in scope. Everything else must be added explicitly."}


@registry.tool(CY, "cyber_add_target", "Add a host, domain, IP or CIDR to the approved security-testing scope. Only add systems "
               "the owner owns or has explicit written permission to test.", _p(["target"], target=S),
               risk=lambda a: ("moderate", f"Authorises active security testing against {a.get('target')!r}."))
def cyber_add_target(a):
    try:
        return {"scope": hexstrike.add_target(a["target"])}
    except hexstrike.ScopeError as exc:
        return {"error": str(exc)}


@registry.tool(CY, "cyber_remove_target", "Remove a target from the approved security-testing scope.", _p(["target"], target=S))
def cyber_remove_target(a):
    return {"scope": hexstrike.remove_target(a["target"])}


@registry.tool(CY, "cyber_service", "Start, stop or restart the HexStrike cybersecurity service (loopback only). The module must be "
               "installed first (JARVIS → Modules).", _p(["action"], action={"type": "string", "enum": ["start", "stop", "restart", "status"]}),
               risk=lambda a: ("safe", "Service status.") if a.get("action") == "status" else
                              ("moderate", f"{a.get('action', 'control')}s the local HexStrike service."),
               local_approval_only=lambda a: a.get("action") != "status")
def cyber_service(a, ctx):
    from modules.manager import manager
    m = manager.get(hexstrike.MODULE_ID)
    action = a["action"]
    if action == "status":
        return manager.health(hexstrike.MODULE_ID, refresh=True)
    if not m.enabled and action in ("start", "restart"):
        m.set_enabled(True)
    return getattr(m, action)()


@registry.tool(CY, "investigate_cve", "Explain a CVE: what it is, affected software, severity and remediation, using the AI model "
               "(stronger model + independent review under Serious Mode). Passive – runs no tools.", _p(["cve"], cve=S))
def investigate_cve(a):
    from core.intelligence import engine
    cve = a["cve"].strip()
    system = ("You are a vulnerability analyst. Explain the CVE factually: affected products and versions, the weakness, "
              "CVSS/severity if known, exploitation status, and concrete remediation. If you are not certain of details "
              "for a recent CVE, say so rather than inventing specifics.")
    return {"cve": cve, "analysis": engine.complete(f"Explain {cve}.", purpose="cve_lookup", system=system, max_tokens=900)}
