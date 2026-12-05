"""Persistent long-term memory shared by every interface."""
from __future__ import annotations

import re

from core.events import bus
from database.db import db, now

KINDS = {"fact", "preference", "instruction", "project", "person", "note"}
_STOP = set("the a an and or to of in on for is are was be it this that with my me i you your at as by from".split())


def add(content: str, kind: str = "fact", tags: str = "", source: str = "chat", pinned: bool = False) -> dict:
    kind = kind if kind in KINDS else "fact"
    dup = db.one("SELECT id FROM memories WHERE lower(content)=lower(?)", (content.strip(),))
    if dup:
        return get(dup["id"])
    mid = db.insert("memories", kind=kind, content=content.strip(), tags=tags, pinned=int(pinned), source=source,
                    created_at=now(), updated_at=now())
    m = get(mid)
    bus.publish("memory.changed", {"action": "add", "memory": m})
    return m


def get(mid: int) -> dict | None:
    return db.one("SELECT * FROM memories WHERE id=?", (mid,))


def update(mid: int, **fields) -> dict | None:
    allowed = {k: v for k, v in fields.items() if k in {"content", "kind", "tags", "pinned"} and v is not None}
    if allowed:
        if "pinned" in allowed:
            allowed["pinned"] = int(bool(allowed["pinned"]))
        db.update("memories", mid, **allowed, updated_at=now())
        bus.publish("memory.changed", {"action": "update", "id": mid})
    return get(mid)


def delete(mid: int) -> bool:
    n = db.execute("DELETE FROM memories WHERE id=?", (mid,))
    bus.publish("memory.changed", {"action": "delete", "id": mid})
    return bool(n)


def search(query: str = "", kind: str | None = None, limit: int = 200) -> list[dict]:
    sql, params = "SELECT * FROM memories WHERE 1=1", []
    if query:
        sql += " AND (content LIKE ? OR tags LIKE ?)"
        params += [f"%{query}%", f"%{query}%"]
    if kind:
        sql += " AND kind=?"
        params.append(kind)
    sql += " ORDER BY pinned DESC, updated_at DESC LIMIT ?"
    params.append(limit)
    return db.query(sql, params)


def relevant_memories(text: str, limit: int = 15) -> list[dict]:
    """Pinned memories + instructions/preferences + keyword matches for the current request."""
    words = {w for w in re.findall(r"[a-z0-9]{3,}", (text or "").lower()) if w not in _STOP}
    rows = db.query("SELECT * FROM memories ORDER BY updated_at DESC LIMIT 500")
    scored = []
    for r in rows:
        c = r["content"].lower()
        score = 10 * r["pinned"] + (3 if r["kind"] in ("instruction", "preference") else 0)
        score += sum(2 for w in words if w in c)
        if score:
            scored.append((score, r))
    scored.sort(key=lambda x: -x[0])
    return [r for _, r in scored[:limit]]
