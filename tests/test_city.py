"""JARVIS City: every visual state is derived from real backend state."""
import threading
import time

import pytest
from fastapi.testclient import TestClient

from backend.api.app import app
from core import city
from core.config import settings
from core.orchestration.registry import registry
from modules.manager import manager
from security.auth import SYSTEM

H = {"Authorization": f"Bearer {settings.desktop_token}"}


@pytest.fixture
def client():
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        yield c


def _b(snap, bid):
    return next(b for b in snap["buildings"] if b["id"] == bid)


def test_every_required_building_exists_and_has_a_real_purpose():
    snap = city.snapshot(fresh=True)
    ids = {b["id"] for b in snap["buildings"]}
    assert {"hq", "voice", "terminal", "downloads", "vpn", "trading", "discord", "module:arise-rtm", "backend", "database", "storage", "network"} <= ids
    assert all(b["purpose"] for b in snap["buildings"]) and all(b["status"] for b in snap["buildings"])
    agents = [b for b in snap["buildings"] if b["kind"] == "agent"]
    assert len(agents) >= 20 and {a["agent"] for a in agents} == {k for k, ag in registry.agents.items() if ag.tools and k not in {m.agent for m in manager.modules.values()}}
    assert all({"from", "to", "active"} <= set(e) for e in snap["connections"]) and {e["to"] for e in snap["connections"] if e["from"] == "hq"} >= {"voice", "terminal"}


def test_running_tool_call_makes_its_agent_active_with_that_task():
    done = threading.Event()
    registry.tools["__probe"] = type(registry.tools["system_status"])("__probe", "system", "probe", {"type": "object", "properties": {}}, lambda a: done.wait(5), "safe")
    t = threading.Thread(target=registry.execute, args=("__probe", {}, SYSTEM))
    t.start()
    try:
        time.sleep(0.3)
        a = _b(city.snapshot(fresh=True), "agent:system")
        assert a["status"] == "active" and a["task"] == "  probe".strip() or "probe" in a["task"]
        assert "__probe" in a["detail"]["running_now"]
    finally:
        done.set(); t.join(); registry.tools.pop("__probe", None); registry.agents["system"].tools = [x for x in registry.agents["system"].tools if x != "__probe"]
    after = _b(city.snapshot(fresh=True), "agent:system")
    assert "__probe" not in after["detail"]["running_now"]


def test_failed_agent_call_shows_warning_and_last_error():
    from database.db import db, now
    db.insert("agent_runs", agent="research", tool="web_search", status="error", duration_ms=5, created_at=now())
    db.insert("operations", actor="owner", source="desktop", agent="research", action="web_search", params="{}", status="error", result="ConnectError: Connection refused", risk="safe", created_at=now())
    a = _b(city.snapshot(fresh=True), "agent:research")
    assert a["status"] == "warning" and a["detail"]["failed_24h"] >= 1 and "Connection refused" in a["detail"]["last_error"]["message"]


def test_pause_and_resume_are_real(client):
    assert client.post("/api/city/agents/files/pause", headers=H).json()["paused"] is True
    assert _b(city.snapshot(fresh=True), "agent:files")["status"] == "paused"
    r = registry.execute("list_directory", {"path": "~"}, SYSTEM)
    assert r["ok"] is False and "paused" in r["error"]
    assert "list_directory" not in {s["function"]["name"] for s in registry.schemas()}          # hidden from the AI too
    client.post("/api/city/agents/files/resume", headers=H)
    assert registry.execute("list_directory", {"path": "~"}, SYSTEM)["ok"] is True
    assert client.post("/api/city/agents/nope/pause", headers=H).status_code == 404


def test_module_install_job_is_visible_then_success_then_failure():
    gate = threading.Event()

    def slow(progress):
        progress("step 1/2: downloading")
        gate.wait(5)
        progress("step 2/2: verifying")
    manager.run_job("ollama", "install", SYSTEM, slow)
    time.sleep(0.5)
    m = _b(city.snapshot(fresh=True), "module:ollama")
    assert m["status"] == "installing" and "downloading" in m["task"] and m["detail"]["job"]["status"] == "running"
    gate.set(); time.sleep(1.5)
    assert _b(city.snapshot(fresh=True), "module:ollama")["status"] != "installing"

    def bad(progress):
        raise RuntimeError("pip: No matching distribution found for nothing==0")
    manager.run_job("n8n", "install", SYSTEM, bad)
    time.sleep(1.5)
    f = _b(city.snapshot(fresh=True), "module:n8n")
    assert f["status"] == "error" and "No matching distribution" in f["detail"]["job"]["error"] and "install failed" in f["task"]


def test_disabled_missing_and_unmeasurable_values_are_honest():
    snap = city.snapshot(fresh=True)
    assert any(b["status"] in ("disabled", "missing") for b in snap["buildings"] if b["kind"] == "module")
    ag = _b(snap, "agent:system")
    assert ag["detail"]["cpu_percent"] is None and "not measurable" in ag["detail"]["cpu_note"]        # never a made-up CPU figure


def test_remote_clients_cannot_pause_agents():
    with TestClient(app, client=("100.64.0.9", 5000)) as c:
        assert c.post("/api/city/agents/files/pause", headers=H).status_code in (401, 403)
