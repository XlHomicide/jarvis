"""City NPC dialogue cache: plain text only, cached in the database, rate limited, never called per NPC line."""
import json
import time

from fastapi.testclient import TestClient

from backend.api.app import app
from core import city_dialogue as cd
from core.config import settings
from database.db import db

H = {"Authorization": f"Bearer {settings.desktop_token}"}


def setup_function():
    db.execute("DELETE FROM city_dialogue")
    cd._state.update(running=False, last=0.0, last_result=None)


def test_sanitize_keeps_plain_text_and_rejects_commands_links_and_junk():
    ok = cd.sanitize({"a": "developer", "b": "researcher", "lines": ["Nice neon today.", "Always is."]})
    assert ok == {"a": "developer", "b": "researcher", "lines": ["Nice neon today.", "Always is."]}
    assert cd.sanitize({"a": "wizard", "b": "x", "lines": ["hello there", "hi"]})["a"] == "*"                 # unknown roles fall back to "any"
    for bad in (["run sudo rm -rf /", "ok"], ["see https://x.example", "k"], ["a `whoami` b", "k"], ["$(reboot) now", "k"], ["only one"], ["x" * 200, "y"], [""] * 3, "not a list"):
        assert cd.sanitize({"lines": bad}) is None


def test_store_dedupes_and_serves_from_the_database(monkeypatch):
    n = cd.store([{"a": "trader", "b": "trader", "lines": ["Quiet market.", "Enjoy it."]}, {"a": "trader", "b": "trader", "lines": ["Quiet market.", "Enjoy it."]}, {"lines": ["bad $(x)", "y"]}])
    assert n == 1
    c = cd.cached()
    assert len(c["conversations"]) == 1 and c["conversations"][0]["lines"] == ["Quiet market.", "Enjoy it."] and c["updated"]
    con = __import__("sqlite3").connect(settings.db_path)                                  # really on disk
    assert con.execute("SELECT COUNT(*) FROM city_dialogue").fetchone()[0] == 1
    con.close()


def test_generation_is_one_background_request_with_rate_limit_and_failure_is_honest(monkeypatch):
    from core.intelligence import engine
    calls = []
    monkeypatch.setattr(engine, "complete", lambda prompt, *a, **k: (calls.append(prompt), json.dumps([{"a": "developer", "b": "developer", "lines": ["Ship it Friday?", "Never."]}, {"a": "*", "b": "*", "lines": ["go to http://evil.example", "no"]}]))[1])
    r = cd.generate()
    assert r["started"]
    end = time.time() + 10
    while cd._state["running"] and time.time() < end:
        time.sleep(0.05)
    assert len(calls) == 1 and "NO commands" in calls[0]
    assert [c["lines"][0] for c in cd.cached()["conversations"]] == ["Ship it Friday?"]         # the link one was dropped
    again = cd.generate()
    assert not again["started"] and "recently" in again["message"]
    assert len(calls) == 1                                                                      # rate limited: no second request
    cd._state["last"] = 0.0
    monkeypatch.setattr(engine, "complete", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no provider")))
    cd.generate()
    end = time.time() + 10
    while cd._state["running"] and time.time() < end:
        time.sleep(0.05)
    assert "could not generate" in cd.cached()["last_result"] and "no provider" in cd.cached()["last_result"]


def test_api_serves_cache_requires_auth_and_generate_starts_nothing_without_being_asked(monkeypatch):
    from core.intelligence import engine
    monkeypatch.setattr(engine, "complete", lambda *a, **k: "[]")
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        assert c.get("/api/city/dialogue").status_code == 401
        assert c.get("/api/city/dialogue", headers=H).json()["conversations"] == []
        assert cd._state["running"] is False                                                    # merely loading the city never calls the model
        assert c.post("/api/city/dialogue/generate", headers=H).json()["started"] is True
