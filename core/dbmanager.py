"""DATABASE MANAGER – browse and query SQLite databases (JARVIS's own and the owner's), safely.

Safety is enforced by SQLite itself through an authorizer callback on every connection, not by inspecting SQL text:
* Read connections are opened read-only (``mode=ro`` + ``PRAGMA query_only``), with a time limit and a row cap.
* ATTACH/DETACH, extension loading and setting PRAGMAs are refused everywhere (ATTACH could otherwise pull JARVIS's
  database into a query against another file).
* JARVIS's own database: credential columns (secret values, password hash, Face ID keys) read as NULL in every query;
  writes are allowed only to the owner's personal-data tables (tasks, notes, reminders, events, memories, …) and never
  to approvals, the audit log, users, secrets, tokens or settings – so no agent can approve its own request or widen its
  own permissions through SQL. Schema changes to JARVIS's database are refused (the code owns the schema).
* Browser profiles, keyrings and other credential stores are never opened.
* Every write first takes a full backup (SQLite backup API) that can be restored.
"""
from __future__ import annotations

import os
import re
import sqlite3
import time
from pathlib import Path

from backend.services import kv
from core.computer_control import files
from core.config import settings

HEADER = b"SQLite format 3\x00"
EXTS = (".db", ".sqlite", ".sqlite3", ".db3")
ROW_CAP = 1000
QUERY_SECONDS = 10.0
CRED_NAME = re.compile(r"credential|secret|passw|token|keychain|vault|cookie|login", re.I)
BLOCKED_PARTS = (".pki", "/pki/nssdb", ".mozilla", ".config/chromium", ".config/google-chrome", ".config/BraveSoftware", ".config/microsoft-edge",
                 "keyrings", ".gnupg", ".ssh", ".password-store", ".local/share/keyrings")
BLOCKED_NAMES = {"Login Data", "Login Data For Account", "Cookies", "cookies.sqlite", "logins.json", "key4.db", "key3.db",
                 "Web Data", "signons.sqlite", "places.sqlite"}
SKIP_DIRS = {"node_modules", ".venv", "venv", "__pycache__", ".cache", ".npm", ".cargo", ".rustup", "go", "snap", ".git",
             ".mozilla", "proc", ".local/share/Trash"}

SENSITIVE_READ = {("secrets", "value"), ("users", "password_hash"), ("webauthn_credentials", "public_key"),
                  ("webauthn_credentials", "credential_id"), ("revoked_tokens", "jti"),
                  ("remote_sessions", "jti"), ("push_subscriptions", "endpoint"), ("push_subscriptions", "p256dh"),
                  ("push_subscriptions", "auth")}
JARVIS_WRITABLE = {"tasks", "reminders", "notes", "events", "memories", "watchlist", "calls", "briefings"}   # never chat history: fake "user" turns could steer the AI
ARG_PRAGMAS = {"table_info", "table_xinfo", "index_list", "index_info", "index_xinfo", "foreign_key_list", "integrity_check",
               "quick_check", "table_list"}                      # their argument names a table/limit – they never set anything
SAFE_PRAGMAS = {"table_info", "table_xinfo", "index_list", "index_info", "index_xinfo", "foreign_key_list", "user_version",
                "page_count", "page_size", "freelist_count", "integrity_check", "quick_check", "journal_mode", "encoding",
                "table_list", "database_list", "compile_options", "schema_version", "data_version"}


class DbError(Exception):
    pass


def jarvis_db() -> Path:
    return settings.db_path.resolve()


def is_jarvis(p: Path) -> bool:
    try:
        return p.resolve() == jarvis_db() or os.path.samefile(p, jarvis_db())
    except OSError:
        return False


def check_path(path: str) -> Path:
    p = files.resolve(path)
    s = str(p)
    if p.name in BLOCKED_NAMES or any(part in s for part in BLOCKED_PARTS) or CRED_NAME.search(p.name):
        raise PermissionError(f"{p.name} looks like a credential store (passwords, tokens, keys or a browser profile) – the "
                              "Database Manager never opens those.")
    if not p.is_file():
        raise FileNotFoundError(f"{p} does not exist")
    with open(p, "rb") as fh:
        if fh.read(16) != HEADER:
            raise DbError(f"{p.name} is not an SQLite database")
    return p


# ------------------------------------------------------------------ connections
def _authorizer(jarvis: bool, write: bool, why: list):
    def deny(reason):
        why.append(reason)
        return sqlite3.SQLITE_DENY

    def auth(action, a1, a2, dbname, source):
        if action in (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH):
            return deny("ATTACH/DETACH is not allowed (it could pull another database into the query).")
        if action == sqlite3.SQLITE_PRAGMA:
            n = (a1 or "").lower()
            if n in ARG_PRAGMAS or (n in SAFE_PRAGMAS and a2 is None):
                return sqlite3.SQLITE_OK
            return deny(f"PRAGMA {n}{'=' + str(a2) if a2 is not None else ''} is not allowed – only read-only PRAGMAs are.")
        if action == sqlite3.SQLITE_FUNCTION and (a2 or "").lower() in ("load_extension", "readfile", "writefile", "edit", "fts3_tokenizer"):
            return deny(f"{a2}() is not allowed.")
        if jarvis:
            if action == sqlite3.SQLITE_READ and ((a1 or "").lower(), (a2 or "").lower()) in SENSITIVE_READ:
                return sqlite3.SQLITE_IGNORE                         # the column reads as NULL
            if action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE):
                if (a1 or "").lower() == "sqlite_sequence":                # AUTOINCREMENT bookkeeping
                    return sqlite3.SQLITE_OK
                if (a1 or "").lower() not in JARVIS_WRITABLE:
                    return deny(f"'{a1}' is protected in JARVIS's database – only personal data ({', '.join(sorted(JARVIS_WRITABLE))}) "
                                "can be changed here; approvals, the audit log, users, secrets, tokens and settings never can.")
            ddl = {getattr(sqlite3, n) for n in dir(sqlite3) if re.match(r"SQLITE_(CREATE|DROP|ALTER)_", n)} | {sqlite3.SQLITE_ALTER_TABLE}
            if action in ddl and not (a1 or "").startswith("sqlite_"):
                return deny("JARVIS's database schema is managed by JARVIS itself – CREATE/DROP/ALTER are not allowed here.")
        if not write and action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE):
            return deny("This is a read-only query window – use write mode (it backs the database up first and needs approval).")
        return sqlite3.SQLITE_OK
    return auth


class _Con(sqlite3.Connection):
    denied: list


def _connect(p: Path, write: bool = False, seconds: float = QUERY_SECONDS) -> sqlite3.Connection:
    jarvis = is_jarvis(p)
    if write:
        con = sqlite3.connect(str(p), timeout=10, isolation_level=None, factory=_Con)
    else:
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=10, factory=_Con)
        con.execute("PRAGMA query_only=ON")
    deadline = time.time() + seconds
    con.set_progress_handler(lambda: 1 if time.time() > deadline else 0, 20000)
    con.denied = []
    con.set_authorizer(_authorizer(jarvis, write, con.denied))
    return con


def _cell(v):
    if isinstance(v, (bytes, bytearray, memoryview)):
        return f"<blob {len(v)} bytes>"
    if isinstance(v, str) and len(v) > 4000:
        return v[:4000] + f"… ({len(v)} chars)"
    return v


def _err(exc: Exception, con=None) -> DbError:
    m = str(exc)
    if "not authorized" in m:
        why = getattr(con, "denied", None)
        return DbError("Not allowed: " + (why[-1] if why else "that statement is not permitted here."))
    if "interrupted" in m:
        return DbError(f"Stopped: the query ran longer than {QUERY_SECONDS:.0f} seconds.")
    if "readonly" in m or "query_only" in m.lower():
        return DbError("This is a read-only query window – use write mode (it backs the database up first and needs approval).")
    return DbError(m)


# ------------------------------------------------------------------ listing / schema / rows
def discover(max_seconds: float = 8) -> list[dict]:
    found: dict[str, None] = {str(jarvis_db()): None}
    home, deadline = Path.home(), time.time() + max_seconds

    def walk(d: Path, depth: int):
        if depth > 4 or time.time() > deadline:
            return
        try:
            entries = list(os.scandir(d))
        except OSError:
            return
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    if e.name not in SKIP_DIRS and not (e.name.startswith(".") and depth == 0 and e.name not in (".local",)) \
                            and not any(b in e.path for b in BLOCKED_PARTS):
                        walk(Path(e.path), depth + 1)
                elif e.name.lower().endswith(EXTS) and e.name not in BLOCKED_NAMES:
                    found.setdefault(e.path, None)
            except OSError:
                continue
    walk(home, 0)
    for p in kv.get("db_recent", []) or []:
        found.setdefault(p, None)
    out = []
    for p in found:
        try:
            path = check_path(p)
        except (OSError, DbError, PermissionError):
            continue
        out.append({"path": str(path), "name": path.name, "size": path.stat().st_size, "jarvis": is_jarvis(path),
                    "modified": path.stat().st_mtime})
    return sorted(out, key=lambda d: (not d["jarvis"], d["name"].lower()))


def remember(path: str) -> None:
    p = str(check_path(path))
    kv.set("db_recent", [p] + [x for x in (kv.get("db_recent", []) or []) if x != p][:19])


def schema(path: str) -> dict:
    p = check_path(path)
    con = _connect(p)
    try:
        objs = con.execute("SELECT type, name, tbl_name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name").fetchall()
        tables = []
        for typ, name, tbl, sql in objs:
            if typ not in ("table", "view"):
                continue
            cols = [{"name": c[1], "type": c[2], "notnull": bool(c[3]), "default": c[4], "pk": bool(c[5])}
                    for c in con.execute(f"PRAGMA table_info({_q(name)})")]
            try:
                count = con.execute(f"SELECT COUNT(*) FROM {_q(name)}").fetchone()[0]
            except sqlite3.Error:
                count = None
            if count and count <= 50_000:                 # the real values of short categorical columns (status, kind…)
                for c in cols:
                    if c["pk"] or (c["type"] or "TEXT").upper() not in ("TEXT", "", "VARCHAR", "CHAR"):
                        continue
                    try:
                        vals = [r[0] for r in con.execute(f"SELECT DISTINCT {_q(c['name'])} FROM {_q(name)} LIMIT 13")]
                    except sqlite3.Error:
                        continue
                    if 0 < len(vals) <= 12 and all(v is None or (isinstance(v, str) and len(v) <= 40) for v in vals):
                        c["values"] = vals
            tables.append({"name": name, "type": typ, "columns": cols, "rows": count, "sql": sql,
                           "indexes": [o[1] for o in objs if o[0] == "index" and o[2] == name],
                           "protected": is_jarvis(p) and name not in JARVIS_WRITABLE})
        return {"path": str(p), "jarvis": is_jarvis(p), "size": p.stat().st_size, "tables": tables,
                "sensitive_columns": sorted(f"{t}.{c}" for t, c in SENSITIVE_READ) if is_jarvis(p) else []}
    except sqlite3.Error as exc:
        raise _err(exc, con) from exc
    finally:
        con.close()


def _q(ident: str) -> str:
    return '"' + ident.replace('"', '""') + '"'


def rows(path: str, table: str, offset: int = 0, limit: int = 100, order: str | None = None, desc: bool = False,
         filter_col: str | None = None, filter_val: str | None = None) -> dict:
    sch = schema(path)
    t = next((x for x in sch["tables"] if x["name"] == table), None)
    if not t:
        raise DbError(f"No table '{table}'")
    names = [c["name"] for c in t["columns"]]
    sql, args = f"SELECT * FROM {_q(table)}", []
    if filter_col and filter_val not in (None, ""):
        if filter_col not in names:
            raise DbError(f"No column '{filter_col}'")
        sql += f" WHERE CAST({_q(filter_col)} AS TEXT) LIKE ?"
        args.append(f"%{filter_val}%")
    if order:
        if order not in names:
            raise DbError(f"No column '{order}'")
        sql += f" ORDER BY {_q(order)} {'DESC' if desc else 'ASC'}"
    limit = max(1, min(int(limit), 500))
    sql += " LIMIT ? OFFSET ?"
    args += [limit, max(0, int(offset))]
    con = _connect(Path(sch["path"]))
    try:
        cur = con.execute(sql, args)
        cols = [d[0] for d in cur.description]
        data = [[_cell(v) for v in r] for r in cur.fetchall()]
    except sqlite3.Error as exc:
        raise _err(exc, con) from exc
    finally:
        con.close()
    return {"table": table, "columns": cols, "rows": data, "offset": offset, "limit": limit, "total": t["rows"],
            "protected": t["protected"]}


def query(path: str, sql: str, limit: int = ROW_CAP) -> dict:
    p = check_path(path)
    sql = (sql or "").strip()
    if not sql:
        raise DbError("Empty query")
    con = _connect(p)
    t0 = time.time()
    try:
        cur = con.execute(sql)
        cols = [d[0] for d in cur.description] if cur.description else []
        data = cur.fetchmany(max(1, min(int(limit), ROW_CAP)) + 1) if cols else []
    except sqlite3.ProgrammingError as exc:
        raise DbError("Run one statement at a time." if "one statement" in str(exc) else str(exc)) from exc
    except sqlite3.Error as exc:
        raise _err(exc, con) from exc
    finally:
        con.close()
    cap = max(1, min(int(limit), ROW_CAP))
    return {"columns": cols, "rows": [[_cell(v) for v in r] for r in data[:cap]], "truncated": len(data) > cap,
            "ms": round((time.time() - t0) * 1000, 1)}


def is_read_only(path: str, sql: str) -> bool:
    """True when the statement only reads: SQLite prepares it (EXPLAIN – nothing runs) on a read-only connection and the
    authorizer sees no INSERT/UPDATE/DELETE/DDL. Used so a SELECT sent as a 'change' runs as a query without approval."""
    try:
        p = check_path(path)
    except (OSError, DbError, PermissionError):
        return False
    writes = []
    con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
    write_actions = {sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE, sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH,
                     sqlite3.SQLITE_PRAGMA, sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SAVEPOINT} | \
        {getattr(sqlite3, n) for n in dir(sqlite3) if re.match(r"SQLITE_(CREATE|DROP|ALTER)_", n)} | {sqlite3.SQLITE_ALTER_TABLE}

    def auth(action, *rest):
        if action in write_actions:
            writes.append(action)
        return sqlite3.SQLITE_OK
    con.set_authorizer(auth)
    try:
        con.execute("EXPLAIN " + sql.strip().rstrip(";"))
    except (sqlite3.Error, sqlite3.ProgrammingError, sqlite3.Warning):
        return False
    finally:
        con.close()
    return not writes


# ------------------------------------------------------------------ writes (approved) and backups
def _backup_dir() -> Path:
    d = settings.data_dir / "db_backups"
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    return d


def backup(p: Path) -> Path:
    size = p.stat().st_size
    import shutil
    if size * 1.2 > shutil.disk_usage(_backup_dir()).free:
        raise DbError(f"Not enough free disk space to back up {p.name} ({files.human(size)}) before writing.")
    dest = _backup_dir() / f"{p.stem}-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 1000:03d}.db"
    src = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=10)
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    os.chmod(dest, 0o600)
    log = kv.get("db_backups", []) or []
    kv.set("db_backups", [{"file": str(dest), "source": str(p), "ts": time.time(), "size": dest.stat().st_size}] + log[:49])
    return dest


def execute_write(path: str, sql: str) -> dict:
    p = check_path(path)
    sql = (sql or "").strip()
    if not sql:
        raise DbError("Empty statement")
    if not sqlite3.complete_statement(sql if sql.endswith(";") else sql + ";"):
        raise DbError("Incomplete SQL statement")
    bk = backup(p)
    con = _connect(p, write=True, seconds=60)
    try:
        con.execute("BEGIN")
        cur = con.execute(sql)
        changed = con.total_changes
        con.execute("COMMIT")
    except sqlite3.ProgrammingError as exc:
        con.execute("ROLLBACK") if con.in_transaction else None
        raise DbError("Run one statement at a time." if "one statement" in str(exc) else str(exc)) from exc
    except sqlite3.Error as exc:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise _err(exc, con) from exc
    finally:
        con.close()
    return {"database": str(p), "changed_rows": changed, "backup": str(bk), "note": "Restore this backup to undo the change."}


def backups(path: str | None = None) -> list[dict]:
    out = [b for b in (kv.get("db_backups", []) or []) if Path(b["file"]).exists()]
    if path:
        src = str(files.resolve(path))
        out = [b for b in out if b["source"] == src]
    return out


def restore(backup_file: str) -> dict:
    b = next((x for x in backups() if x["file"] == str(files.resolve(backup_file))), None)
    if not b:
        raise DbError("Unknown backup (only backups made by the Database Manager can be restored).")
    target = Path(b["source"])
    if is_jarvis(target):
        raise PermissionError("JARVIS's own database isn't restored from here – that would also rewind approvals and the audit "
                              "log. Use the backup in data/db_backups manually (with JARVIS stopped) if you really need it.")
    safety = backup(target)                                          # restoring is itself undoable
    src = sqlite3.connect(f"file:{b['file']}?mode=ro", uri=True)
    dst = sqlite3.connect(str(target), timeout=30)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return {"restored": str(target), "from": b["file"], "previous_state_saved_as": str(safety)}


def empty_result_hint(path: str, sql: str) -> str | None:
    """A query came back empty: if it filters a column on a value that column never holds, say so and list the real
    values (e.g. status = 'approved' when the table records 'completed')."""
    pairs = re.findall(r"""\b(\w+)\s*(?:=|==|LIKE)\s*'([^']*)'""", sql, re.I)
    if not pairs:
        return None
    try:
        sch = schema(path)
    except Exception:
        return None
    tables = [t for t in sch["tables"] if re.search(rf"\b{re.escape(t['name'])}\b", sql, re.I)] or sch["tables"]
    notes = []
    for col, val in pairs:
        for t in tables:
            c = next((c for c in t["columns"] if c["name"].lower() == col.lower() and c.get("values")), None)
            if c and val not in [v for v in c["values"] if v is not None] and "%" not in val:
                notes.append(f"{t['name']}.{c['name']} never equals '{val}' – its values are: "
                             + ", ".join(repr(v) for v in c["values"] if v is not None))
    return " ".join(notes) or None
