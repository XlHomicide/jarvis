"""Mobile Command Centre: signed-in device tracking and sign-out, Web Push (endpoint allow-list, delivery, expiry),
notification hooks, desktop-only controls, and the AI tools' approval rules."""
import pytest
from fastapi.testclient import TestClient

from core import mobile
from core.config import settings
from core.intelligence import ui_apps
from core.orchestration.registry import registry
from database.db import db
from security import auth
from security.auth import Principal

APPLE = "https://web.push.apple.com/QGuQyavXutnMH9z2Ydfg"
SUB = {"endpoint": APPLE, "keys": {"p256dh": "BOr7ha0Zd3s2Ex7I0HnmMF6RmO4xLq8LmvYJ8lMXuN1lUhcC3SqJbFvXKcY1nT8mPrKf5gq9wXl0e7aQZt7a9Ss",
                                   "auth": "c2VjcmV0YXV0aDEyMzQ1Ng"}}
ORIGIN = "https://kali.example.ts.net"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    db.execute("DELETE FROM remote_sessions")
    db.execute("DELETE FROM push_subscriptions")
    mobile._touched.clear()
    yield


@pytest.fixture
def clients():
    from backend.api.app import app
    if not db.one("SELECT 1 FROM users WHERE username='phoneowner'"):
        auth.create_user("phoneowner", "phone-password-123")
    token = auth.issue_token("phoneowner", "owner", "remote")
    phone = TestClient(app, client=("100.64.0.9", 5000), headers={
        "Origin": ORIGIN, "Authorization": f"Bearer {token}", "X-Forwarded-For": "100.101.1.2",
        "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1"})
    desk = TestClient(app, client=("127.0.0.1", 5000), headers={"Authorization": f"Bearer {settings.desktop_token}"})
    return phone, desk, token


def test_device_names():
    assert mobile.device_name("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0) AppleWebKit Version/18.0 Mobile Safari/604.1") == "iPhone · Safari"
    assert mobile.device_name("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit Chrome/131 Safari/537") == "Linux · Chrome"
    assert mobile.device_name(None) == "Device"


def test_remote_session_is_recorded_and_desktop_can_sign_it_out(clients):
    phone, desk, token = clients
    assert phone.get("/api/me").status_code == 200
    rows = desk.get("/api/mobile").json()["sessions"]
    assert len(rows) == 1 and rows[0]["device"] == "iPhone · Safari" and rows[0]["online"] and rows[0]["ip"] == "100.101.1.2"
    assert "jti" not in rows[0]                                   # revocation handles never leave the server
    assert phone.get("/api/mobile").json()["this_session"] == rows[0]["id"]
    # the phone can't sign devices out; the desktop can, and the token dies at once
    assert phone.post(f"/api/mobile/sessions/{rows[0]['id']}/sign-out").status_code == 403
    assert desk.post(f"/api/mobile/sessions/{rows[0]['id']}/sign-out").status_code == 200
    assert phone.get("/api/me").status_code == 401
    assert desk.get("/api/mobile").json()["sessions"] == []


def test_touch_writes_at_most_once_a_minute(monkeypatch):
    calls = []
    real = db.execute
    monkeypatch.setattr(mobile.db, "execute", lambda *a, **k: calls.append(a) or real(*a, **k))
    for _ in range(5):
        mobile.touch("jti-x", "owner", "iPhone Safari", "100.1.1.1")
    assert len(calls) == 1


def test_push_endpoint_allow_list_blocks_ssrf():
    for bad in ("http://web.push.apple.com/x", "https://127.0.0.1/x", "https://evil.example/web.push.apple.com",
                "https://web.push.apple.com.evil.example/x", "file:///etc/passwd"):
        with pytest.raises(mobile.MobileError):
            mobile.subscribe({**SUB, "endpoint": bad}, "j1", "iPhone", ORIGIN)
    with pytest.raises(mobile.MobileError):
        mobile.subscribe(SUB, "j1", "iPhone", "http://127.0.0.1:8777")          # needs the https tailnet origin
    with pytest.raises(mobile.MobileError):
        mobile.subscribe({"endpoint": APPLE, "keys": {}}, "j1", "iPhone", ORIGIN)
    assert mobile.subscribe(SUB, "j1", "Mozilla (iPhone) Safari", ORIGIN)["subscribed"]
    assert mobile.subscribe({**SUB, "endpoint": "https://fcm.googleapis.com/fcm/send/abc"}, "j2", "Android", ORIGIN)["subscribed"]
    assert len(mobile.subscriptions()) == 2


def test_vapid_key_is_stored_encrypted_and_stable():
    k1, k2 = mobile.public_key(), mobile.public_key()
    assert k1 == k2 and len(k1) == 87                             # 65-byte uncompressed P-256 point, base64url
    raw = db.one("SELECT value FROM secrets WHERE key='vapid_private_key'")["value"]
    assert b"PRIVATE KEY" not in (raw if isinstance(raw, bytes) else raw.encode())


class FakeResp:
    def __init__(self, code):
        self.status_code = code


def test_push_delivery_success_and_expiry(monkeypatch):
    import pywebpush
    sent = []

    def fake(info, data, vapid_private_key, vapid_claims, ttl, timeout, headers):
        sent.append((info["endpoint"], data, vapid_claims, headers))
        if "gone" in info["endpoint"]:
            raise pywebpush.WebPushException("gone", response=FakeResp(410))
    monkeypatch.setattr(pywebpush, "webpush", fake)
    mobile.subscribe(SUB, "j1", "iPhone Safari", ORIGIN)
    mobile.subscribe({**SUB, "endpoint": APPLE + "gone"}, "j2", "iPad Safari", ORIGIN)
    r = mobile.push("Approval required", "system agent wants to run x", wait=True)
    assert r["sent"] == 1 and {x["result"] for x in r["results"]} == {"ok", "expired"}
    assert all(c == {"sub": ORIGIN} for _, _, c, _ in sent) and sent[0][3]["Urgency"] == "high"
    subs = mobile.subscriptions()
    assert len(subs) == 1 and subs[0]["last_ok"]                  # the expired one was removed


def test_notifications_reach_the_phone_by_preference(monkeypatch):
    pushed = []
    monkeypatch.setattr(mobile, "push", lambda *a, **k: pushed.append((a, k)))
    from backend.services.notifications import notify
    mobile.set_prefs(approvals=True, alerts=False)
    notify("Approval required", "x", level="warning", category="approval", desktop=False)
    notify("Disk nearly full", "y", level="warning", category="system", desktop=False)
    assert len(pushed) == 1 and pushed[0][0][0] == "Approval required"
    mobile.set_prefs(alerts=True)
    notify("Disk nearly full", "y", level="warning", category="system", desktop=False)
    notify("FYI", "z", level="info", category="system", desktop=False)
    assert len(pushed) == 2
    mobile.set_prefs(approvals=False, alerts=False)
    notify("Approval required", "x", level="warning", category="approval", desktop=False)
    assert len(pushed) == 2
    mobile.set_prefs(approvals=True)


def test_push_routes(clients, monkeypatch):
    phone, desk, token = clients
    assert phone.post("/api/mobile/push/test").status_code in (409, 429)          # nobody subscribed yet
    assert len(phone.get("/api/mobile/push/key").json()["key"]) == 87
    r = phone.post("/api/mobile/push/subscribe", json={"subscription": {**SUB, "endpoint": "https://evil.example/x"}})
    assert r.status_code == 400
    assert phone.post("/api/mobile/push/subscribe", json={"subscription": SUB}).json()["device"] == "iPhone · Safari"
    sid = mobile.subscriptions()[0]["id"]
    assert phone.delete(f"/api/mobile/push/{sid}").status_code == 403               # removing others' is desktop-only
    assert desk.get("/api/mobile").json()["sessions"][0]["push"] is True
    # signing out on the phone revokes the session and stops its notifications
    assert phone.post("/api/auth/logout").status_code == 200
    assert mobile.subscriptions() == []
    assert desk.get("/api/mobile").json()["sessions"] == []


def test_overview_shape(clients):
    phone, desk, _ = clients
    o = desk.get("/api/mobile").json()
    assert {"connection", "sessions", "faceid_devices", "push", "pending", "history", "tasks"} <= set(o)
    assert o["client"] == "desktop" and "url" in o["connection"] and "funnel" in o["connection"]["tailscale"]


def test_qr_code_is_svg():
    svg = mobile.qr_svg("https://kali.example.ts.net")
    assert svg.lstrip().startswith("<svg") and "path" in svg


def test_tools_follow_the_approval_policy(monkeypatch):
    remote = Principal(username="owner", client="remote")
    desk = Principal(username="owner", client="desktop")
    assert registry.execute("mobile_status", {}, remote)["ok"]
    r = registry.execute("mobile_sign_out_device", {"session_id": 1}, remote)
    assert r.get("pending_approval")                                              # from the phone: needs approval
    db.execute("UPDATE approvals SET status='rejected' WHERE id=?", (r["approval_id"],))
    r = registry.execute("notify_phone", {"message": "hello"}, desk)
    assert r["ok"] and r["result"]["sent"] == 0 and "notifications" in r["result"]["detail"]
    from core import automations
    with pytest.raises(Exception):
        automations.validate_steps([{"tool": "mobile_sign_out_device", "args": {"session_id": 1}}])


def test_mobile_app_opens_by_name():
    assert ui_apps.parse("open the mobile command centre") == {"action": "open", "app": "mobile"}
    assert ui_apps.find("my iPhone").id == "mobile"
    assert ui_apps.parse("open my phone calls") == {"action": "open", "app": "calls"}
