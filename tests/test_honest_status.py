"""No false labels: what the AI and the screens are told matches real state."""
import modules  # noqa: F401
from core.intelligence import engine
from modules import manager


def test_prompt_lists_real_module_state(monkeypatch):
    m = manager.get("ollama")
    monkeypatch.setattr(type(m), "enabled", property(lambda self: True), raising=False)
    monkeypatch.setitem(manager._health, "ollama", {"operational": False, "status": "not_installed"})
    monkeypatch.setitem(manager._health, "whisper", {"operational": True, "status": "operational"})
    s = engine.capability_status()
    assert "Ollama (integrated into JARVIS as a module): enabled but NOT working (not_installed)" in s
    assert "Whisper (integrated into JARVIS as a module): " in s


def test_unknown_state_is_not_reported_as_working(monkeypatch):
    monkeypatch.delitem(manager._health, "n8n", raising=False)
    s = engine.capability_status()
    line = next(l for l in s.splitlines() if l.startswith("- n8n (integrated"))
    assert "working" not in line.replace("NOT working", "").replace("claim it works", "") or "disabled" in line


def test_calls_unavailable_without_twilio(monkeypatch):
    from core import config
    monkeypatch.setattr(config, "get", lambda k, d=None: None)
    assert "Phone calls (Twilio): NOT available" in engine.capability_status()


def test_prompt_has_honesty_rules():
    p = engine.system_prompt("hello")
    assert "Only say you did" in p and "pending_approval means NOT done" in p
    assert "Current capability status" in p


def test_status_telephony_needs_public_url(monkeypatch):
    from fastapi.testclient import TestClient
    from backend.api.app import app
    from backend.integrations.telephony import telephony
    from core.config import settings
    monkeypatch.setattr(telephony, "configured", lambda: True)
    monkeypatch.setattr(telephony, "public_url", lambda: "")
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        c.headers["Authorization"] = f"Bearer {settings.desktop_token}"
        assert c.get("/api/status").json()["integrations"]["telephony"] is False


def test_database_and_backups_are_owner_only(tmp_path):
    import stat
    from database.db import Database
    d = Database(tmp_path / "j.db")
    d.conn.execute("CREATE TABLE t (x)")
    b = d.backup(tmp_path / "bk")
    for p in (tmp_path / "j.db", b):
        assert stat.S_IMODE(p.stat().st_mode) == 0o600, p
    assert stat.S_IMODE((tmp_path / "bk").stat().st_mode) == 0o700
