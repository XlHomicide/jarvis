"""SQLite persistence layer shared by every JARVIS component.

* WAL journal mode so the desktop, the web UI and background jobs can read while
  one writer commits.
* A versioned migration list (``MIGRATIONS``); the updater runs ``migrate()``
  after taking a backup, so schema changes are recoverable.
* ``close()`` checkpoints the WAL so the database file is consistent on shutdown.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable

from core.config import settings

MIGRATIONS: list[str] = [
    # 1 — initial schema
    """
    CREATE TABLE users (
        id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'owner', created_at REAL NOT NULL, last_login REAL
    );
    CREATE TABLE revoked_tokens (jti TEXT PRIMARY KEY, revoked_at REAL NOT NULL);
    CREATE TABLE login_attempts (id INTEGER PRIMARY KEY, username TEXT, ip TEXT, ok INTEGER, ts REAL);

    CREATE TABLE conversations (
        id INTEGER PRIMARY KEY, title TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL,
        source TEXT, summary TEXT
    );
    CREATE TABLE messages (
        id INTEGER PRIMARY KEY, conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        role TEXT NOT NULL, content TEXT, tool_calls TEXT, tool_call_id TEXT, name TEXT,
        source TEXT, created_at REAL NOT NULL
    );
    CREATE INDEX idx_messages_conv ON messages(conversation_id, id);

    CREATE TABLE memories (
        id INTEGER PRIMARY KEY, kind TEXT NOT NULL DEFAULT 'fact', content TEXT NOT NULL,
        tags TEXT, pinned INTEGER NOT NULL DEFAULT 0, source TEXT,
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    );

    CREATE TABLE tasks (
        id INTEGER PRIMARY KEY, title TEXT NOT NULL, notes TEXT, status TEXT NOT NULL DEFAULT 'open',
        priority INTEGER NOT NULL DEFAULT 2, due_at REAL, created_at REAL NOT NULL, completed_at REAL, source TEXT
    );
    CREATE TABLE reminders (
        id INTEGER PRIMARY KEY, text TEXT NOT NULL, remind_at REAL NOT NULL, delivered INTEGER NOT NULL DEFAULT 0,
        repeat TEXT, channel TEXT DEFAULT 'notify', created_at REAL NOT NULL
    );
    CREATE TABLE notes (
        id INTEGER PRIMARY KEY, title TEXT, body TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    CREATE TABLE events (
        id INTEGER PRIMARY KEY, title TEXT NOT NULL, start_at REAL NOT NULL, end_at REAL, location TEXT,
        description TEXT, source TEXT DEFAULT 'local', external_id TEXT, UNIQUE(source, external_id)
    );

    CREATE TABLE notifications (
        id INTEGER PRIMARY KEY, title TEXT NOT NULL, body TEXT, level TEXT NOT NULL DEFAULT 'info',
        category TEXT, read INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL
    );
    CREATE TABLE operations (
        id INTEGER PRIMARY KEY, actor TEXT, source TEXT, agent TEXT, action TEXT NOT NULL, params TEXT,
        status TEXT NOT NULL, result TEXT, risk TEXT, created_at REAL NOT NULL
    );
    CREATE INDEX idx_operations_ts ON operations(created_at);
    CREATE TABLE approvals (
        id INTEGER PRIMARY KEY, action TEXT NOT NULL, agent TEXT, params TEXT, reason TEXT, risk TEXT,
        status TEXT NOT NULL DEFAULT 'pending', requested_by TEXT, source TEXT, conversation_id INTEGER,
        tool_call_id TEXT, result TEXT, created_at REAL NOT NULL, decided_at REAL, decided_by TEXT
    );
    CREATE TABLE agent_runs (
        id INTEGER PRIMARY KEY, agent TEXT NOT NULL, tool TEXT NOT NULL, status TEXT NOT NULL,
        duration_ms INTEGER, conversation_id INTEGER, created_at REAL NOT NULL
    );

    CREATE TABLE settings_kv (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at REAL NOT NULL);
    CREATE TABLE secrets (key TEXT PRIMARY KEY, value BLOB NOT NULL, updated_at REAL NOT NULL);

    CREATE TABLE api_usage (
        id INTEGER PRIMARY KEY, provider TEXT NOT NULL, model TEXT, prompt_tokens INTEGER, completion_tokens INTEGER,
        purpose TEXT, created_at REAL NOT NULL
    );
    CREATE TABLE metrics (
        ts REAL PRIMARY KEY, cpu REAL, mem REAL, disk REAL, net_sent INTEGER, net_recv INTEGER, load1 REAL
    );
    CREATE TABLE file_ops (
        id INTEGER PRIMARY KEY, op TEXT NOT NULL, src TEXT, dst TEXT, recycle_path TEXT, size INTEGER,
        undone INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL
    );
    CREATE TABLE calls (
        id INTEGER PRIMARY KEY, sid TEXT, to_number TEXT, purpose TEXT, status TEXT, transcript TEXT,
        created_at REAL NOT NULL, updated_at REAL
    );
    CREATE TABLE updates (
        id INTEGER PRIMARY KEY, from_version TEXT, to_version TEXT, kind TEXT, status TEXT, log TEXT,
        backup_path TEXT, created_at REAL NOT NULL
    );
    CREATE TABLE briefings (id INTEGER PRIMARY KEY, content TEXT NOT NULL, data TEXT, created_at REAL NOT NULL);
    CREATE TABLE watchlist (
        id INTEGER PRIMARY KEY, symbol TEXT NOT NULL UNIQUE, kind TEXT NOT NULL DEFAULT 'stock',
        alert_above REAL, alert_below REAL, last_price REAL, last_checked REAL
    );
    CREATE TABLE diagnostics_runs (id INTEGER PRIMARY KEY, results TEXT NOT NULL, created_at REAL NOT NULL);
    """,
    # 2 — Evolution Engine
    """
    CREATE TABLE capabilities (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, description TEXT, version TEXT,
        status TEXT NOT NULL, dependencies TEXT, permissions TEXT, test_coverage TEXT, compatibility TEXT,
        source TEXT, limitations TEXT, verified_at REAL, updated_at REAL NOT NULL
    );
    CREATE TABLE extensions (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, version TEXT NOT NULL, category TEXT, author TEXT,
        status TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, path TEXT NOT NULL, manifest TEXT NOT NULL,
        sha256 TEXT, permissions_granted TEXT, previous_version TEXT, previous_path TEXT, source TEXT,
        last_test_run INTEGER, installed_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    CREATE TABLE test_runs (
        id INTEGER PRIMARY KEY, target TEXT NOT NULL, target_kind TEXT NOT NULL, passed INTEGER NOT NULL,
        results TEXT NOT NULL, duration_ms INTEGER, created_at REAL NOT NULL
    );
    CREATE TABLE proposals (
        id INTEGER PRIMARY KEY, title TEXT NOT NULL, description TEXT, reason TEXT, benefit TEXT, plan TEXT,
        modules TEXT, dependencies TEXT, permissions TEXT, security_impact TEXT, testing TEXT,
        complexity TEXT, risk TEXT, priority INTEGER, evidence TEXT, status TEXT NOT NULL DEFAULT 'proposed',
        source TEXT, revisit_after REAL, decided_by TEXT, decided_at REAL, created_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    CREATE TABLE dev_tasks (
        id INTEGER PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, goal TEXT, status TEXT NOT NULL,
        branch TEXT, workspace TEXT, target TEXT, proposal_id INTEGER, log TEXT, result TEXT,
        attempts INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    CREATE TABLE dev_history (
        id INTEGER PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, details TEXT, ref TEXT,
        outcome TEXT, created_at REAL NOT NULL
    );
    CREATE INDEX idx_dev_history_kind ON dev_history(kind, created_at);
    """,
    # which provider:model wrote each assistant reply (model switching keeps one shared history)
    """
    ALTER TABLE messages ADD COLUMN model TEXT;
    """,
    # how each approval was given: button | text | voice
    """
    ALTER TABLE approvals ADD COLUMN decided_via TEXT;
    """,
    # why Auto chose the model that wrote a reply ("Auto: coding task → strongest available")
    """
    ALTER TABLE messages ADD COLUMN route TEXT;
    """,
    # prompt tokens served from the provider's prompt cache (faster, cheaper)
    """
    ALTER TABLE api_usage ADD COLUMN cached_tokens INTEGER DEFAULT 0;
    """,
    # Automation Studio: owner-defined triggers -> tool steps (run through the normal approval policy)
    """
    CREATE TABLE automations (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
        trig TEXT NOT NULL, steps TEXT NOT NULL, created_via TEXT NOT NULL DEFAULT 'desktop',
        created_at REAL NOT NULL, updated_at REAL NOT NULL, state TEXT,
        last_run REAL, last_status TEXT, run_count INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE automation_runs (
        id INTEGER PRIMARY KEY, automation_id INTEGER NOT NULL, ts REAL NOT NULL, reason TEXT,
        status TEXT NOT NULL, steps TEXT, ms INTEGER
    );
    CREATE INDEX idx_automation_runs ON automation_runs(automation_id, ts);
    """,
    # Mobile Command Centre: signed-in remote devices (one row per session token) and Web Push subscriptions
    """
    CREATE TABLE remote_sessions (
        jti TEXT PRIMARY KEY, username TEXT NOT NULL, device TEXT, user_agent TEXT, ip TEXT,
        first_seen REAL NOT NULL, last_seen REAL NOT NULL, revoked_at REAL
    );
    CREATE TABLE push_subscriptions (
        id INTEGER PRIMARY KEY, endpoint TEXT NOT NULL UNIQUE, p256dh TEXT NOT NULL, auth TEXT NOT NULL,
        jti TEXT, device TEXT, origin TEXT, created_at REAL NOT NULL, last_ok REAL, failures INTEGER NOT NULL DEFAULT 0
    );
    """,
    # Serious Mode build missions: autonomous plan → build → test → review → report, persisted across restarts
    """
    CREATE TABLE serious_missions (
        id INTEGER PRIMARY KEY, title TEXT NOT NULL, goal TEXT NOT NULL, status TEXT NOT NULL, phase TEXT NOT NULL,
        path TEXT, spec TEXT, iteration INTEGER NOT NULL DEFAULT 0, budget_usd REAL NOT NULL, deadline REAL NOT NULL,
        requested_by TEXT, source TEXT, log TEXT NOT NULL DEFAULT '', report TEXT, tests_passed INTEGER,
        created_at REAL NOT NULL, updated_at REAL NOT NULL, finished_at REAL
    );
    """,
    # HexStrike cybersecurity: authorised security-tool runs and assessments (authorization in core/hexstrike.py)
    """
    CREATE TABLE hexstrike_runs (
        id INTEGER PRIMARY KEY, tool TEXT NOT NULL, category TEXT, classification TEXT, target TEXT,
        status TEXT NOT NULL, summary TEXT, output TEXT, error TEXT, requested_by TEXT, source TEXT,
        assessment_id INTEGER, ms INTEGER, created_at REAL NOT NULL
    );
    """,
    """
    CREATE TABLE hexstrike_assessments (
        id INTEGER PRIMARY KEY, goal TEXT NOT NULL, target TEXT, status TEXT NOT NULL, report TEXT,
        requested_by TEXT, source TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    """,
    """
    CREATE TABLE osint_cases (
        id INTEGER PRIMARY KEY, subject TEXT NOT NULL, goal TEXT, status TEXT NOT NULL,
        requested_by TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    """,
    """
    CREATE TABLE osint_runs (
        id INTEGER PRIMARY KEY, case_id INTEGER, tool TEXT NOT NULL, category TEXT, subject TEXT,
        status TEXT NOT NULL, lead_count INTEGER, output TEXT, error TEXT, requested_by TEXT, source TEXT,
        ms INTEGER, created_at REAL NOT NULL
    );
    """,
    """
    CREATE TABLE osint_findings (
        id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL, summary TEXT NOT NULL, source_url TEXT,
        confidence TEXT, verified INTEGER DEFAULT 0, tool TEXT, requested_by TEXT, created_at REAL NOT NULL
    );
    """,
    """
    CREATE TABLE github_assessments (
        id INTEGER PRIMARY KEY, full_name TEXT NOT NULL, recommendation TEXT, score INTEGER,
        license TEXT, stars INTEGER, activity TEXT, data TEXT, created_at REAL NOT NULL
    );
    """,
    """
    CREATE TABLE forensics_cases (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL, notes TEXT, status TEXT NOT NULL,
        requested_by TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    """,
    """
    CREATE TABLE forensics_evidence (
        id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL, path TEXT NOT NULL, size INTEGER,
        sha256 TEXT, md5 TEXT, file_type TEXT, note TEXT, requested_by TEXT, collected_at REAL NOT NULL
    );
    """,
    """
    CREATE TABLE forensics_baselines (
        id INTEGER PRIMARY KEY, root TEXT NOT NULL, manifest TEXT NOT NULL, file_count INTEGER,
        created_at REAL NOT NULL
    );
    """,
    """
    CREATE TABLE threat_rules (
        id INTEGER PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, text TEXT NOT NULL,
        valid_note TEXT, requested_by TEXT, created_at REAL NOT NULL
    );
    """,
    """
    CREATE TABLE research_projects (
        id INTEGER PRIMARY KEY, title TEXT NOT NULL, question TEXT, status TEXT NOT NULL,
        requested_by TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    """,
    """
    CREATE TABLE research_sources (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, title TEXT, url TEXT, summary TEXT NOT NULL,
        verified INTEGER DEFAULT 0, requested_by TEXT, created_at REAL NOT NULL
    );
    """,
    """
    CREATE TABLE agent_tasks (
        id INTEGER PRIMARY KEY, kind TEXT NOT NULL DEFAULT 'task', title TEXT NOT NULL, instruction TEXT NOT NULL, role TEXT NOT NULL,
        status TEXT NOT NULL, depends_on TEXT, parent_id INTEGER, project_id INTEGER, result TEXT, error TEXT, actions TEXT, model TEXT,
        created_by TEXT, created_via TEXT, dedupe_key TEXT, depth INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL, started_at REAL, finished_at REAL
    );
    CREATE INDEX idx_agent_tasks_status ON agent_tasks(status);
    CREATE TABLE agent_messages (
        id INTEGER PRIMARY KEY, task_id INTEGER, from_role TEXT NOT NULL, to_role TEXT NOT NULL, content TEXT NOT NULL,
        delivered INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL
    );
    CREATE TABLE op_logs (
        id INTEGER PRIMARY KEY, kind TEXT NOT NULL, ref INTEGER NOT NULL, level TEXT NOT NULL DEFAULT 'info', message TEXT NOT NULL, ts REAL NOT NULL
    );
    CREATE INDEX idx_op_logs_ref ON op_logs(kind, ref, id);
    """,
    """
    CREATE TABLE projects (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, description TEXT, status TEXT NOT NULL DEFAULT 'active', context TEXT,
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    CREATE TABLE decisions (
        id INTEGER PRIMARY KEY, project_id INTEGER, decision TEXT NOT NULL, rationale TEXT, source TEXT, created_at REAL NOT NULL
    );
    CREATE TABLE project_items (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    ALTER TABLE memories ADD COLUMN project_id INTEGER;
    """,
    """
    CREATE TABLE workflows (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL, description TEXT, graph TEXT NOT NULL, trig TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
        created_via TEXT NOT NULL DEFAULT 'desktop', state TEXT, last_run REAL, last_status TEXT, run_count INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    );
    CREATE TABLE workflow_runs (
        id INTEGER PRIMARY KEY, workflow_id INTEGER NOT NULL, status TEXT NOT NULL, reason TEXT, trace TEXT, error TEXT, ctx TEXT,
        cancel INTEGER NOT NULL DEFAULT 0, paused INTEGER NOT NULL DEFAULT 0, current_node TEXT, started_at REAL NOT NULL, finished_at REAL
    );
    CREATE INDEX idx_workflow_runs_wf ON workflow_runs(workflow_id, id);
    """,
    """
    CREATE TABLE remote_commands (
        id INTEGER PRIMARY KEY, device TEXT, kind TEXT NOT NULL, command TEXT NOT NULL, status TEXT NOT NULL, result TEXT, error TEXT,
        approval_id INTEGER, created_by TEXT, created_via TEXT, created_at REAL NOT NULL, started_at REAL, finished_at REAL
    );
    """,
    """
    CREATE TABLE city_dialogue (
        id INTEGER PRIMARY KEY, role_a TEXT NOT NULL, role_b TEXT NOT NULL, lines TEXT NOT NULL, fingerprint TEXT NOT NULL UNIQUE, created_at REAL NOT NULL
    );
    """,
    # Universal command execution: devices paired to run shell/python jobs dispatched from here, and the jobs sent to them
    """
    CREATE TABLE paired_devices (
        id INTEGER PRIMARY KEY, device_id TEXT NOT NULL UNIQUE, name TEXT NOT NULL, os TEXT, arch TEXT, python_version TEXT,
        token_hash TEXT, status TEXT NOT NULL DEFAULT 'pending', approval_id INTEGER, paired_at REAL, last_seen REAL,
        created_at REAL NOT NULL
    );
    CREATE TABLE device_jobs (
        id INTEGER PRIMARY KEY, device_id TEXT NOT NULL, kind TEXT NOT NULL, script TEXT NOT NULL, timeout INTEGER NOT NULL DEFAULT 60,
        status TEXT NOT NULL DEFAULT 'queued', result TEXT, error TEXT,
        created_at REAL NOT NULL, claimed_at REAL, finished_at REAL
    );
    CREATE INDEX idx_device_jobs_device ON device_jobs(device_id, status);
    """,
    # Overnight error hunt: a persistent maintenance mission (survives a restart) that chains diagnostics,
    # dependency checks, the regression suite and self-repair with a budget/deadline, never auto-deploying.
    # Cross-device project inspection: owner-authorised directories per paired device (core/device_inspect.py).
    """
    CREATE TABLE maintenance_hunts (
        id INTEGER PRIMARY KEY, status TEXT NOT NULL, started_at REAL NOT NULL, deadline REAL NOT NULL,
        budget_minutes INTEGER NOT NULL, cycles INTEGER NOT NULL DEFAULT 0, next_cycle_at REAL,
        requested_by TEXT, source TEXT, report TEXT, finished_at REAL
    );
    CREATE TABLE device_authorized_paths (
        id INTEGER PRIMARY KEY, device_id TEXT NOT NULL, path TEXT NOT NULL, created_at REAL NOT NULL,
        UNIQUE(device_id, path)
    );
    """,
    # Mobile Command Automation: which client dispatched a device job (desktop/remote/system), so turning
    # automation off can cancel queued jobs that came from a remote/mobile client specifically.
    """
    ALTER TABLE device_jobs ADD COLUMN source TEXT;
    """,
]


def _owner_only(*paths: Path) -> None:
    """Conversations and memories: readable by the owner's account only (other accounts on the machine cannot)."""
    for p in paths:
        try:
            if p.exists():
                os.chmod(p, 0o600)
        except OSError:
            pass


class Database:
    def __init__(self, path: Path):
        self.path = path
        self._local = threading.local()
        self._write_lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        _owner_only(self.path, self.path.with_name(self.path.name + "-wal"), self.path.with_name(self.path.name + "-shm"))
        return conn

    @property
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = self._connect()
            self._local.conn = c
        return c

    @contextmanager
    def tx(self):
        with self._write_lock:
            c = self.conn
            try:
                c.execute("BEGIN IMMEDIATE")
                yield c
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK")
                raise

    def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        with self.tx() as c:
            cur = c.execute(sql, tuple(params))
            return cur.lastrowid if cur.lastrowid else cur.rowcount

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        return [dict(r) for r in self.conn.execute(sql, tuple(params)).fetchall()]

    def one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        r = self.conn.execute(sql, tuple(params)).fetchone()
        return dict(r) if r else None

    def insert(self, table: str, **values: Any) -> int:
        cols = ", ".join(values)
        qs = ", ".join("?" for _ in values)
        vals = [json.dumps(v) if isinstance(v, (dict, list)) else v for v in values.values()]
        return self.execute(f"INSERT INTO {table} ({cols}) VALUES ({qs})", vals)

    def update(self, table: str, row_id: int, **values: Any) -> int:
        sets = ", ".join(f"{k}=?" for k in values)
        vals = [json.dumps(v) if isinstance(v, (dict, list)) else v for v in values.values()]
        return self.execute(f"UPDATE {table} SET {sets} WHERE id=?", [*vals, row_id])

    # ---- schema -------------------------------------------------------------
    def schema_version(self) -> int:
        return self.conn.execute("PRAGMA user_version").fetchone()[0]

    def migrate(self) -> int:
        current = self.schema_version()
        for idx, script in enumerate(MIGRATIONS[current:], start=current + 1):
            with self._write_lock:
                self.conn.executescript(f"BEGIN; {script}; PRAGMA user_version={idx}; COMMIT;")
        return self.schema_version()

    def integrity_ok(self) -> bool:
        return self.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

    def backup(self, dest_dir: Path | None = None) -> Path:
        dest_dir = dest_dir or settings.backup_dir
        dest_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(dest_dir, 0o700)
        dest = dest_dir / f"jarvis-{time.strftime('%Y%m%d-%H%M%S')}.db"
        dest.touch(mode=0o600)
        _owner_only(dest)
        target = sqlite3.connect(dest)
        with self._write_lock:
            self.conn.backup(target)
        target.close()
        return dest

    def restore(self, backup_file: Path) -> None:
        self.close()
        shutil.copy2(backup_file, self.path)
        for ext in ("-wal", "-shm"):
            Path(str(self.path) + ext).unlink(missing_ok=True)

    def close(self) -> None:
        c = getattr(self._local, "conn", None)
        if c is not None:
            try:
                c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                c.close()
                self._local.conn = None


db = Database(settings.db_path)


def now() -> float:
    return time.time()
