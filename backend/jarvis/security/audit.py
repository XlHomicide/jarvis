"""Append-only audit trail of security-relevant actions."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from jarvis.core.db import Database
from jarvis.security.secrets import redact, redact_obj

log = logging.getLogger("jarvis.audit")


class AuditLog:
    def __init__(self, db: Database):
        self.db = db

    def record(self, action: str, *, actor: str = "system", origin: str = "local", target: str = "",
               risk: str = "", outcome: str = "", detail: Any = None) -> None:
        try:
            self.db.execute(
                "INSERT INTO audit_log(ts, actor, origin, action, target, risk, outcome, detail) VALUES(?,?,?,?,?,?,?,?)",
                (time.time(), actor, origin, action, redact(str(target))[:2000], risk, outcome,
                 json.dumps(redact_obj(detail), default=str)[:20000] if detail is not None else None),
            )
        except Exception:  # audit must never crash the caller, but it must be visible
            log.exception("failed to write audit record for %s", action)

    def list(self, limit: int = 200, offset: int = 0, action: str = "", risk: str = "") -> list[dict]:
        sql = "SELECT * FROM audit_log"
        clauses, params = [], []
        if action:
            clauses.append("action LIKE ?")
            params.append(f"%{action}%")
        if risk:
            clauses.append("risk = ?")
            params.append(risk)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
        params += [limit, offset]
        rows = self.db.query(sql, params)
        for r in rows:
            if r.get("detail"):
                try:
                    r["detail"] = json.loads(r["detail"])
                except ValueError:
                    pass
        return rows

    def prune(self, retention_days: int) -> int:
        cutoff = time.time() - retention_days * 86400
        cur = self.db.execute("DELETE FROM audit_log WHERE ts < ?", (cutoff,))
        return cur.rowcount
