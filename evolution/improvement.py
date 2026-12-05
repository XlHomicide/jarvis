"""Autonomous improvement engine + development roadmap.

``collect_evidence`` gathers only *measured* data (errors, failures, timings, test results,
static analysis, dependency status, capability gaps, development history). The AI ranks
improvements strictly from that evidence; anything not measured is reported as such.
"""
from __future__ import annotations

import json
import re
import time
from collections import Counter

from core.config import ROOT_DIR, settings
from core.events import bus
from database.db import db, now
from evolution import autonomy, history

PROPOSAL_FIELDS = ("title", "description", "reason", "benefit", "plan", "modules", "dependencies", "permissions",
                   "security_impact", "testing", "complexity", "risk", "priority", "evidence")


def _log_errors(limit_lines: int = 20000) -> dict:
    f = settings.log_dir / "jarvis.log"
    if not f.exists():
        return {"available": False}
    lines = f.read_text(errors="replace").splitlines()[-limit_lines:]
    errs = Counter()
    tracebacks = 0
    for i, l in enumerate(lines):
        if " ERROR " in l or " CRITICAL " in l:
            errs[re.sub(r"\d+", "N", l.split(": ", 1)[-1])[:160]] += 1
        if l.startswith("Traceback"):
            tracebacks += 1
    return {"available": True, "lines_scanned": len(lines), "top_errors": errs.most_common(8), "tracebacks": tracebacks}


def collect_evidence(include_dependencies: bool = True) -> dict:
    since = time.time() - 7 * 86400
    ev: dict = {"collected_at": time.time(), "window_days": 7}
    ev["tool_errors"] = db.query(
        "SELECT action, COUNT(*) AS n, MAX(result) AS example FROM operations WHERE status='error' AND created_at>? "
        "GROUP BY action ORDER BY n DESC LIMIT 10", (since,))
    ev["agent_performance"] = db.query(
        "SELECT agent, tool, COUNT(*) AS runs, SUM(status='error') AS errors, ROUND(AVG(duration_ms)) AS avg_ms, MAX(duration_ms) AS max_ms "
        "FROM agent_runs WHERE created_at>? GROUP BY agent, tool HAVING runs>0 ORDER BY avg_ms DESC LIMIT 15", (since,))
    ev["refused_or_rejected"] = db.query(
        "SELECT action, status, COUNT(*) AS n FROM operations WHERE status IN ('refused','rejected') AND created_at>? GROUP BY action, status", (since,))
    ev["failed_tests"] = [{"target": r["target"], "kind": r["target_kind"], "failed": [s["stage"] + ": " + s["detail"] for s in json.loads(r["results"]) if not s["passed"]]}
                          for r in db.query("SELECT * FROM test_runs WHERE passed=0 ORDER BY id DESC LIMIT 5")]
    ev["log_errors"] = _log_errors()
    try:
        from modules import manager as _mm
        ev["modules"] = [{"id": mid, "name": m.name, "enabled": m.enabled, "status": h["status"],
                          "detail": h.get("error") or h.get("connected_detail"),
                          "update_available": m.cfg("latest_known") if hasattr(m, "cfg") else None}
                         for mid, m in _mm.modules.items() for h in [_mm.health(mid)]]
    except Exception as exc:
        ev["modules"] = f"unavailable: {exc}"
    # live micro-benchmarks (actually measured now)
    from memory.store import relevant_memories
    t0 = time.perf_counter(); relevant_memories("network files project update", 15); mem_ms = (time.perf_counter() - t0) * 1000
    ev["measured"] = {"memory_retrieval_ms": round(mem_ms, 2),
                      "memory_count": db.one("SELECT COUNT(*) AS n FROM memories")["n"],
                      "db_size_mb": round(settings.db_path.stat().st_size / 2**20, 2) if settings.db_path.exists() else None,
                      "voice_latency": "not measured (no instrumentation yet)",
                      "ui_responsiveness": "not measured (no instrumentation yet)"}
    usage = db.query("SELECT purpose, COUNT(*) AS calls, SUM(prompt_tokens) AS prompt, SUM(completion_tokens) AS completion "
                     "FROM api_usage WHERE created_at>? GROUP BY purpose", (since,))
    ev["openai_usage"] = usage
    from agents.developer_agent import analyse_code
    sa = analyse_code({})
    kinds = Counter(i["kind"] for i in sa["issues"])
    ev["static_analysis"] = {"files": sa["files_checked"], "issue_counts": dict(kinds),
                             "examples": [f"{i['file']}:{i['line']} {i['kind']} {i['msg']}" for i in sa["issues"] if i["kind"] != "todo"][:12]}
    from evolution.capabilities import discover, report
    discover()
    rep = report()
    ev["capabilities"] = {"summary": {k: {"total": v["total"], "active": v["active"], "inactive": v["other"][:8]} for k, v in rep["summary"].items()},
                          "untested_tools": rep["untested_tools"][:40], "coverage": rep["coverage"], "limitations": rep["limitations"]}
    if include_dependencies:
        try:
            from updater.manager import updater
            d = updater.check_dependencies()
            ev["dependencies"] = {"consistent": d["consistent"], "outdated": [f"{o['name']} {o['version']}→{o['latest_version']}" for o in d["outdated"]][:20]}
        except Exception as exc:
            ev["dependencies"] = {"error": str(exc)}
    ev["development_history"] = history.summary_for_planning(25)
    ev["existing_proposals"] = [f"#{p['id']} {p['title']} ({p['status']})" for p in db.query("SELECT id, title, status FROM proposals ORDER BY id DESC LIMIT 30")]
    return ev


def create_proposal(p: dict, source: str = "jarvis") -> dict:
    fields = {k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in p.items() if k in PROPOSAL_FIELDS}
    if "delivery" in p:
        ev = json.loads(fields.get("evidence") or "{}") if isinstance(fields.get("evidence"), str) and fields["evidence"].startswith("{") else {"evidence": fields.get("evidence")}
        ev["delivery"] = p["delivery"]
        fields["evidence"] = json.dumps(ev)
    pid = db.insert("proposals", **fields, status="proposed", source=source, created_at=now(), updated_at=now())
    history.record("proposal", f"Proposal #{pid}: {p.get('title')}", {"priority": p.get("priority"), "risk": p.get("risk")},
                   ref=f"proposal:{pid}", outcome="proposed")
    bus.publish("evolution.proposal", {"id": pid, "action": "created"})
    return get_proposal(pid)


def get_proposal(pid: int) -> dict:
    r = db.one("SELECT * FROM proposals WHERE id=?", (pid,))
    if not r:
        raise KeyError(f"Proposal #{pid} not found")
    for k in ("modules", "dependencies", "permissions", "testing", "evidence"):
        try:
            r[k] = json.loads(r[k]) if r[k] and r[k][:1] in "[{" else r[k]
        except (ValueError, TypeError):
            pass
    return r


def proposals(status: str | None = None) -> list[dict]:
    revisit_due()
    rows = db.query("SELECT id FROM proposals" + (" WHERE status=?" if status else "") + " ORDER BY "
                    "CASE status WHEN 'proposed' THEN 0 WHEN 'approved' THEN 1 WHEN 'in_development' THEN 2 ELSE 3 END, priority, id DESC",
                    (status,) if status else ())
    return [get_proposal(r["id"]) for r in rows]


def decide(pid: int, decision: str, by: str, revisit_days: int | None = None) -> dict:
    if decision not in ("approved", "rejected", "postponed"):
        raise ValueError("decision must be approved, rejected or postponed")
    revisit = time.time() + (revisit_days or 14) * 86400 if decision == "postponed" else None
    db.execute("UPDATE proposals SET status=?, decided_by=?, decided_at=?, revisit_after=?, updated_at=? WHERE id=?",
               (decision, by, now(), revisit, now(), pid))
    p = get_proposal(pid)
    history.record("decision", f"Proposal #{pid} {decision} by {by}", ref=f"proposal:{pid}", outcome=decision)
    bus.publish("evolution.proposal", {"id": pid, "action": decision})
    return p


def revisit_due() -> list[int]:
    due = db.query("SELECT id FROM proposals WHERE status='postponed' AND revisit_after IS NOT NULL AND revisit_after<?", (now(),))
    for r in due:
        db.execute("UPDATE proposals SET status='proposed', revisit_after=NULL, updated_at=? WHERE id=?", (now(), r["id"]))
        history.record("proposal", f"Proposal #{r['id']} returned for review (postponement expired)", ref=f"proposal:{r['id']}", outcome="revisit")
    return [r["id"] for r in due]


ANALYSIS_SYSTEM = """You are JARVIS's self-improvement analyst. You receive MEASURED evidence about JARVIS.
Rules:
- Base every proposal on specific evidence items and cite them in "evidence" (quote the numbers/messages given).
- Never invent measurements. If something (e.g. voice latency) is listed as "not measured", you may propose adding instrumentation, but must not claim it is slow.
- Do not duplicate existing proposals.
- Rank by usefulness vs. risk. priority 1 = do first.
Return JSON {"proposals": [{"title", "description", "reason", "benefit", "plan", "modules": [paths or "extension"], "dependencies": [],
"permissions": [], "security_impact", "testing": [str], "complexity": "low|medium|high", "risk": "low|medium|high", "priority": 1-5,
"evidence": [str], "delivery": "core_change|extension|agent|configuration"}], "observations": str}"""


def analyse(count: int = 5, focus: str = "") -> dict:
    autonomy.require("analyse")
    ev = collect_evidence()
    from evolution.development import ai_json
    out = ai_json(f"Find the {count} most valuable improvements for JARVIS{(' focusing on ' + focus) if focus else ''}.\n\nEvidence:\n"
                  + json.dumps(ev, default=str)[:60000], ANALYSIS_SYSTEM, "self-analysis", 8000)
    created = []
    for p in sorted(out.get("proposals", []), key=lambda x: x.get("priority", 5))[:count]:
        created.append(create_proposal(p, source="self-analysis"))
    history.record("analysis", f"Self-analysis produced {len(created)} proposals", {"observations": out.get("observations")},
                   outcome="completed")
    return {"proposals": [{"id": p["id"], "title": p["title"], "priority": p["priority"], "risk": p["risk"],
                           "complexity": p["complexity"], "benefit": p["benefit"], "evidence": p["evidence"]} for p in created],
            "observations": out.get("observations"),
            "evidence_summary": {"tool_errors": len(ev["tool_errors"]), "failed_tests": len(ev["failed_tests"]),
                                 "log_errors": ev["log_errors"].get("top_errors", [])[:3], "measured": ev["measured"]}}


def implement(pid: int) -> dict:
    """Start development of an approved proposal (core change or extension/agent)."""
    p = get_proposal(pid)
    if p["status"] not in ("approved", "in_development"):
        raise ValueError(f"Proposal #{pid} must be approved first (status: {p['status']})")
    ev = p["evidence"] if isinstance(p["evidence"], dict) else {}
    delivery = ev.get("delivery", "core_change")
    db.execute("UPDATE proposals SET status='in_development', updated_at=? WHERE id=?", (now(), pid))
    goal = f"{p['title']}: {p['description']}\nPlan: {p['plan']}\nTesting: {p['testing']}"
    if delivery == "agent":
        from evolution.factory import build_agent
        res = build_agent(goal, spec=ev.get("agent_spec"), proposal_id=pid)
    elif delivery == "extension":
        from evolution.factory import build_extension
        res = build_extension(goal, proposal_id=pid)
    else:
        from evolution.development import prepare_core_change
        mods = [m for m in (p["modules"] or []) if isinstance(m, str) and (ROOT_DIR / m).is_file()]
        res = prepare_core_change(goal, mods or None, proposal_id=pid)
    if not res.get("ok"):
        db.execute("UPDATE proposals SET status='approved', updated_at=? WHERE id=?", (now(), pid))
    return res


def roadmap() -> dict:
    ps = proposals()
    groups: dict[str, list] = {}
    for p in ps:
        groups.setdefault(p["status"], []).append({"id": p["id"], "title": p["title"], "priority": p["priority"],
                                                   "risk": p["risk"], "complexity": p["complexity"]})
    return {"by_status": groups, "total": len(ps)}
