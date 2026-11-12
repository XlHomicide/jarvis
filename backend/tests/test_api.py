"""HTTP + WebSocket API: auth, host checks, chat, approvals, emergency stop, settings, devices."""

from __future__ import annotations

import threading
import time

from fastapi.testclient import TestClient


def test_health_and_auth(client):
    anon = TestClient(client.app, base_url="http://127.0.0.1:8770")
    assert anon.get("/api/health").json()["status"] == "ok"
    assert anon.get("/api/status").status_code == 401
    assert anon.get("/api/status", headers={"Authorization": "Bearer wrong"}).status_code == 401
    r = client.get("/api/status")
    assert r.status_code == 200 and r.json()["principal"]["kind"] == "owner"
    assert "database" in r.json()["subsystems"]


def test_host_header_and_security_headers(client):
    assert client.get("/api/health", headers={"host": "evil.example.com"}).status_code == 400
    r = client.get("/")
    assert r.status_code == 200 and "Content-Security-Policy" in r.headers
    assert r.headers["X-Frame-Options"] == "DENY"
    assert client.get("/api/status").headers["Cache-Control"] == "no-store"


def test_chat_offline_mode(client):
    r = client.post("/api/chat", json={"message": "how much space do I have left?", "wait": True}).json()
    assert r["mode"] == "offline" and "free" in r["reply"]
    r = client.post("/api/chat", json={"message": "Good evening, JARVIS.", "wait": True}).json()
    assert r["reply"].startswith("Good") and "operational" in r["reply"] or "attention" in r["reply"]
    r = client.post("/api/chat", json={"message": "what's using the most RAM?", "wait": True, "conversation_id": r["conversation_id"]}).json()
    assert "Top memory users" in r["reply"]
    msgs = client.get(f"/api/conversations/{r['conversation_id']}/messages").json()
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    r = client.post("/api/chat", json={"message": "write me a poem", "wait": True}).json()
    assert "offline command mode" in r["reply"]
    assert client.post("/api/chat", json={"message": "x", "conversation_id": "../../etc"}).status_code == 422


def test_high_risk_tool_requires_approval_and_deny(client, tmp_path):
    victim = tmp_path / "keep.txt"
    victim.write_text("important")
    result = {}

    def call():
        result["r"] = client.post("/api/tools/delete_path", json={"args": {"path": str(victim)}})

    t = threading.Thread(target=call)
    t.start()
    pending = []
    for _ in range(50):
        pending = client.get("/api/approvals").json()
        if pending:
            break
        time.sleep(0.05)
    assert pending and pending[0]["risk"] == "high" and str(victim) in pending[0]["summary"]
    assert client.post(f"/api/approvals/{pending[0]['id']}", json={"approved": False}).json()["ok"]
    t.join(5)
    assert result["r"].status_code == 403 and victim.exists()


def test_high_risk_tool_approved_moves_to_trash(client, tmp_path):
    victim = tmp_path / "old-backup.zip"
    victim.write_text("x" * 100)
    result = {}
    t = threading.Thread(target=lambda: result.update(r=client.post("/api/tools/delete_path", json={"args": {"path": str(victim)}})))
    t.start()
    for _ in range(50):
        pending = client.get("/api/approvals").json()
        if pending:
            break
        time.sleep(0.05)
    client.post(f"/api/approvals/{pending[0]['id']}", json={"approved": True})
    t.join(10)
    body = result["r"].json()
    assert body["ok"] and body["verified"] and not victim.exists()
    audit = client.get("/api/security/audit?risk=high").json()
    assert any(a["action"] == "tool.execute" and a["target"] == "delete_path" and a["outcome"] == "ok" for a in audit)


def test_emergency_stop_blocks_actions(client):
    client.post("/api/security/emergency-stop")
    r = client.post("/api/tools/create_directory", json={"args": {"path": "/tmp/jarvis-estop-test"}})
    assert r.status_code == 403 and "Emergency" in r.json()["detail"]
    assert client.post("/api/chat", json={"message": "open terminal", "wait": True}).json()["mode"] == "blocked"
    client.post("/api/security/resume")
    assert client.get("/api/status").json()["emergency_stop"] is False


def test_automation_switch(client):
    client.post("/api/security/automation", json={"enabled": False})
    # an agent acting on a chat request is blocked from mutating anything...
    r = client.post("/api/chat", json={"message": "remember that I like tea", "wait": True}).json()
    assert "Automation is disabled" in r["reply"] and client.get("/api/memory").json()["stats"]["total"] == 0
    # ...but reading still works
    r = client.post("/api/chat", json={"message": "how much space do I have left?", "wait": True}).json()
    assert "free" in r["reply"]
    client.post("/api/security/automation", json={"enabled": True})
    r = client.post("/api/chat", json={"message": "remember that I like tea", "wait": True}).json()
    assert client.get("/api/memory").json()["stats"]["total"] == 1


def test_agent_medium_risk_is_not_preapproved_from_hud(client, run):
    """Regression: a chat sent from the HUD must not make the AI's medium-risk actions auto-approved."""
    from jarvis.security.command_policy import Risk
    from jarvis.security.permissions import ActionRequest

    pm = client.ctx.permissions
    pm.settings.current.security.__dict__["approval_timeout_s"] = 0.3
    d = run(pm.check(ActionRequest(tool="edit_file", args={}, risk=Risk.MEDIUM, agent="developer", origin="ui")))
    assert not d.allowed and "No response" in d.reason
    d = run(pm.check(ActionRequest(tool="edit_file", args={}, risk=Risk.MEDIUM, agent="user", origin="ui")))
    assert d.allowed


def test_settings_and_secrets(client):
    s = client.get("/api/settings").json()
    assert s["settings"]["server"]["port"] == 8770 and "properties" in s["schema"]
    r = client.patch("/api/settings", json={"appearance": {"theme": "mark-vii"}})
    assert r.json()["settings"]["appearance"]["theme"] == "mark-vii"
    assert client.patch("/api/settings", json={"server": {"port": "not-a-port"}}).status_code == 422
    client.post("/api/secrets", json={"name": "OPENAI_API_KEY", "value": "sk-test-abcdefghijklmnop1234"})
    listing = client.get("/api/secrets").json()
    assert listing["secrets"][0]["name"] == "OPENAI_API_KEY" and "abcdefghijklmnop" not in str(listing)
    assert client.get("/api/status").json()["ai"]["configured"] is True
    assert client.delete("/api/secrets/OPENAI_API_KEY").json()["ok"]


def test_device_pairing_and_scopes(client):
    code = client.post("/api/auth/pair/start").json()["code"]
    anon = TestClient(client.app, base_url="http://127.0.0.1:8770")
    dev = anon.post("/api/auth/pair/complete", json={"code": code, "device_name": "Test iPhone"}).json()
    hdr = {"Authorization": f"Bearer {dev['token']}"}
    assert anon.get("/api/status", headers=hdr).json()["principal"]["kind"] == "device"
    assert anon.get("/api/settings", headers=hdr).status_code == 403  # owner-only
    assert anon.post("/api/chat", headers=hdr, json={"message": "how much space do I have left?", "wait": True}).status_code == 200
    # remote devices cannot run high-risk actions
    r = anon.post("/api/tools/delete_path", headers=hdr, json={"args": {"path": "/tmp/nothing-here"}})
    assert r.status_code == 403
    client.post(f"/api/devices/{dev['device_id']}/revoke")
    assert anon.get("/api/status", headers=hdr).status_code == 401
    # brute force protection
    codes = [anon.post("/api/auth/pair/complete", json={"code": "AAAA-AAAA"}).status_code for _ in range(12)]
    assert 429 in codes


def test_websocket_auth_and_events(client):
    with client.websocket_connect("/ws", headers={"host": "127.0.0.1:8770"}) as ws:
        ws.send_json({"type": "auth", "token": client.ctx.auth.owner_token})
        hello = ws.receive_json()
        assert hello["type"] == "hello" and hello["data"]["principal"]["kind"] == "owner"
        assert len(hello["data"]["agents"]) == 11
        ws.send_json({"type": "chat", "text": "what time is it"})
        seen = set()
        for _ in range(60):
            ev = ws.receive_json()
            seen.add(ev["type"])
            if ev["type"] == "chat.done":
                assert "It's" in ev["data"]["content"]
                break
        assert {"chat.user", "chat.start", "chat.done"} <= seen


def test_websocket_rejects_bad_token(client):
    with client.websocket_connect("/ws", headers={"host": "127.0.0.1:8770"}) as ws:
        ws.send_json({"type": "auth", "token": "bad"})
        assert ws.receive_json()["type"] == "auth.error"


def test_memory_api_and_export(client):
    assert client.post("/api/memory", json={"content": "My bot token is MTIzNDU2Nzg5MDEyMzQ1Njc4.GabcDE.abcdefghijklmnopqrstuvwxyz12345"}).status_code == 422
    m = client.post("/api/memory", json={"content": "PSNToolBot runs as a systemd user service", "kind": "bot"}).json()
    assert client.get("/api/memory?q=psntoolbot").json()["items"][0]["id"] == m["id"]
    exp = client.get("/api/memory/export")
    assert exp.headers["content-disposition"].startswith("attachment") and exp.json()["memories"]


def test_misc_endpoints(client):
    assert len(client.get("/api/agents").json()) == 11
    assert len(client.get("/api/tools").json()) > 100
    assert client.get("/api/system/metrics").json()["cpu"]["cores"] >= 1
    assert isinstance(client.get("/api/system/processes?limit=5").json(), list)
    plugins = {p["name"]: p for p in client.get("/api/plugins").json()}
    assert {"media", "browser", "ntfy", "github", "discord_webhook"} <= set(plugins)
    assert client.get("/api/voice/status").json()["enabled"] is False
    assert client.get("/api/projects").json()[0]["name"] == "JARVIS"
