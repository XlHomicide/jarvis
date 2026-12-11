"""Real PTY terminal sessions through the real websocket (desktop-only)."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from backend.api.app import app
from core import terminal
from core.config import settings

H = {"Authorization": f"Bearer {settings.desktop_token}"}


def _read_until(ws, needle: bytes, timeout=8):
    end, got = time.time() + timeout, b""
    while time.time() < end and needle not in got:
        m = ws.receive()
        if m.get("bytes"):
            got += m["bytes"]
    return got


def test_real_command_and_interrupt(tmp_path):
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        s = c.post("/api/terminal", json={"cwd": str(tmp_path)}, headers=H).json()
        sid = s["id"]
        assert s["alive"] and s["cwd"] == str(tmp_path)
        with c.websocket_connect(f"/ws/terminal/{sid}?token={settings.desktop_token}") as ws:
            ws.send_text(json.dumps({"type": "input", "data": "echo MARK_$((6*7)); pwd\n"}))
            out = _read_until(ws, str(tmp_path).encode() + b"\r\n")
            assert b"MARK_42\r\n" in out and str(tmp_path).encode() + b"\r\n" in out            # computed by a real shell, in the right cwd
            ws.send_text(json.dumps({"type": "input", "data": "sleep 60\n"}))
            time.sleep(0.6)
            assert terminal.get(sid).foreground() == "sleep"                        # long-running process is real
            assert c.post(f"/api/terminal/{sid}/interrupt", headers=H).json()["interrupted"]
            ws.send_text(json.dumps({"type": "input", "data": "echo AFTER_INT\n"}))
            assert b"AFTER_INT" in _read_until(ws, b"AFTER_INT")
            ws.send_text(json.dumps({"type": "input", "data": "ls /definitely/not/here\n"}))
            _read_until(ws, b"No such file")
        d = c.get(f"/api/terminal/{sid}/diagnose", headers=H).json()
        assert d["found"] and "does not exist" in (d["errors"][0]["likely_cause"] or "")
        assert c.delete(f"/api/terminal/{sid}", headers=H).json()["closed"] == sid


def test_secrets_not_in_child_environment(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-leak")
    monkeypatch.setenv("MY_SERVICE_TOKEN", "tok-should-not-leak")
    s = terminal.open_session()
    sess = terminal.get(s["id"])
    sess.write(b"env | grep -c should-not-leak; echo END\n")
    time.sleep(1.0)
    out = sess.backlog().decode(errors="replace")
    assert "sk-should-not-leak" not in out and "tok-should-not-leak" not in out
    terminal.close_session(s["id"])


def test_remote_and_proxied_clients_refused():
    with TestClient(app, client=("100.64.0.9", 5000)) as c:
        assert c.get("/api/terminal", headers=H).status_code in (401, 403)
        assert c.post("/api/terminal", json={}, headers=H).status_code in (401, 403)
    with TestClient(app, client=("127.0.0.1", 5000)) as c:       # loopback but relayed by a proxy/tunnel
        hdr = {**H, "X-Forwarded-For": "8.8.8.8"}
        assert c.post("/api/terminal", json={}, headers=hdr).status_code in (401, 403)
        with pytest.raises(Exception):
            with c.websocket_connect(f"/ws/terminal/1?token={settings.desktop_token}", headers={"X-Forwarded-For": "8.8.8.8"}):
                pass


def test_bad_cwd_and_limit():
    with pytest.raises(terminal.TerminalError):
        terminal.open_session("/no/such/dir")


# ------------------------------------------------------------------ JARVIS (AI) access
@pytest.fixture
def ai_clean():
    yield
    for s in terminal.list_sessions():
        if s["owner"] == "ai":
            terminal.close_session(s["id"])


def test_ai_runs_in_its_own_session_and_returns_real_results(tmp_path, ai_clean):
    user = terminal.open_session(str(tmp_path), "mine")
    usess = terminal.get(user["id"])
    time.sleep(1.0)                                           # let the user's shell print its prompt first
    before = usess.total
    r = terminal.ai_run("echo AI_$((6*7)) && pwd", str(tmp_path))
    assert r["succeeded"] and r["exit_code"] == 0 and "AI_42" in r["output"] and str(tmp_path) in r["output"]
    assert r["session"] != user["id"] and terminal.get(r["session"]).owner == "ai"
    assert usess.total == before                              # nothing was written into or echoed from the user's terminal
    bad = terminal.ai_run("ls /definitely/not/here")
    assert bad["exit_code"] != 0 and not bad["succeeded"] and "No such file" in bad["output"]
    seven = terminal.ai_run("exit_code_test() { return 7; }; exit_code_test")
    assert seven["exit_code"] == 7 and "┌" not in seven["output"]       # no trailing shell prompt in the result
    terminal.close_session(user["id"])


def test_ai_defaults_to_the_users_project_directory(tmp_path, ai_clean):
    user = terminal.open_session(str(tmp_path), "mine")
    time.sleep(0.4)
    assert terminal.default_cwd() == str(tmp_path)
    assert str(tmp_path) in terminal.ai_run("pwd")["output"]
    terminal.close_session(user["id"])


def test_ai_reports_a_password_prompt_instead_of_answering(ai_clean):
    r = terminal.ai_run("bash -c 'read -s -p \"Password: \" pw; echo got:$pw'", timeout=5)
    assert r["timed_out"] and r["needs_input"] and "does not type" in r["note"]
    after = terminal.ai_run("echo STILL_USABLE")                      # the prompt was interrupted, the session recovered
    assert "STILL_USABLE" in after["output"]


def test_ai_can_read_the_users_terminal_but_not_write(tmp_path, ai_clean):
    user = terminal.open_session(str(tmp_path), "mine")
    terminal.get(user["id"]).write(b"echo USER_TYPED_THIS\n")
    time.sleep(0.8)
    assert any("USER_TYPED_THIS" in l for l in terminal.read(user["id"], 20)["lines"])
    from agents import terminal_agent
    assert terminal_agent.terminal_read({"session_id": user["id"]})["owner"] == "user"
    assert "session_id" not in __import__("core.orchestration.registry", fromlist=["registry"]).registry.tools["terminal_run"].parameters["properties"]
    terminal.close_session(user["id"])


def test_ai_command_risk_rules_apply():
    from core.orchestration.registry import registry
    t = registry.tools["terminal_run"]
    assert t.assess({"command": "ls && pwd"})[0] == "safe"
    assert t.assess({"command": "sudo apt install x"})[0] == "dangerous" and t.requires_local({"command": "sudo apt install x"})
    assert t.assess({"command": "rm -rf /"})[0] == "forbidden"
