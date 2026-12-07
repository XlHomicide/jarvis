"""JARVIS Tool Intelligence – a single read-only catalogue over every capability JARVIS can draw on.

The brief (section 10) asks for a central registry where every integrated tool carries: name, description, repository
URL, installed version, category, installation status, dependencies, configuration, capabilities, permissions, last
successful test and update status. Those facts already live across three existing systems; this module *composes* them
rather than duplicating them:

  * **AI tools** – the orchestrator registry (core/orchestration/registry.py): every tool an agent/the model can call,
    with its category (owning agent), permissions (risk + desktop-only approval) and current availability.
  * **Integrated modules** – the module manager (modules/manager.py): opt-in services with a repository, dedicated
    venv, installed version, status, configuration fields and dependency notes (HexStrike, n8n, Ollama, …).
  * **Installed tool binaries** – the OSINT and cybersecurity catalogues, each entry marked present/absent on the box.

It is strictly read-only and cheap: it reads cached module health (never forces a heavy refresh) and runs no tool."""
from __future__ import annotations

import shutil

from core.orchestration.registry import registry


def _risk_label(t) -> str:
    return t.risk if isinstance(t.risk, str) else "per-call"


def _tool_entry(t) -> dict:
    avail, why = t.is_available()
    local = t.local_approval_only if isinstance(t.local_approval_only, bool) else "per-call"
    return {"kind": "ai-tool", "name": t.name, "description": t.description, "category": t.agent,
            "permissions": {"risk": _risk_label(t), "desktop_only_approval": local},
            "installation_status": "available" if avail else "unavailable",
            "available": avail, "detail": why, "module": t.module, "extension": t.extension}


def _module_entry(mid: str, m, health: dict) -> dict:
    fields = []
    try:
        for f in getattr(m, "fields", []) or []:
            fields.append({"key": f.key, "label": getattr(f, "label", f.key), "kind": getattr(f, "kind", "string")})
    except Exception:
        pass
    tool_names = [t.name for t in registry.tools.values() if t.module == mid]
    return {"kind": "module", "id": mid, "name": getattr(m, "name", mid),
            "description": getattr(m, "description", ""), "repository": getattr(m, "homepage", "") or "",
            "installed_version": health.get("version"), "category": getattr(m, "agent", None) or "module",
            "installation_status": health.get("status"), "installed": bool(health.get("installed")),
            "enabled": bool(health.get("enabled")), "operational": bool(health.get("operational")),
            "dependencies": getattr(m, "requirements", "") or "",
            "configuration": fields, "capabilities": tool_names,
            "permissions": {"heavy_mb": getattr(m, "heavy_mb", None), "memory_max": getattr(m, "memory_max", None)},
            "last_checked": health.get("checked_at"), "detail": health.get("detail") or health.get("error")}


def _binary_entries() -> list[dict]:
    out: list[dict] = []
    try:
        from core import osint
        for t in osint.CATALOG.values():
            out.append({"kind": "binary", "name": t.name, "description": t.desc, "category": t.category,
                        "repository": t.repo, "binary": t.binary, "installed": bool(shutil.which(t.binary)),
                        "installation_status": "installed" if shutil.which(t.binary) else "not installed",
                        "source": "OSINT Centre",
                        "permissions": {"classification": "passive" if t.subject_kind != "username" else "research"}})
    except Exception:
        pass
    try:
        from core import hexstrike
        for t in hexstrike.CATALOG.values():
            b = getattr(t, "key", "")
            present = bool(shutil.which(b))
            out.append({"kind": "binary", "name": t.name, "description": getattr(t, "desc", ""),
                        "category": getattr(t, "category", "Security"), "repository": "",
                        "binary": b, "installed": present,
                        "installation_status": "installed" if present else "via HexStrike server",
                        "source": "Cybersecurity Centre",
                        "permissions": {"classification": getattr(t, "classification", "active")}})
    except Exception:
        pass
    return out


def catalogue() -> dict:
    """The full read-only tool catalogue: AI tools, integrated modules and installed tool binaries, plus a summary."""
    tools = [_tool_entry(t) for t in registry.tools.values()]

    modules = []
    try:
        from modules.manager import manager
        for mid, m in manager.modules.items():
            try:
                health = manager.health(mid)            # cached – never a forced heavy refresh
            except Exception as exc:
                health = {"status": "unknown", "error": str(exc), "enabled": getattr(m, "enabled", False)}
            modules.append(_module_entry(mid, m, health))
    except Exception:
        pass

    binaries = _binary_entries()
    agents = [{"key": a.key, "name": a.name, "description": a.description, "tool_count": len(a.tools)}
              for a in registry.agents.values()]

    summary = {
        "ai_tools": len(tools), "ai_tools_available": sum(1 for t in tools if t["available"]),
        "agents": len(agents),
        "modules": len(modules), "modules_installed": sum(1 for m in modules if m["installed"]),
        "modules_operational": sum(1 for m in modules if m["operational"]),
        "binaries": len(binaries), "binaries_installed": sum(1 for b in binaries if b["installed"]),
    }
    return {"summary": summary, "agents": agents, "modules": modules, "ai_tools": tools, "binaries": binaries}


__all__ = ["catalogue"]
