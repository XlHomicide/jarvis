"""SQLite access layer with migrations, retry-on-lock and online backup."""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

from jarvis.core.paths import MIGRATIONS_DIR

log = logging.getLogger("jarvis.db")


class DatabaseUnavailable(RuntimeError):
    pass


def _dumps(v: Any) -> Any:
    if isinstance(v, (dict, list, tuple)):
        return json.dumps(v, ensure_ascii=False, default=str)
    return v


class Database:
    def __init__(self, path: Path):
        self.path = path
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ setup
    def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=8000")
        conn.execute("PRAGMA synchronous=NORMAL")
        self._conn = conn

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise DatabaseUnavailable("database not connected")
        return self._conn

    def migrate(self) -> int:
        files = sorted(MIGRATIONS_DIR.glob("*.sql"))
        with self._lock:
            current = self.conn.execute("PRAGMA user_version").fetchone()[0]
            applied = 0
            for f in files:
                try:
                    num = int(f.name.split("_", 1)[0])
                except ValueError:
                    continue
                if num <= current:
                    continue
                sql = f.read_text("utf-8")
                log.info("applying migration %s", f.name)
                try:
                    self.conn.execute("BEGIN")
                    for stmt in _split_sql(sql):
                        self.conn.execute(stmt)
                    self.conn.execute(f"PRAGMA user_version={num}")
                    self.conn.execute("COMMIT")
                except Exception:
                    self.conn.execute("ROLLBACK")
                    raise
                current = num
                applied += 1
            return applied

    def schema_version(self) -> int:
        return int(self.conn.execute("PRAGMA user_version").fetchone()[0])

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.Error:
                    pass
                self._conn.close()
                self._conn = None

    # ---------------------------------------------------------------- sync ops
    def _retry(self, fn):
        delay = 0.05
        for attempt in range(6):
            try:
                with self._lock:
                    return fn()
            except sqlite3.OperationalError as exc:
                msg = str(exc).lower()
                if ("locked" in msg or "busy" in msg) and attempt < 5:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise

    def execute(self, sql: str, params: Iterable[Any] | dict = ()) -> sqlite3.Cursor:
        if isinstance(params, dict):
            p: Any = {k: _dumps(v) for k, v in params.items()}
        else:
            p = tuple(_dumps(v) for v in params)
        return self._retry(lambda: self.conn.execute(sql, p))

    def executemany(self, sql: str, rows: Iterable[Iterable[Any]]) -> None:
        data = [tuple(_dumps(v) for v in r) for r in rows]
        self._retry(lambda: self.conn.executemany(sql, data))

    def query(self, sql: str, params: Iterable[Any] | dict = ()) -> list[dict[str, Any]]:
        cur = self.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]

    def query_one(self, sql: str, params: Iterable[Any] | dict = ()) -> dict[str, Any] | None:
        cur = self.execute(sql, params)
        row = cur.fetchone()
        return dict(row) if row else None

    def scalar(self, sql: str, params: Iterable[Any] | dict = ()) -> Any:
        cur = self.execute(sql, params)
        row = cur.fetchone()
        return row[0] if row else None

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def kv_get(self, key: str, default: Any = None) -> Any:
        row = self.query_one("SELECT value FROM kv WHERE key=?", (key,))
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except (TypeError, ValueError):
            return row["value"]

    def kv_set(self, key: str, value: Any) -> None:
        self.execute("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, json.dumps(value, default=str)))

    # --------------------------------------------------------------- async ops
    async def aexecute(self, sql: str, params: Iterable[Any] | dict = ()) -> sqlite3.Cursor:
        return await asyncio.to_thread(self.execute, sql, params)

    async def aquery(self, sql: str, params: Iterable[Any] | dict = ()) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self.query, sql, params)

    async def aquery_one(self, sql: str, params: Iterable[Any] | dict = ()) -> dict[str, Any] | None:
        return await asyncio.to_thread(self.query_one, sql, params)

    # ------------------------------------------------------------------ backup
    def backup_to(self, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        target = sqlite3.connect(str(dest))
        try:
            with self._lock:
                self.conn.backup(target)
        finally:
            target.close()

    def integrity_check(self) -> str:
        return str(self.scalar("PRAGMA quick_check"))


def _split_sql(sql: str) -> list[str]:
    """Split a migration script into statements, respecting BEGIN...END trigger bodies."""
    stmts: list[str] = []
    buf: list[str] = []
    depth = 0
    for line in sql.splitlines():
        stripped = line.strip()
        if stripped.startswith("--") or not stripped:
            continue
        buf.append(line)
        upper = stripped.upper()
        if upper.startswith("CREATE TRIGGER") or upper.endswith(" BEGIN") or upper == "BEGIN":
            if "BEGIN" in upper.split():
                depth += 1
        if upper.startswith("END") and depth > 0:
            depth -= 1
            if depth == 0 and stripped.endswith(";"):
                stmts.append("\n".join(buf))
                buf = []
            continue
        if depth == 0 and stripped.endswith(";"):
            stmts.append("\n".join(buf))
            buf = []
    if buf and "".join(buf).strip():
        stmts.append("\n".join(buf))
    return stmts


def check_writable(db: Database) -> bool:
    try:
        db.kv_set("_healthcheck", time.time())
        return True
    except Exception:
        return False
