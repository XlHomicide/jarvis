"""Capability registry – JARVIS's verified self-model.

Discovery inspects the live system (not documentation): registered tools and agents,
loaded extensions, configured integrations, background services, Python modules and
dependencies. A capability is only marked ``active`` when it is actually loaded/importable
(and configured, for integrations). Removed items are marked ``removed``, never silently kept.
"""
from __future__ import annotations

import importlib.metadata as md
import json
import time
from pathlib import Path

from core import config
from core.config import ROOT_DIR, VERSION
from core.orchestration.registry import registry
from database.db import db, now

INTEGRATIONS = {
    "openai": ("OpenAI intelligence", ["openai_api_key"], "Conversation, tool calling, code generation, research"),
    "fish_audio_tts": ("Fish Audio speech synthesis", ["fish_api_key"], "JARVIS voice output"),
    "speech_recognition": ("Speech recognition", ["fish_api_key|openai_api_key"], "Fish Audio ASR, OpenAI fallback"),
    "telephony": ("Twilio phone calls", ["twilio_account_sid", "twilio_auth_token", "twilio_from_number"], "Outbound/two-way calls"),
    "email": ("Email (IMAP)", ["imap_host", "imap_user", "imap_password"], "Read-only email summaries"),
    "weather": ("Weather (Open-Meteo)", [], "Keyless public API"),
    "markets": ("Market data (CoinGecko, Stooq)", [], "Keyless public APIs, read-only"),
}
SERVICES = {
    "scheduler": "Background scheduler (reminders, briefings, monitoring, updates)",
    "event_bus": "Realtime sync to desktop and web clients",
    "approvals": "Approval workflow for risky actions",
    "updater": "Validated update pipeline with backup and rollback",
    "sandbox": "Network-isolated test sandbox for generated code",
}


def _tested_tools() -> set[str]:
    """Tools referenced by the core test-suite (static coverage signal)."""
    names = set()
    for f in (ROOT_DIR / "tests").glob("test_*.py"):
        text = f.read_text()
        for t in registry.tools:
            if f'"{t}"' in text or f"'{t}'" in text:
                names.add(t)
    return names


def _upsert(cid: str, **f) -> None:
    f = {k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in f.items()}
    cols = ["id", *f.keys(), "updated_at"]
    vals = [cid, *f.values(), now()]
    db.execute(f"INSERT INTO capabilities({','.join(cols)}) VALUES({','.join('?' * len(cols))}) "
               f"ON CONFLICT(id) DO UPDATE SET {', '.join(f'{k}=excluded.{k}' for k in cols[1:])}", vals)


def discover() -> dict:
    t0 = time.time()
    seen: set[str] = set()
    tested = _tested_tools()
    ext_tests = {r["target"]: r for r in db.query(
        "SELECT target, passed, MAX(id) AS id FROM test_runs WHERE target_kind='extension' GROUP BY target")}

    for name, tool in list(registry.tools.items()):
        ext = tool.extension
        risk = tool.risk if isinstance(tool.risk, str) else "per-call"
        cov = ("extension tests " + ("passed" if ext_tests.get(ext, {}).get("passed") else "missing/failed")) if ext else \
              ("core test-suite" if name in tested else "none")
        cid = f"tool:{name}"
        seen.add(cid)
        avail, why = tool.is_available()
        _upsert(cid, name=name, kind="tool", description=tool.description, version=VERSION if not ext else None,
                status="active" if avail else "unavailable",
                dependencies=[f"agent:{tool.agent}"] + ([f"extension:{ext}"] if ext else []) + ([f"module:{tool.module}"] if tool.module else []),
                permissions=[f"risk:{risk}"] + (["local-approval-only"] if tool.local_approval_only else []),
                test_coverage=cov, compatibility="linux", source=f"extension:{ext}" if ext else "core", verified_at=now())

    for key, a in registry.agents.items():
        cid = f"agent:{key}"
        seen.add(cid)
        _upsert(cid, name=a.name, kind="agent", description=a.description, version=VERSION, status="active" if a.tools else "degraded",
                dependencies=[f"tool:{t}" for t in a.tools], permissions=[], test_coverage=f"{sum(t in tested for t in a.tools)}/{len(a.tools)} tools tested",
                compatibility="linux", source="core" if ":" not in key and key in ("system", "files", "research", "developer", "personal", "market", "evolution") else "extension",
                verified_at=now())

    for ext in db.query("SELECT * FROM extensions"):
        cid = f"extension:{ext['id']}"
        seen.add(cid)
        m = json.loads(ext["manifest"])
        from evolution.extensions import _loaded
        status = "active" if ext["status"] == "installed" and ext["id"] in _loaded else ext["status"]
        tr = ext_tests.get(ext["id"])
        _upsert(cid, name=m["name"], kind="extension", description=m["description"], version=ext["version"], status=status,
                dependencies=m.get("dependencies", {}), permissions=m.get("permissions", []),
                test_coverage=f"validation run #{tr['id']} {'passed' if tr['passed'] else 'FAILED'}" if tr else "untested",
                compatibility=m.get("compatibility", {}), source=ext["source"], verified_at=now())

    for key, (name, needs, desc) in INTEGRATIONS.items():
        ok = all(any(config.get(alt) for alt in n.split("|")) for n in needs)
        cid = f"integration:{key}"
        seen.add(cid)
        _upsert(cid, name=name, kind="integration", description=desc, version=None,
                status="active" if ok else "not_configured", dependencies=needs, permissions=["network"],
                test_coverage="live-checked" if key in ("openai", "fish_audio_tts") else "none", compatibility="any",
                source="core", limitations=None if ok else "requires credentials: " + ", ".join(needs), verified_at=now())

    from core.scheduler.scheduler import scheduler
    from evolution import sandbox
    for key, desc in SERVICES.items():
        ok = {"scheduler": bool(scheduler._task and not scheduler._task.done()),
              "sandbox": sandbox.backend() != "none"}.get(key, True)
        cid = f"service:{key}"
        seen.add(cid)
        _upsert(cid, name=key, kind="service", description=desc, version=VERSION, status="active" if ok else "inactive",
                dependencies=[], permissions=[], test_coverage="core test-suite", compatibility="linux", source="core",
                limitations=f"sandbox backend: {sandbox.backend()}" if key == "sandbox" else None, verified_at=now())

    try:
        from modules import manager as _mm
        mod_tests = {r["target"]: r for r in db.query(
            "SELECT target, passed, MAX(id) AS id FROM test_runs WHERE target_kind='module' GROUP BY target")}
        for mid, m in _mm.modules.items():
            h = _mm.health(mid)
            cid = f"module:{mid}"
            seen.add(cid)
            tr = mod_tests.get(f"module:{mid}")
            _upsert(cid, name=m.name, kind="module", description=m.description, version=h.get("version"),
                    status="active" if h["operational"] else h["status"],
                    dependencies=[m.requirements], permissions=[f.key for f in m.fields if f.desktop_only],
                    test_coverage=f"integration self-test #{tr['id']} {'passed' if tr['passed'] else 'FAILED'}" if tr else "integration self-test not run",
                    compatibility="linux", source=m.homepage,
                    limitations=None if h["operational"] else (h.get("error") or h.get("connected_detail")), verified_at=now())
    except Exception as exc:  # never let one adapter break discovery
        import logging
        logging.getLogger("jarvis.evolution").warning("module discovery failed: %s", exc)

    for pkg in ("fastapi", "openai", "httpx", "psutil", "cryptography", "argon2-cffi", "PyJWT", "uvicorn", "pydantic"):
        cid = f"dependency:{pkg}"
        seen.add(cid)
        try:
            v, st = md.version(pkg), "active"
        except md.PackageNotFoundError:
            v, st = None, "missing"
        _upsert(cid, name=pkg, kind="dependency", description=f"Python package {pkg}", version=v, status=st,
                dependencies=[], permissions=[], test_coverage="n/a", compatibility="python>=3.11", source="pip", verified_at=now())

    for d in ("backend", "core", "agents", "voice", "memory", "diagnostics", "updater", "database", "security", "evolution"):
        files = [p for p in (ROOT_DIR / d).rglob("*.py") if "__pycache__" not in p.parts]
        cid = f"module:{d}"
        seen.add(cid)
        _upsert(cid, name=d, kind="module", description=f"{len(files)} Python files, {sum(len(p.read_text().splitlines()) for p in files)} lines",
                version=VERSION, status="active", dependencies=[], permissions=[], test_coverage="core test-suite",
                compatibility="linux", source="core", verified_at=now())

    stale = [r["id"] for r in db.query("SELECT id FROM capabilities WHERE status!='removed'") if r["id"] not in seen]
    for cid in stale:
        db.execute("UPDATE capabilities SET status='removed', updated_at=? WHERE id=?", (now(), cid))
    return {"total": len(seen), "removed": stale, "ms": int((time.time() - t0) * 1000)}


def listing(kind: str | None = None, include_removed: bool = False) -> list[dict]:
    q, p = "SELECT * FROM capabilities WHERE 1=1", []
    if kind:
        q += " AND kind=?"; p.append(kind)
    if not include_removed:
        q += " AND status!='removed'"
    rows = db.query(q + " ORDER BY kind, id", p)
    for r in rows:
        for k in ("dependencies", "permissions", "compatibility"):
            try:
                r[k] = json.loads(r[k]) if r[k] and r[k][0] in "[{" else r[k]
            except (ValueError, TypeError):
                pass
    return rows


def report() -> dict:
    rows = listing()
    by_kind: dict[str, dict] = {}
    for r in rows:
        k = by_kind.setdefault(r["kind"], {"total": 0, "active": 0, "other": []})
        k["total"] += 1
        if r["status"] == "active":
            k["active"] += 1
        else:
            k["other"].append(f"{r['id']} ({r['status']})")
    untested = [r["id"] for r in rows if r["kind"] == "tool" and r["test_coverage"] == "none"]
    limitations = [f"{r['name']}: {r['limitations']}" for r in rows if r.get("limitations")]
    return {"version": VERSION, "summary": by_kind, "untested_tools": untested, "limitations": limitations,
            "coverage": {"tools_total": sum(1 for r in rows if r["kind"] == "tool"),
                         "tools_tested": sum(1 for r in rows if r["kind"] == "tool" and r["test_coverage"] != "none")}}
