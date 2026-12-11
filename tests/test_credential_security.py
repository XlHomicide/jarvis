"""Credentials never leave the backend, and remote clients cannot reach desktop-only controls."""
import io

import pytest
from fastapi.testclient import TestClient

from backend.api.app import app
from core import discord_bots, trading
from core.config import settings

H = {"Authorization": f"Bearer {settings.desktop_token}"}
LOCAL, REMOTE = ("127.0.0.1", 5000), ("100.64.0.9", 5000)
TOKEN = "A" * 24 + "." + "b" * 6 + "." + "c" * 27


@pytest.fixture
def local():
    with TestClient(app, client=LOCAL) as c:
        yield c


def test_remote_clients_cannot_use_sensitive_endpoints():
    with TestClient(app, client=REMOTE) as c:
        calls = [("post", "/api/vpn/import", {"files": {"file": ("a.ovpn", b"client\nremote a 1\n")}}),
                 ("post", "/api/trading/brokers/connect", {"json": {"key_id": "k", "secret_key": "s"}}),
                 ("post", "/api/trading/real/alpaca/order", {"json": {"symbol": "A", "side": "buy", "qty": 1, "confirm_token": "x", "confirmed": True}}),
                 ("put", "/api/discord/bots/x/token", {"json": {"token": TOKEN}}),
                 ("post", "/api/discord/bots/x/start", {}),
                 ("post", "/api/discovery/install", {"json": {"manifest": "requirements.txt"}}),
                 ("post", "/api/terminal", {"json": {}})]
        for method, url, kw in calls:
            assert getattr(c, method)(url, headers=H, **kw).status_code in (401, 403), url


def test_broker_secret_never_returned(local, monkeypatch):
    trading.secret_store.set("broker.alpaca.key_id", "KEY-SHOULD-NOT-LEAK")
    trading.secret_store.set("broker.alpaca.secret_key", "SECRET-SHOULD-NOT-LEAK")
    try:
        text = local.get("/api/trading/brokers", headers=H).text + local.get("/api/settings", headers=H).text
        assert "SHOULD-NOT-LEAK" not in text
    finally:
        trading.broker_disconnect("alpaca")


def test_discord_token_never_returned_or_logged(local, tmp_path, monkeypatch):
    monkeypatch.setattr(discord_bots, "ROOT", tmp_path)
    assert local.post("/api/discord/bots", json={"name": "Sec Bot", "language": "python", "features": ["moderation"]}, headers=H).status_code == 200
    assert local.put("/api/discord/bots/sec-bot/token", json={"token": TOKEN}, headers=H).status_code == 200
    try:
        (tmp_path / "sec-bot" / "bot.log").write_text(f"connecting with {TOKEN}\n")
        seen = [local.get(u, headers=H).text for u in ("/api/discord/bots", "/api/discord/bots/sec-bot/logs", "/api/discord/bots/sec-bot/tree",
                                                         "/api/discord/bots/sec-bot/file?path=main.py", "/api/settings")]
        assert not any(TOKEN in t for t in seen)
        assert local.put("/api/discord/bots/sec-bot/file", json={"path": "main.py", "content": f"T='{TOKEN}'"}, headers=H).status_code == 400
        ops = local.get("/api/operations?limit=100", headers=H).text
        assert TOKEN not in ops
        import zipfile
        z = zipfile.ZipFile(io.BytesIO(local.get("/api/discord/bots/sec-bot/export", headers=H).content))
        assert not any(TOKEN.encode() in z.read(n) for n in z.namelist())
    finally:
        discord_bots.clear_token("sec-bot")


def test_ai_tools_cannot_read_or_set_secrets():
    from core.orchestration.registry import registry
    for name in ("discord_set_token", "set_bot_token", "broker_connect", "trading_place_order", "vpn_import", "vpn_set_password"):
        assert name not in registry.tools
    t = registry.tools["discord_create_bot"].parameters["properties"]
    assert "token" not in t


def test_emergency_stop_reports_terminals(local):
    r = local.post("/api/emergency_stop", headers=H).json()
    assert {"terminal_programs_interrupted", "background_jobs_stopped", "downloads_cancelled", "speech_stopped"} <= set(r)


def test_remote_clients_cannot_change_vpn_tor_or_open_installers():
    with TestClient(app, client=REMOTE) as c:
        for method, url, kw in [("post", "/api/nordvpn/set", {"json": {"name": "killswitch", "value": "on", "confirm": True}}),
                                ("get", "/api/nordvpn/installer", {}), ("post", "/api/nordvpn/terminal", {"json": {"what": "install"}}),
                                ("put", "/api/tor/config", {"json": {"socks_port": 9300}}), ("get", "/api/tor/log", {}),
                                ("post", "/api/nordvpn/connect", {"json": {"country": "Germany", "force": True}})]:
            assert getattr(c, method)(url, headers=H, **kw).status_code in (401, 403), url


def test_privacy_tools_exist_and_none_can_touch_killswitch_or_credentials():
    from core.orchestration.registry import registry
    names = {n for n, t in registry.tools.items() if t.agent == "vpn"}
    assert {"nordvpn_connect", "nordvpn_disconnect", "nordvpn_status", "tor_start", "tor_stop", "tor_check", "nordvpn_diagnose", "privacy_status"} <= names
    assert not any("kill" in n or "login" in n or "token" in n or "password" in n or "install" in n for n in names)
    assert registry.tools["nordvpn_connect"].assess({})[0] == "moderate" and registry.tools["tor_start"].assess({})[0] == "moderate"


def test_kill_switch_needs_explicit_confirmation_even_on_the_desktop(local):
    r = local.post("/api/nordvpn/set", json={"name": "killswitch", "value": "on"}, headers=H)
    assert r.status_code == 400 and "blocks ALL internet traffic" in r.json()["detail"]
