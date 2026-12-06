"""DATABASE AGENT – the Database Manager's tools. Reading is safe (read-only connections, credential columns hidden);
writing is privileged, backs the database up first and is limited by SQLite's own authorizer (see core/dbmanager.py)."""
from __future__ import annotations

from core import dbmanager as dbm
from core.orchestration.registry import registry

DB = "database"
_path = {"type": "string", "description": "Path to an SQLite database file (see db_list)"}


@registry.tool(DB, "db_list", "SQLite databases on this computer: JARVIS's own plus those found in the home folder and recently opened.")
def db_list(a):
    return dbm.discover()


@registry.tool(DB, "db_schema", "Tables and views of an SQLite database with columns, row counts, indexes and the actual values "
               "of short text columns (so queries filter on real values).",
               {"type": "object", "properties": {"path": _path}, "required": ["path"]})
def db_schema(a):
    dbm.remember(a["path"])
    return dbm.schema(a["path"])


@registry.tool(DB, "db_query", "Run ONE read-only SQL query (SELECT / read-only PRAGMA) on an SQLite database; at most 1000 rows, 10 s. "
               "Use this for every question about data (counts, lookups) – never db_write. Call db_schema first: it lists each "
               "column's real values for short text columns (e.g. status) – filter on those, never on guessed values. Filter on "
               "exactly what was asked (e.g. 'completed' means status='completed', not every decided row) and say in the "
               "answer what was counted, so the owner can check it.",
               {"type": "object", "properties": {"path": _path, "sql": {"type": "string"}, "limit": {"type": "integer"}}, "required": ["path", "sql"]})
def db_query(a):
    r = dbm.query(a["path"], a["sql"], int(a.get("limit") or 200))
    if not r["rows"]:
        hint = dbm.empty_result_hint(a["path"], a["sql"])
        if hint:
            r["hint"] = hint + " Re-run the query with a real value."
    return r


def _reads(a) -> bool:
    return dbm.is_read_only(a.get("path", ""), a.get("sql", ""))


def _write_risk(a):
    if _reads(a):
        return "safe", "The statement only reads – it runs as a normal read-only query."
    try:
        jarvis = dbm.is_jarvis(dbm.check_path(a.get("path", "")))
    except Exception:
        jarvis = False
    return "dangerous", ("Changes JARVIS's own database (personal-data tables only)" if jarvis else "Changes a database") + " – backed up first."


@registry.tool(DB, "db_write", "Run ONE modifying SQL statement (INSERT/UPDATE/DELETE, or schema changes on the owner's own databases). "
               "A full backup is taken first and can be restored. Always needs the owner's approval.",
               {"type": "object", "properties": {"path": _path, "sql": {"type": "string"}}, "required": ["path", "sql"]},
               risk=_write_risk, local_approval_only=lambda a: not _reads(a))
def db_write(a):
    if _reads(a):                                    # a SELECT sent as a change: just answer it, no backup or approval
        return {**dbm.query(a["path"], a["sql"]), "note": "Read-only statement – ran as a query (use db_query for reads)."}
    return dbm.execute_write(a["path"], a["sql"])


@registry.tool(DB, "db_backups", "Backups taken by the Database Manager before writes (optionally for one database).",
               {"type": "object", "properties": {"path": _path}})
def db_backups(a):
    return dbm.backups(a.get("path"))


@registry.tool(DB, "db_restore", "Restore a database from a Database Manager backup (the current state is backed up first). "
               "Not available for JARVIS's own database.", {"type": "object", "properties": {"backup": {"type": "string"}}, "required": ["backup"]},
               risk="dangerous", local_approval_only=True)
def db_restore(a):
    return dbm.restore(a["backup"])
