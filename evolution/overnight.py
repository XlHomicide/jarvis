"""Overnight error hunt: a persistent maintenance mission that chains the pieces that already exist –
diagnostics, dependency checks, the regression suite and self-repair – with a budget, a deadline and a
report, instead of leaving the owner to run each one by hand. One mission at a time; state lives in the
database (``maintenance_hunts``), so it survives a JARVIS restart, and it is ticked forward from the
scheduler's own loop (core/scheduler/scheduler.py), the same way automations and workflows are, so it runs
without the dashboard open.

It never deploys anything itself: ``evolution.repair.repair`` already prepares a fix + regression test on an
isolated branch and nothing more; going live still goes through ``deploy_upgrade`` (approval; protected paths
are desktop-only), unchanged. Investigating an error is allowed in every autonomy mode; actually preparing a
fix only happens when the mode allows "develop" (modes 2 and 3) – in mode 4 ("Maintenance autonomy") the hunt
only investigates and reports, matching that mode's own "no code generation without the owner asking" rule.
"""
from __future__ import annotations

import json
import time

from database.db import db, now
from evolution import autonomy, history

CYCLE_INTERVAL_S = 10 * 60          # how often an active hunt does another unit of work
RESOURCE_RETRY_S = 2 * 60           # how soon to try again if the machine is under strain right now
MAX_ERRORS_PER_CYCLE = 3            # bounded, so one cycle can't spiral into a dozen AI-backed repairs


def _row(r: dict) -> dict:
    r = dict(r)
    if r.get("report"):
        try:
            r["report"] = json.loads(r["report"])
        except ValueError:
            pass
    return r


def active() -> dict | None:
    r = db.one("SELECT * FROM maintenance_hunts WHERE status='running' ORDER BY id DESC LIMIT 1")
    return _row(r) if r else None


def status() -> dict | None:
    r = db.one("SELECT * FROM maintenance_hunts ORDER BY id DESC LIMIT 1")
    return _row(r) if r else None


def history_list(limit: int = 20) -> list[dict]:
    return [_row(r) for r in db.query("SELECT * FROM maintenance_hunts ORDER BY id DESC LIMIT ?", (limit,))]


def start(hours: float = 8.0, requested_by: str | None = None, source: str | None = None) -> dict:
    autonomy.require("maintenance")
    if active():
        raise ValueError("An overnight hunt is already running – stop it first or wait for it to finish.")
    hours = max(0.25, min(float(hours), 16.0))
    t0 = now()
    hid = db.insert("maintenance_hunts", status="running", started_at=t0, deadline=t0 + hours * 3600,
                    budget_minutes=int(hours * 60), cycles=0, next_cycle_at=t0, requested_by=requested_by,
                    source=source, report=json.dumps({"cycles": []}))
    history.record("decision", f"Overnight error hunt started ({hours:.1f}h)", ref=f"hunt:{hid}", outcome="started")
    return status()


def stop() -> dict:
    h = active()
    if not h:
        return status() or {"status": "none"}
    _finish(h["id"], "stopped")
    history.record("decision", "Overnight error hunt stopped", ref=f"hunt:{h['id']}", outcome="stopped")
    return status()


def _finish(hid: int, final_status: str) -> None:
    db.update("maintenance_hunts", hid, status=final_status, finished_at=now())


def _resources_ok() -> tuple[bool, str]:
    from modules import resources
    mem = resources.mem_available_mb()
    if mem < resources.FLOOR_MB:
        return False, f"only {mem} MB free"
    saturated, _ = resources.io_saturated()
    if saturated:
        return False, "disk I/O is saturated right now"
    return True, "ok"


def tick(now_s: float | None = None) -> dict | None:
    """Called repeatedly by the scheduler. Does at most one bounded unit of work and returns; never blocks
    waiting for the whole mission – the mission's own deadline/cycle bookkeeping spans many ticks."""
    t = now_s if now_s is not None else time.time()
    h = active()
    if not h:
        return None
    if t >= h["deadline"]:
        _finish(h["id"], "completed")
        history.record("analysis", f"Overnight error hunt finished ({h['cycles']} cycle(s))", ref=f"hunt:{h['id']}", outcome="completed")
        return status()
    if t < (h.get("next_cycle_at") or 0):
        return None
    ok, reason = autonomy.in_maintenance_window()
    if not ok:
        db.update("maintenance_hunts", h["id"], next_cycle_at=t + CYCLE_INTERVAL_S)
        return None
    ok, reason = _resources_ok()
    if not ok:
        db.update("maintenance_hunts", h["id"], next_cycle_at=t + RESOURCE_RETRY_S)
        return None
    return _run_cycle(h)


def _run_cycle(h: dict) -> dict:
    from diagnostics import engine as diag
    from evolution import repair, testing
    from updater.manager import updater

    report = diag.run()
    deps = updater.check_dependencies()
    t0 = time.time()
    run = testing.record_run("jarvis-core", "core", [testing.run_core_suite()], t0)
    failing_diag = [c.get("key") for k, c in report["results"].items() if c.get("status") == "error"]
    errors = repair.recent_errors(limit=10)
    investigated, repaired, handled = [], [], 0
    can_develop = autonomy.policy().get("develop", False)
    for e in errors:
        if handled >= MAX_ERRORS_PER_CYCLE:
            break
        ref = repair.error_ref(e["text"])
        if history.has_ref(ref):
            continue  # already investigated (or repaired, or logged as environmental/unresolved) this run
        handled += 1
        try:
            diag_out = repair.investigate(e["text"])
        except Exception as exc:
            investigated.append({"id": e["id"], "error": str(exc)})
            continue
        investigated.append({"id": e["id"], "component": diag_out.get("component"), "is_code_bug": diag_out.get("is_code_bug")})
        if diag_out.get("is_code_bug") and can_develop:
            try:
                res = repair.repair(e["text"])
                repaired.append({"id": e["id"], "ok": res.get("ok"), "task_id": res.get("task_id")})
            except autonomy.NotAllowed:
                pass
            except Exception as exc:
                repaired.append({"id": e["id"], "ok": False, "error": str(exc)})
    cycle = {"ts": time.time(), "diagnostics_failed": failing_diag, "deps_consistent": deps["consistent"],
             "core_tests_passed": run["passed"], "investigated": investigated, "repaired": repaired}
    rep = dict(h.get("report") or {"cycles": []})
    rep["cycles"] = (rep.get("cycles") or []) + [cycle]
    db.update("maintenance_hunts", h["id"], cycles=h["cycles"] + 1, next_cycle_at=time.time() + CYCLE_INTERVAL_S,
              report=json.dumps(rep)[:200000])
    history.record("analysis", f"Overnight hunt cycle #{h['cycles'] + 1}: {len(investigated)} error(s) looked at, "
                   f"{sum(1 for r in repaired if r.get('ok'))} fix(es) prepared", ref=f"hunt:{h['id']}", outcome="cycle")
    return status()
