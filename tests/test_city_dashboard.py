"""JARVIS City as the main dashboard: one building per application, every building in a district, real per-building status."""
import time

import pytest
from fastapi.testclient import TestClient

from backend.api.app import app
from core.config import settings
from core.intelligence import ui_apps
from modules.manager import manager
from security.auth import SYSTEM

H = {"Authorization": f"Bearer {settings.desktop_token}"}
STATES = {"active", "idle", "processing", "paused", "warning", "failed", "disconnected"}


@pytest.fixture
def client():
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        yield c


def test_every_building_has_a_district_and_a_unique_route(client):
    apps = client.get("/api/ui/apps", headers=H).json()
    blds = [a for a in apps if a["building"]]
    assert len(blds) >= 40
    assert all(a["district"] and a["district_name"] for a in blds), [a["id"] for a in blds if not a["district"]]
    routes = [a["route"] for a in blds]
    assert len(routes) == len(set(routes)), "two buildings open the same page"
    assert {"headquarters", "hub", "assistant", "voice", "agents", "evolution", "updates", "modules", "downloads", "terminal", "system", "vpn", "tor",
            "network", "sideapps", "trading", "discord"} <= {a["id"] for a in blds}
    assert not any(a["id"] == "city" for a in blds)            # the city is the dashboard, not a building in itself


def test_command_hub_is_a_separate_building_from_headquarters(client):
    by = {a["id"]: a for a in client.get("/api/ui/apps", headers=H).json()}
    assert by["hub"]["route"] == "hub" and by["headquarters"]["route"] == "headquarters" and by["city"]["route"] == "city"
    assert by["hub"]["name"] == "Command Hub" and by["hub"]["building"]


def test_status_is_real_and_uses_only_known_states(client):
    r = client.get("/api/city/status?fresh=true", headers=H).json()
    assert set(r["apps"]).issuperset({"headquarters", "agents", "terminal", "downloads", "vpn", "tor", "modules", "trading", "discord", "system", "sideapps"})
    assert all(v["status"] in STATES for v in r["apps"].values())
    # nothing is running in the test sandbox, so nothing may claim activity
    assert r["apps"]["downloads"]["status"] == "idle" and r["apps"]["terminal"]["status"] == "idle"
    assert r["apps"]["vpn"]["status"] in ("disconnected", "active", "failed")


def test_a_real_module_job_makes_the_modules_building_processing(client):
    import threading
    gate = threading.Event()
    manager.run_job("ollama", "install", SYSTEM, lambda progress: (progress("step 1/2: real work"), gate.wait(15), {"ok": True})[2])
    try:
        for _ in range(30):
            r = client.get("/api/city/status?fresh=true", headers=H).json()["apps"]["modules"]
            if r["status"] == "processing":
                break
            time.sleep(0.2)
        assert r["status"] == "processing" and "install" in (r["task"] or "")
    finally:
        gate.set()
        time.sleep(0.5)


def test_sidebar_voice_command_opens_the_city_not_a_menu(monkeypatch):
    sent = []
    monkeypatch.setattr(ui_apps.bus, "publish", lambda t, d=None: sent.append((t, d)))
    assert "JARVIS City" in ui_apps.handle("open the sidebar", "desktop")
    assert sent[-1][1]["route"] == "city"
    assert "no sidebar" in ui_apps.handle("hide navigation", "desktop")
