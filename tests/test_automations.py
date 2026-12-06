"""Automation Studio: triggers fire exactly when they should, steps go through the normal approval policy (dangerous
steps always wait for the owner, remote-made automations get no desktop trust), automations can't manage automations,
and the tables can't be edited through the Database Manager."""
import sqlite3
import time
from datetime import datetime

import pytest

import agents  # noqa: F401
from core import automations as au
from core import dbmanager as dbm
from core.orchestration.registry import registry
from database.db import db
from security.auth import Principal

DESK = Principal(username="owner", client="desktop")
REMOTE = Principal(username="owner", client="remote")
NOTE = [{"tool": "send_notification", "args": {"title": "t {value}", "body": "{name}"}}]


@pytest.fixture(autouse=True)
def clean():
    yield
    for a in au.list_all():
        au.delete(a["id"])


def _deny_pending():
    db.execute("UPDATE approvals SET status='rejected' WHERE status='pending' AND requested_by LIKE 'automation%'")


@pytest.mark.parametrize("t", [{"type": "daily", "at": "25:00"}, {"type": "interval", "minutes": 1}, {"type": "metric", "metric": "gpu", "above": 5},
                               {"type": "metric", "metric": "cpu", "above": 0}, {"type": "file", "folder": "/etc"}, {"type": "sometimes"}])
def test_bad_triggers_refused(t):
    with pytest.raises(au.AutomationError):
        au.validate_trigger(t)


@pytest.mark.parametrize("steps", [[], [{"tool": "nope"}], [{"tool": "automation_create", "args": {"name": "x", "trigger": {}, "steps": []}}],
                                   [{"tool": "send_notification", "args": {}}], [{"tool": "open_jarvis_app", "args": {"app": "files"}}],
                                   NOTE * 11])
def test_bad_steps_refused(steps):
    with pytest.raises(au.AutomationError):
        au.validate_steps(steps)


def test_daily_fires_once_in_its_window_on_its_days():
    a = au.create("daily", {"type": "daily", "at": "08:00", "days": [0]}, NOTE)     # Mondays
    mon_0805 = datetime(2026, 12, 7, 8, 5).timestamp()                               # 7 Dec 2026 is a Monday
    assert len(au.due(a, mon_0805)) == 1 and au.due(a, mon_0805 + 60) == []
    a2 = au.create("d2", {"type": "daily", "at": "08:00", "days": [0]}, NOTE)
    assert au.due(a2, datetime(2026, 12, 7, 7, 59).timestamp()) == []
    assert au.due(a2, datetime(2026, 12, 7, 9, 30).timestamp()) == []               # missed by > 1 h: not late-fired
    assert au.due(a2, datetime(2026, 12, 8, 8, 5).timestamp()) == []                # Tuesday


def test_interval_and_metric(monkeypatch):
    a = au.create("i", {"type": "interval", "minutes": 10}, NOTE)
    assert au.due(a, a["created_at"] + 300) == [] and len(au.due(a, a["created_at"] + 601)) == 1
    assert au.due(a, a["created_at"] + 700) == []
    m = au.create("m", {"type": "metric", "metric": "mem", "above": 90, "cooldown_minutes": 30}, NOTE)
    monkeypatch.setattr(au, "_metric", lambda n: 95.0)
    now = time.time()
    first = au.due(m, now)
    assert first and first[0]["value"] == "95" and au.due(m, now + 60) == [] and au.due(m, now + 31 * 60)
    monkeypatch.setattr(au, "_metric", lambda n: 50.0)
    assert au.due(m, now + 120 * 60) == []


def test_file_trigger_only_new_files(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    d = tmp_path / "Downloads"; d.mkdir(); (d / "old.pdf").write_text("x")
    a = au.create("f", {"type": "file", "folder": "~/Downloads", "pattern": "*.pdf"}, NOTE)
    assert au.due(a) == []
    (d / "new.PDF").write_text("x"); (d / "skip.txt").write_text("x"); (d / "half.pdf.part").write_text("x")
    got = au.due(a)
    assert [g["name"] for g in got] == ["new.PDF"] and got[0]["file"] == str(d / "new.PDF") and au.due(a) == []


def test_run_fills_placeholders_and_records_history():
    a = au.create("n", {"type": "manual"}, NOTE)
    r = au.run(a["id"], {"value": "93", "name": "report.pdf"})
    assert r["status"] == "ok" and r["steps"][0]["status"] == "ok"
    n = db.one("SELECT title, body FROM notifications ORDER BY id DESC LIMIT 1")
    assert n == {"title": "t 93", "body": "report.pdf"}
    h = au.runs(a["id"])
    assert h[0]["status"] == "ok" and au.get(a["id"])["run_count"] == 1
    op = db.one("SELECT actor, source FROM operations WHERE action='send_notification' ORDER BY id DESC LIMIT 1")
    assert op["actor"] == f"automation #{a['id']}"            # the audit log shows the automation did it


def test_dangerous_step_waits_for_owner_and_stops_the_run(tmp_path):
    p = tmp_path / "x.sqlite"
    c = sqlite3.connect(p); c.executescript("CREATE TABLE t(x); INSERT INTO t VALUES (1);"); c.commit(); c.close()
    a = au.create("danger", {"type": "manual"}, [{"tool": "db_write", "args": {"path": str(p), "sql": "DELETE FROM t"}}] + NOTE)
    r = au.run(a["id"])
    assert r["status"].startswith("waiting for approval #") and len(r["steps"]) == 1
    assert dbm.query(str(p), "SELECT COUNT(*) FROM t")["rows"] == [[1]]
    ap = db.one("SELECT status, requested_by FROM approvals WHERE id=?", (r["steps"][0]["approval_id"],))
    assert ap == {"status": "pending", "requested_by": f"automation #{a['id']}"}
    _deny_pending()


def test_remote_made_automation_gets_no_desktop_trust():
    a = au.create("speak", {"type": "manual"}, [{"tool": "speak", "args": {"text": "hello"}}], created_via="remote")
    r = au.run(a["id"])
    assert r["status"].startswith("waiting for approval")
    _deny_pending()
    b = au.create("speak2", {"type": "manual"}, NOTE)
    assert au.update(b["id"], name="renamed", edited_via="remote")["created_via"] == "remote"


def test_saving_risky_automation_from_remote_needs_approval():
    safe = registry.execute("automation_create", {"name": "s", "trigger": {"type": "manual"}, "steps": NOTE}, REMOTE)
    assert safe["ok"] and safe["result"]["created_via"] == "remote"
    risky = registry.execute("automation_create", {"name": "r", "trigger": {"type": "manual"},
                                                   "steps": [{"tool": "speak", "args": {"text": "x"}}]}, REMOTE)
    assert risky.get("pending_approval") and not any(x["name"] == "r" for x in au.list_all())
    db.execute("UPDATE approvals SET status='rejected' WHERE id=?", (risky["approval_id"],))
    ok = registry.execute("automation_create", {"name": "r", "trigger": {"type": "manual"}, "steps": [{"tool": "speak", "args": {"text": "x"}}]}, DESK)
    assert ok["ok"] and ok["result"]["created_via"] == "desktop"
    assert registry.tools["automation_set_enabled"].assess({"id": ok["result"]["id"], "enabled": False})[0] == "safe"


def test_tick_runs_due_and_skips_disabled(monkeypatch):
    monkeypatch.setattr(au, "_metric", lambda n: 99.0)
    on = au.create("on", {"type": "metric", "metric": "cpu", "above": 50}, NOTE)
    off = au.create("off", {"type": "metric", "metric": "cpu", "above": 50}, NOTE, enabled=False)
    fired = au.tick()
    assert [f["automation"] for f in fired] == [on["id"]] and au.get(on["id"])["state"].get("last")
    assert au.tick() == []                                       # cooldown persisted
    assert au.get(off["id"])["run_count"] == 0


def test_tables_protected_from_sql_edits():
    for sql in ("INSERT INTO automations(name, trig, steps, created_at, updated_at) VALUES ('x','{}','[]',0,0)",
                "UPDATE automations SET created_via='desktop'", "DELETE FROM automation_runs"):
        with pytest.raises(dbm.DbError, match="Not allowed"):
            dbm.execute_write(str(dbm.jarvis_db()), sql)


def test_endpoints():
    from fastapi.testclient import TestClient
    from backend.api.app import app
    from core.config import settings
    h = {"Authorization": f"Bearer {settings.desktop_token}"}
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        r = c.post("/api/automations/check", json={"trigger": {"type": "interval", "minutes": 120}, "steps": NOTE}, headers=h).json()
        assert r["describe"] == "every 2 h" and r["risks"][0]["risk"] == "safe"
        assert c.post("/api/automations/check", json={"trigger": {"type": "interval", "minutes": 1}, "steps": NOTE}, headers=h).status_code == 400
        tools = [t["name"] for t in c.get("/api/automations/tools", headers=h).json()]
        assert "send_notification" in tools and not any(t.startswith("automation_") for t in tools)
        assert c.get("/api/automations", headers=h).status_code == 200


def test_run_by_hand_fills_placeholders(monkeypatch):
    monkeypatch.setattr(au, "_metric", lambda n: 71.4)
    a = au.create("m", {"type": "metric", "metric": "mem", "above": 90}, NOTE)
    au.run(a["id"])
    assert db.one("SELECT title, body FROM notifications ORDER BY id DESC LIMIT 1") == {"title": "t 71", "body": "(no file – run by hand)"}
