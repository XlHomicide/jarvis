"""AI-callable module administration tools (status, install, update, service control, self-test).

Installing/updating software is desktop-approval-only (like install_software); service control is moderate;
self-tests run real operations (they may toggle the HA self-test helper, call OpenAI, open example.com).
Enabling/disabling a module and changing its permissions are owner decisions in the Modules UI, not AI tools.
"""
from __future__ import annotations

from core.orchestration.registry import registry
from modules.manager import manager

registry.agent("modules", "Module manager", "Status, installation, updates and health of integrated modules.")

_IDS = {"type": "string", "description": "home-assistant | ollama | n8n | anythingllm | mem0 | openhands | whisper | browser-use"}


def _p(extra=None):
    return {"properties": {"module": _IDS, **(extra or {})}, "required": ["module"]}


@registry.tool("modules", "modules_status", "Status of the integrated modules: installed, configured, running, connected (health check), "
               "enabled, version, errors. Use refresh=true for a live check.",
               {"properties": {"module": _IDS, "refresh": {"type": "boolean"}}})
def modules_status(a):
    ids = [a["module"]] if a.get("module") else list(manager.modules)
    out = []
    for mid in ids:
        h = manager.health(mid, bool(a.get("refresh")))
        m = manager.get(mid)
        out.append({"id": mid, "name": m.name, "status": h["status"], "enabled": h["enabled"], "installed": h.get("installed"),
                    "configured": h.get("configured"), "running": h.get("running"), "connected": h.get("connected"),
                    "version": h.get("version"), "detail": h.get("error") or h.get("connected_detail"),
                    "configured_detail": h.get("configured_detail")})
    return out


@registry.tool("modules", "module_install", "Install a module's local software (downloads and installs; see its install plan). Desktop approval required.",
               _p(), risk="dangerous", local_approval_only=True)
def module_install(a, ctx=None):
    m = manager.get(a["module"])
    if not m.install_plan().get("supported"):
        raise ValueError(f"{m.name} has no automatic installer: {m.install_plan().get('notes')}")
    return manager.run_job(m.id, "install", ctx.principal if ctx else _system(), m.install)


@registry.tool("modules", "module_update", "Update a module's software to the latest version and verify it afterwards. Desktop approval required.",
               _p(), risk="dangerous", local_approval_only=True)
def module_update(a, ctx=None):
    m = manager.get(a["module"])

    def run(progress):
        before = manager.health(m.id, True)
        res = m.update(progress)
        after = manager.health(m.id, True)
        res["verified"] = after["operational"] or not before["operational"]
        progress(f"after update: {after['status']} ({after.get('connected_detail')})")
        if before["operational"] and not after["operational"]:
            raise RuntimeError(f"{m.name} was operational before the update but not after: {after.get('error') or after.get('connected_detail')}")
        return res
    return manager.run_job(m.id, "update", ctx.principal if ctx else _system(), run)


@registry.tool("modules", "module_service", "Start, stop or restart a module's local service.",
               _p({"action": {"type": "string", "enum": ["start", "stop", "restart"]}}), risk="moderate")
def module_service(a):
    m = manager.get(a["module"])
    res = getattr(m, a.get("action", "restart"))()
    manager.invalidate(m.id)
    return res


@registry.tool("modules", "module_selftest", "Run a module's real integration self-test (a harmless end-to-end operation) and report the result.",
               _p(), risk="moderate")
def module_selftest(a):
    m = manager.get(a["module"])
    ok, why = manager.available(m.id)
    if not ok:
        return {"ok": False, "detail": why}
    return run_selftest(m.id)


def run_selftest(mid: str) -> dict:
    import json
    import time
    from database.db import db, now
    m = manager.get(mid)
    t0 = time.time()
    try:
        res = m.selftest()
    except Exception as exc:
        res = {"ok": False, "detail": m.redact(f"{type(exc).__name__}: {exc}")}
    res["detail"] = m.redact(res.get("detail"))
    ms = int((time.time() - t0) * 1000)
    res["run_id"] = db.insert("test_runs", target=f"module:{mid}", target_kind="module", passed=1 if res.get("ok") else 0,
                              results=json.dumps([{"stage": "integration", "passed": bool(res.get("ok")), "detail": str(res.get("detail"))[:2000]}]),
                              duration_ms=ms, created_at=now())
    try:
        from evolution import history
        history.record("test_run", f"{m.name} integration self-test {'passed' if res.get('ok') else 'FAILED'}",
                       {"detail": res.get("detail")}, ref=f"module:{mid}", outcome="passed" if res.get("ok") else "failed")
    except Exception:
        pass
    return res


def _system():
    from security.auth import SYSTEM
    return SYSTEM


@registry.tool("modules", "modules_check_updates", "Check whether newer versions of the integrated modules are available upstream.")
def modules_check_updates(a):
    return manager.check_updates()
