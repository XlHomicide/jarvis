"""Development memory: everything JARVIS has done to itself, persisted across restarts.

Kinds: upgrade, module, agent_created, extension_installed, extension_removed, extension_updated,
extension_rollback, failed_change, repair, bug, proposal, test_run, decision, version, analysis.
"""
from __future__ import annotations

import json
from typing import Any

from core.events import bus
from database.db import db, now


def record(kind: str, title: str, details: Any = None, ref: str | None = None, outcome: str | None = None) -> int:
    hid = db.insert("dev_history", kind=kind, title=title[:300],
                    details=json.dumps(details, default=str)[:20000] if details is not None else None,
                    ref=ref, outcome=outcome, created_at=now())
    bus.publish("evolution.history", {"id": hid, "kind": kind, "title": title, "outcome": outcome})
    return hid


def recent(limit: int = 100, kind: str | None = None) -> list[dict]:
    if kind:
        rows = db.query("SELECT * FROM dev_history WHERE kind=? ORDER BY id DESC LIMIT ?", (kind, limit))
    else:
        rows = db.query("SELECT * FROM dev_history ORDER BY id DESC LIMIT ?", (limit,))
    for r in rows:
        try:
            r["details"] = json.loads(r["details"]) if r["details"] else None
        except ValueError:
            pass
    return rows


def has_ref(ref: str) -> bool:
    """Whether anything has already been recorded against this ref (e.g. an error already investigated)."""
    return db.one("SELECT 1 AS x FROM dev_history WHERE ref=? LIMIT 1", (ref,)) is not None


def failed_approaches(ref: str) -> list[str]:
    """Patch fingerprints that already failed for a given target (self-repair never repeats them)."""
    rows = db.query("SELECT details FROM dev_history WHERE kind='failed_change' AND ref=?", (ref,))
    out = []
    for r in rows:
        try:
            d = json.loads(r["details"] or "{}")
            if d.get("fingerprint"):
                out.append(d["fingerprint"])
        except ValueError:
            pass
    return out


def summary_for_planning(limit: int = 40) -> str:
    """Compact text of recent development history, given to the AI when planning improvements."""
    rows = recent(limit)
    return "\n".join(f"- [{r['kind']}] {r['title']} ({r['outcome'] or 'n/a'})" for r in rows) or "- (no history yet)"
