"""Google module: tools behave correctly against a fake Google API, sending needs approval, connecting is desktop-only,
the OAuth redirect listener rejects forged state, and tokens never appear in any response."""
import base64
import time
import urllib.parse
import urllib.request

import pytest
from fastapi.testclient import TestClient

import modules  # noqa: F401
from modules import google_workspace as gw
from modules.manager import manager
from core.orchestration.registry import registry
from security.auth import Principal


class Call:
    def __init__(self, result):
        self.result = result

    def execute(self):
        return self.result


class FakeGmail:
    def __init__(self):
        self.sent = []

    def users(self):
        return self

    def messages(self):
        return self

    def drafts(self):
        return self

    def getProfile(self, userId):
        return Call({"emailAddress": "owner@example.com"})

    def list(self, **kw):
        return Call({"messages": [{"id": "m1"}]})

    def get(self, userId, id, format, metadataHeaders=None):
        hdrs = [{"name": "From", "value": "Alice <a@x.com>"}, {"name": "Subject", "value": "Dinner"},
                {"name": "Date", "value": "Sat, 5 Dec 2026"}, {"name": "Message-ID", "value": "<abc@x>"}]
        body = base64.urlsafe_b64encode(b"See you at 8.").decode()
        return Call({"id": id, "threadId": "t1", "labelIds": ["UNREAD"], "snippet": "See you at 8",
                     "payload": {"headers": hdrs, "mimeType": "text/plain", "body": {"data": body}}})

    def send(self, userId, body):
        self.sent.append(body)
        return Call({"id": "s1"})

    def create(self, userId, body):
        return Call({"id": "d1"})


@pytest.fixture
def fake(monkeypatch):
    g = FakeGmail()
    monkeypatch.setattr(gw.google, "svc", lambda api, version: g)
    monkeypatch.setattr(manager, "available", lambda mid: (True, "ok"))
    return g


def test_gmail_search_and_read(fake):
    r = gw.google.gmail_search("is:unread", 5)
    assert r == [{"id": "m1", "thread_id": "t1", "from": "Alice <a@x.com>", "subject": "Dinner", "date": "Sat, 5 Dec 2026",
                  "snippet": "See you at 8", "unread": True}]
    assert gw.google.gmail_read("m1")["body"] == "See you at 8."


def test_reply_keeps_thread(fake):
    gw.google.gmail_send("a@x.com", "Re: Dinner", "Great", reply_to_id="m1")
    sent = fake.sent[0]
    raw = base64.urlsafe_b64decode(sent["raw"]).decode()
    assert sent["threadId"] == "t1" and "In-Reply-To: <abc@x>" in raw


def test_sending_needs_approval_reading_does_not(fake):
    remote = Principal(username="owner", client="remote")
    desk = Principal(username="owner", client="desktop")
    assert registry.execute("gmail_search", {"query": "is:unread"}, desk)["ok"]
    res = registry.execute("gmail_send", {"to": "a@x.com", "subject": "s", "body": "b"}, desk)
    assert res.get("pending_approval") and not fake.sent                     # even from the desktop
    assert registry.execute("gmail_draft", {"to": "a@x.com", "subject": "s", "body": "b"}, remote).get("pending_approval")
    assert registry.tools["gmail_send"].risk == "dangerous"


def test_tools_refused_while_module_not_operational():
    out = registry.execute("gmail_search", {"query": "x"}, Principal(username="owner", client="desktop"))
    assert out["ok"] is False


def test_connect_flow_builds_secure_url_and_rejects_forged_state(monkeypatch):
    monkeypatch.setattr(gw.subprocess, "Popen", lambda *a, **k: None)      # do not open a browser in tests
    gw.google.connect_state = {"state": "idle"}
    res = gw.google.connect()
    q = urllib.parse.parse_qs(urllib.parse.urlparse(res["url"]).query)
    assert q["redirect_uri"][0].startswith("http://localhost:") and q["code_challenge_method"] == ["S256"]
    assert q["access_type"] == ["offline"] and "gmail.compose" in q["scope"][0] and "drive.readonly" in q["scope"][0]
    port = urllib.parse.urlparse(q["redirect_uri"][0]).port
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/?code=evil&state=forged", timeout=10) as r:
        assert b"Not connected" in r.read()
    for _ in range(50):
        if gw.google.connect_state["state"] != "waiting":
            break
        time.sleep(0.1)
    assert gw.google.connect_state["state"] == "failed" and "state mismatch" in gw.google.connect_state["error"]


def test_connect_is_desktop_only_and_status_has_no_token(monkeypatch):
    from backend.api.app import app
    from security import auth
    from core.config import settings
    if not auth.db.one("SELECT 1 FROM users WHERE username='remoteowner'"):
        auth.create_user("remoteowner", "remote-password-123")
    tok = auth.issue_token("remoteowner", "owner", "remote")
    with TestClient(app, client=("100.64.0.9", 5000)) as phone:
        h = {"Authorization": f"Bearer {tok}"}
        assert phone.post("/api/google/connect", headers=h).status_code == 403
        assert phone.post("/api/google/disconnect", headers=h).status_code == 403
        st = phone.get("/api/google", headers=h).json()
        assert "url" not in st["connect"] and "token" not in str(st).lower().replace("connect", "")


class _Err(Exception):
    pass


def test_one_disabled_api_does_not_block_the_others(monkeypatch):
    monkeypatch.setattr(gw.google, "credentials", lambda: object())
    probes = dict(gw.Google.PROBES)

    def tasks_off(self):
        raise _Err('Google Tasks API has not been used in project 914438904158 before or it is disabled.')
    monkeypatch.setattr(gw.Google, "PROBES", {**{k: (lambda self: {}) for k in probes}, "Tasks": tasks_off})
    ok, detail = gw.google.check_connection()
    assert ok and "working: Gmail, Calendar, Drive, Contacts" in detail
    assert "Tasks (Tasks API is not enabled for JARVIS's Google Cloud project (project 914438904158)" in detail
    monkeypatch.setattr(gw.Google, "PROBES", {"Gmail": tasks_off})
    assert gw.google.check_connection()[0] is False


def test_tool_errors_are_plain_sentences(monkeypatch):
    monkeypatch.setattr(manager, "available", lambda mid: (True, "ok"))

    def boom(*a, **k):
        raise _Err('<HttpError 403 "Google Tasks API has not been used in project 914438904158 before or it is disabled.">')
    monkeypatch.setattr(gw.google, "tasks_list", boom)
    out = registry.execute("google_tasks_list", {}, Principal(username="owner", client="desktop"))
    assert out["ok"] is False and "HttpError" not in str(out) and "Tasks API is not enabled" in str(out)
