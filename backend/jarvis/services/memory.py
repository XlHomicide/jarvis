"""Long-term memory store (SQLite FTS5) with secret filtering and retention."""

from __future__ import annotations

import json
import re
import time
from typing import Any

from jarvis.core.db import Database
from jarvis.security.secrets import find_secrets

KINDS = ("fact", "preference", "project", "decision", "command", "error_resolution", "location", "bot",
         "task", "episodic", "note")

STOPWORDS = set("""a an the and or but if then else for to of in on at by with from as is are was were be been it this
that these those i me my you your we our they them what which who whom how why when where can could should would will
shall do does did done please jarvis hey ok okay just about into out up down over again""".split())


class SecretRefused(ValueError):
    pass


class MemoryStore:
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _fts_query(text: str) -> str:
        words = [w for w in re.findall(r"[A-Za-z0-9_]{2,}", text.lower()) if w not in STOPWORDS]
        words = list(dict.fromkeys(words))[:16]
        return " OR ".join(f'"{w}"*' for w in words)

    def add(self, content: str, kind: str = "fact", project: str = "", tags: list[str] | str = "",
            importance: int = 3, source: str = "user", pinned: bool = False,
            expires_in_days: float | None = None) -> dict[str, Any]:
        content = (content or "").strip()
        if not content:
            raise ValueError("memory content is empty")
        if len(content) > 4000:
            raise ValueError("memory content too long (max 4000 characters)")
        secrets = find_secrets(content)
        if secrets:
            raise SecretRefused(
                "This looks like it contains a credential (" + ", ".join(secrets) + "). Secrets are never stored in "
                "memory — use Settings → Credentials, which encrypts them.")
        if kind not in KINDS:
            kind = "note"
        tag_str = ",".join(tags) if isinstance(tags, list) else (tags or "")
        importance = max(1, min(5, int(importance)))
        now = time.time()
        # de-duplicate: identical or near-identical content updates the existing memory
        existing = self.db.query_one("SELECT * FROM memories WHERE lower(content)=lower(?) AND project=?", (content, project))
        if existing:
            self.db.execute("UPDATE memories SET updated_at=?, importance=MAX(importance, ?), kind=? WHERE id=?",
                            (now, importance, kind, existing["id"]))
            return {**self.get(existing["id"]), "deduplicated": True}  # type: ignore[dict-item]
        expires = now + expires_in_days * 86400 if expires_in_days else None
        cur = self.db.execute(
            "INSERT INTO memories(kind, content, project, tags, importance, source, pinned, created_at, updated_at, expires_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (kind, content, project or "", tag_str, importance, source, 1 if pinned else 0, now, now, expires),
        )
        return self.get(cur.lastrowid)  # type: ignore[return-value]

    def get(self, memory_id: int) -> dict[str, Any] | None:
        return self.db.query_one("SELECT * FROM memories WHERE id=?", (memory_id,))

    def update(self, memory_id: int, **fields: Any) -> dict[str, Any]:
        allowed = {"content", "kind", "project", "tags", "importance", "pinned", "expires_at"}
        sets, params = [], []
        for k, v in fields.items():
            if k not in allowed or v is None:
                continue
            if k == "content":
                if find_secrets(str(v)):
                    raise SecretRefused("Updated content appears to contain a credential; refused.")
            if k == "tags" and isinstance(v, list):
                v = ",".join(v)
            if k == "pinned":
                v = 1 if v else 0
            sets.append(f"{k}=?")
            params.append(v)
        if not sets:
            raise ValueError("nothing to update")
        sets.append("updated_at=?")
        params.append(time.time())
        params.append(memory_id)
        cur = self.db.execute(f"UPDATE memories SET {', '.join(sets)} WHERE id=?", params)
        if cur.rowcount == 0:
            raise KeyError(f"memory {memory_id} not found")
        return self.get(memory_id)  # type: ignore[return-value]

    def delete(self, memory_id: int) -> bool:
        return self.db.execute("DELETE FROM memories WHERE id=?", (memory_id,)).rowcount > 0

    def search(self, query: str, limit: int = 10, project: str = "", kind: str = "", touch: bool = True) -> list[dict[str, Any]]:
        now = time.time()
        fts = self._fts_query(query)
        rows: list[dict[str, Any]]
        if fts:
            sql = ("SELECT m.*, bm25(memories_fts) AS rank FROM memories_fts JOIN memories m ON m.id = memories_fts.rowid "
                   "WHERE memories_fts MATCH ? AND (m.expires_at IS NULL OR m.expires_at > ?)")
            params: list[Any] = [fts, now]
            if project:
                sql += " AND (m.project = ? OR m.project = '')"
                params.append(project)
            if kind:
                sql += " AND m.kind = ?"
                params.append(kind)
            sql += " ORDER BY rank LIMIT ?"
            params.append(limit * 3)
            try:
                rows = self.db.query(sql, params)
            except Exception:
                rows = []
        else:
            rows = []
        # blend relevance with importance/recency
        for r in rows:
            age_days = (now - (r.get("updated_at") or now)) / 86400
            r["score"] = round(-float(r.get("rank") or 0) + r["importance"] * 0.6 + (2 if r["pinned"] else 0)
                               - min(age_days / 60, 2), 3)
        rows.sort(key=lambda r: -r["score"])
        rows = rows[:limit]
        if touch and rows:
            self.db.executemany("UPDATE memories SET access_count=access_count+1, last_accessed=? WHERE id=?",
                                [(now, r["id"]) for r in rows])
        return rows

    def list(self, kind: str = "", project: str = "", limit: int = 100, offset: int = 0, q: str = "") -> list[dict[str, Any]]:
        if q:
            return self.search(q, limit=limit, project=project, kind=kind, touch=False)
        sql = "SELECT * FROM memories WHERE (expires_at IS NULL OR expires_at > ?)"
        params: list[Any] = [time.time()]
        if kind:
            sql += " AND kind=?"
            params.append(kind)
        if project:
            sql += " AND project=?"
            params.append(project)
        sql += " ORDER BY pinned DESC, updated_at DESC LIMIT ? OFFSET ?"
        params += [limit, offset]
        return self.db.query(sql, params)

    def stats(self) -> dict[str, Any]:
        rows = self.db.query("SELECT kind, COUNT(*) n FROM memories GROUP BY kind")
        return {"total": sum(r["n"] for r in rows), "by_kind": {r["kind"]: r["n"] for r in rows},
                "projects": [r["project"] for r in self.db.query("SELECT DISTINCT project FROM memories WHERE project != ''")]}

    def export(self) -> dict[str, Any]:
        return {"format": "jarvis-memory-v1", "exported_at": time.time(),
                "memories": self.db.query("SELECT kind, content, project, tags, importance, source, pinned, created_at, updated_at, expires_at FROM memories")}

    def import_(self, data: dict[str, Any]) -> dict[str, int]:
        added = skipped = 0
        for m in data.get("memories", []):
            try:
                self.add(m["content"], kind=m.get("kind", "note"), project=m.get("project", ""), tags=m.get("tags", ""),
                         importance=m.get("importance", 3), source=m.get("source", "import"), pinned=bool(m.get("pinned")))
                added += 1
            except (ValueError, KeyError):
                skipped += 1
        return {"added": added, "skipped": skipped}

    def prune(self, episodic_days: int) -> int:
        now = time.time()
        n = self.db.execute("DELETE FROM memories WHERE expires_at IS NOT NULL AND expires_at < ? AND pinned=0", (now,)).rowcount
        n += self.db.execute("DELETE FROM memories WHERE kind='episodic' AND pinned=0 AND updated_at < ?",
                             (now - episodic_days * 86400,)).rowcount
        return n

    def context_block(self, query: str, k: int = 6, project: str = "") -> str:
        rows = self.search(query, limit=k, project=project) if query else []
        pinned = self.db.query("SELECT * FROM memories WHERE pinned=1 ORDER BY importance DESC, updated_at DESC LIMIT 6")
        seen = set()
        lines = []
        for r in pinned + rows:
            if r["id"] in seen:
                continue
            seen.add(r["id"])
            proj = f" [{r['project']}]" if r.get("project") else ""
            lines.append(f"- ({r['kind']}{proj}) {r['content']}")
        return "\n".join(lines)

    @staticmethod
    def to_json(rows: list[dict[str, Any]]) -> str:
        return json.dumps(rows, default=str)
