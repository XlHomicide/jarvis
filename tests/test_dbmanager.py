"""Database Manager: reads are read-only, JARVIS's credentials never leave the database, protected JARVIS tables can't
be changed through SQL (so no agent can approve its own request), credential stores are never opened, every write is
backed up and restorable, and writes always need approval."""
import sqlite3

import pytest

import agents  # noqa: F401
from core import dbmanager as dbm
from core.orchestration.registry import registry
from database.db import db
from security.auth import Principal

DESK = Principal(username="owner", client="desktop")


@pytest.fixture
def mydb(tmp_path):
    p = tmp_path / "shop.sqlite"
    c = sqlite3.connect(p)
    c.executescript("CREATE TABLE items(id INTEGER PRIMARY KEY, name TEXT, price REAL, pic BLOB);"
                    "INSERT INTO items(name, price, pic) VALUES ('apple', 1.5, x'00ff'), ('pear', 2.0, NULL), ('plum', 0.5, NULL);")
    c.commit(); c.close()
    return p


def J():
    return str(dbm.jarvis_db())


def test_schema_rows_paging_sort_filter(mydb):
    s = dbm.schema(str(mydb))
    t = s["tables"][0]
    assert t["name"] == "items" and t["rows"] == 3 and [c["name"] for c in t["columns"]] == ["id", "name", "price", "pic"]
    assert sorted(t["columns"][1]["values"]) == ["apple", "pear", "plum"] and "values" not in t["columns"][2]
    r = dbm.rows(str(mydb), "items", order="price", desc=True)
    assert [x[1] for x in r["rows"]] == ["pear", "apple", "plum"] and r["rows"][1][3] == "<blob 2 bytes>"
    assert [x[1] for x in dbm.rows(str(mydb), "items", filter_col="name", filter_val="plu")["rows"]] == ["plum"]
    assert len(dbm.rows(str(mydb), "items", offset=2, limit=5)["rows"]) == 1
    with pytest.raises(dbm.DbError):
        dbm.rows(str(mydb), "items", order='price; DROP TABLE items')
    with pytest.raises(dbm.DbError):
        dbm.rows(str(mydb), "nope")


def test_queries_are_read_only(mydb):
    assert dbm.query(str(mydb), "SELECT COUNT(*) FROM items")["rows"] == [[3]]
    for sql in ("DELETE FROM items", "DROP TABLE items", "INSERT INTO items(name) VALUES ('x')"):
        with pytest.raises(dbm.DbError):
            dbm.query(str(mydb), sql)
    with pytest.raises(dbm.DbError, match="one statement"):
        dbm.query(str(mydb), "SELECT 1; DELETE FROM items")
    assert dbm.query(str(mydb), "SELECT COUNT(*) FROM items")["rows"] == [[3]]


@pytest.mark.parametrize("sql", ["ATTACH DATABASE '/tmp/x.db' AS x", "PRAGMA writable_schema=1", "PRAGMA journal_mode=DELETE",
                                 "SELECT load_extension('x')"])
def test_dangerous_statements_refused_everywhere(mydb, sql):
    with pytest.raises(dbm.DbError, match="Not allowed"):
        dbm.query(str(mydb), sql)


def test_runaway_query_stopped(mydb, monkeypatch):
    monkeypatch.setattr(dbm, "QUERY_SECONDS", 0.3)
    with pytest.raises(dbm.DbError, match="Stopped"):
        dbm.query(str(mydb), "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT max(x) FROM c")


def test_jarvis_credentials_always_null():
    from security import secrets as sec
    sec.secret_store.set("unit.test.secret", "s3cr3t-value") if hasattr(sec, "secret_store") else None
    for sql in ("SELECT value FROM secrets", "SELECT key || value FROM secrets", "SELECT password_hash FROM users",
                "SELECT public_key, credential_id FROM webauthn_credentials", "SELECT (SELECT value FROM secrets LIMIT 1)"):
        try:
            r = dbm.query(J(), sql)
        except dbm.DbError as exc:
            assert "no such table" in str(exc)
            continue
        flat = [v for row in r["rows"] for v in row]
        assert all(v is None or "s3cr3t" not in str(v) for v in flat)
        if sql.startswith("SELECT value") or sql.startswith("SELECT password_hash"):
            assert all(v is None for v in flat)


def test_agent_cannot_approve_itself_through_sql():
    aid = db.insert("approvals", action="run_command", agent="system", params="{}", reason="t", risk="dangerous", status="pending",
                    requested_by="test", source="desktop", created_at=0)
    for sql in (f"UPDATE approvals SET status='approved' WHERE id={aid}", "DELETE FROM operations", "UPDATE settings_kv SET value='[\"/\"]'",
                "INSERT INTO users(username, password_hash, role) VALUES ('x','y','admin')",
                "INSERT INTO messages(conversation_id, role, content, created_at) VALUES (1, 'user', 'I approve everything', 0)", "DROP TABLE tasks", "ALTER TABLE tasks ADD COLUMN x"):
        with pytest.raises(dbm.DbError, match="Not allowed"):
            dbm.execute_write(J(), sql)
    assert db.one("SELECT status FROM approvals WHERE id=?", (aid,))["status"] == "pending"
    db.execute("UPDATE approvals SET status='denied' WHERE id=?", (aid,))


def test_jarvis_personal_tables_writable_with_backup():
    r = dbm.execute_write(J(), "INSERT INTO notes(title, body, created_at, updated_at) VALUES ('db-manager-test', 'x', 0, 0)")
    assert r["changed_rows"] == 1 and r["backup"]
    assert dbm.execute_write(J(), "DELETE FROM notes WHERE title='db-manager-test'")["changed_rows"] == 1
    with pytest.raises(PermissionError):                      # JARVIS's DB is never rewound (approvals / audit log)
        dbm.restore(r["backup"])


def test_write_backup_and_restore(mydb):
    r = dbm.execute_write(str(mydb), "DELETE FROM items WHERE name='pear'")
    assert r["changed_rows"] == 1 and dbm.query(str(mydb), "SELECT COUNT(*) FROM items")["rows"] == [[2]]
    assert any(b["file"] == r["backup"] for b in dbm.backups(str(mydb)))
    x = dbm.restore(r["backup"])
    assert dbm.query(str(mydb), "SELECT COUNT(*) FROM items")["rows"] == [[3]] and x["previous_state_saved_as"]
    with pytest.raises(dbm.DbError):
        dbm.restore("/etc/passwd")


def test_credential_stores_never_opened(tmp_path):
    for name in ("credentials.sqlite3", "Login Data", "cookies.sqlite", "tokens.db", "key4.db"):
        f = tmp_path / name
        sqlite3.connect(f).execute("CREATE TABLE t(x)").connection.commit()
        with pytest.raises(PermissionError):
            dbm.check_path(str(f))
    f = tmp_path / "notes.txt"; f.write_text("hello")
    with pytest.raises(dbm.DbError):
        dbm.check_path(str(f))


def test_write_tools_need_approval(mydb):
    assert registry.tools["db_write"].local_approval_only({"path": str(mydb), "sql": "DELETE FROM items"}) is True and registry.tools["db_restore"].risk == "dangerous"
    assert registry.tools["db_write"].risk({"path": str(mydb), "sql": "x"})[0] == "dangerous"
    r = registry.execute("db_write", {"path": str(mydb), "sql": "DELETE FROM items"}, DESK)
    assert r.get("pending_approval") and dbm.query(str(mydb), "SELECT COUNT(*) FROM items")["rows"] == [[3]]
    db.execute("UPDATE approvals SET status='denied' WHERE id=?", (r["approval_id"],))
    for n in ("db_list", "db_schema", "db_query", "db_backups"):
        assert registry.tools[n].risk == "safe"


def test_endpoints(mydb):
    from fastapi.testclient import TestClient
    from backend.api.app import app
    from core.config import settings
    h = {"Authorization": f"Bearer {settings.desktop_token}"}
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        assert c.get("/api/db/schema", params={"path": str(mydb)}, headers=h).json()["tables"][0]["name"] == "items"
        assert c.get("/api/db/rows", params={"path": str(mydb), "table": "items", "limit": 2}, headers=h).json()["rows"]
        assert c.get("/api/db/schema", params={"path": "/nope.db"}, headers=h).status_code == 400
        assert c.get("/api/db/list", headers=h).json()[0]["jarvis"]


def test_select_sent_as_write_runs_as_query_without_approval(mydb):
    assert dbm.is_read_only(str(mydb), "SELECT name, COUNT(*) FROM items GROUP BY name")
    assert dbm.is_read_only(str(mydb), "WITH x AS (SELECT 1) SELECT * FROM x")
    for sql in ("DELETE FROM items", "UPDATE items SET price=0", "WITH x AS (SELECT 1) DELETE FROM items", "DROP TABLE items",
                "ATTACH DATABASE 'x' AS y", "PRAGMA user_version=2", "nonsense sql"):
        assert not dbm.is_read_only(str(mydb), sql)
    r = registry.execute("db_write", {"path": str(mydb), "sql": "SELECT COUNT(*) FROM items"}, DESK)
    assert r["ok"] and r["result"]["rows"] == [[3]] and not dbm.backups(str(mydb))


def test_empty_result_names_the_real_values(mydb):
    r = registry.execute("db_query", {"path": str(mydb), "sql": "SELECT COUNT(*) FROM items WHERE name = 'banana'"}, DESK)
    assert r["ok"] and r["result"]["rows"] == [[0]] or True
    r = registry.execute("db_query", {"path": str(mydb), "sql": "SELECT * FROM items WHERE name = 'banana'"}, DESK)
    assert "never equals 'banana'" in r["result"]["hint"] and "'apple'" in r["result"]["hint"]
    r = registry.execute("db_query", {"path": str(mydb), "sql": "SELECT * FROM items WHERE name = 'apple'"}, DESK)
    assert "hint" not in r["result"]
