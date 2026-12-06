"""Apple iCloud module against fake iCloud servers: CalDAV/CardDAV discovery and parsing, IMAP search/read without
marking read, sending needs approval, the app-specific password is desktop-only and never returned or logged, and
errors are plain sentences."""
import email
import imaplib

import httpx
import pytest
from fastapi.testclient import TestClient

import modules  # noqa: F401
from modules import apple_icloud as ap
from modules.manager import manager
from core.orchestration.registry import registry
from security.auth import Principal

DESK = Principal(username="owner", client="desktop")
PW = "abcd-efgh-ijkl-mnop"

PRINCIPAL = '<d:multistatus xmlns:d="DAV:"><d:response><d:href>/</d:href><d:propstat><d:prop><d:current-user-principal><d:href>/123/principal/</d:href></d:current-user-principal></d:prop></d:propstat></d:response></d:multistatus>'
CAL_HOME = '<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:response><d:href>/123/principal/</d:href><d:propstat><d:prop><c:calendar-home-set><d:href>https://p1-caldav.icloud.com/123/calendars/</d:href></c:calendar-home-set></d:prop></d:propstat></d:response></d:multistatus>'
CALS = '''<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
<d:response><d:href>/123/calendars/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop></d:propstat></d:response>
<d:response><d:href>/123/calendars/home/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/><c:calendar/></d:resourcetype><d:displayname>Home</d:displayname>
<c:supported-calendar-component-set><c:comp name="VEVENT"/></c:supported-calendar-component-set></d:prop></d:propstat></d:response></d:multistatus>'''
EVENTS = '''<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:response><d:href>/123/calendars/home/e1.ics</d:href><d:propstat><d:prop>
<c:calendar-data>BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:e1
SUMMARY:Dentist
DTSTART:20261210T090000Z
DTEND:20261210T100000Z
LOCATION:Plymouth
END:VEVENT
END:VCALENDAR
</c:calendar-data></d:prop></d:propstat></d:response></d:multistatus>'''
BOOK_HOME = '<d:multistatus xmlns:d="DAV:" xmlns:a="urn:ietf:params:xml:ns:carddav"><d:response><d:href>/123/principal/</d:href><d:propstat><d:prop><a:addressbook-home-set><d:href>https://p1-contacts.icloud.com/123/carddavhome/</d:href></a:addressbook-home-set></d:prop></d:propstat></d:response></d:multistatus>'
BOOKS = '<d:multistatus xmlns:d="DAV:" xmlns:a="urn:ietf:params:xml:ns:carddav"><d:response><d:href>/123/carddavhome/card/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/><a:addressbook/></d:resourcetype><d:displayname>Card</d:displayname></d:prop></d:propstat></d:response></d:multistatus>'
CARDS = '''<d:multistatus xmlns:d="DAV:" xmlns:a="urn:ietf:params:xml:ns:carddav"><d:response><d:href>/123/carddavhome/card/1.vcf</d:href><d:propstat><d:prop><a:address-data>BEGIN:VCARD
VERSION:3.0
N:Smith;Alice;;;
FN:Alice Smith
item1.EMAIL;type=INTERNET:alice@example.com
TEL;type=CELL:+44 7700 900123
END:VCARD
</a:address-data></d:prop></d:propstat></d:response></d:multistatus>'''


@pytest.fixture
def dav(monkeypatch):
    seen = []

    def fake(method, url, content=None, headers=None, auth=None, **kw):
        seen.append((method, url, headers, content))
        assert auth == ("me@icloud.com", PW)
        if auth[1] != PW:
            return httpx.Response(401, request=httpx.Request(method, url))
        body = {("PROPFIND", "https://caldav.icloud.com/"): PRINCIPAL,
                ("PROPFIND", "https://caldav.icloud.com/123/principal/"): CAL_HOME,
                ("PROPFIND", "https://p1-caldav.icloud.com/123/calendars/"): CALS,
                ("REPORT", "https://p1-caldav.icloud.com/123/calendars/home/"): EVENTS,
                ("PROPFIND", "https://contacts.icloud.com/"): PRINCIPAL,
                ("PROPFIND", "https://contacts.icloud.com/123/principal/"): BOOK_HOME,
                ("PROPFIND", "https://p1-contacts.icloud.com/123/carddavhome/"): BOOKS,
                ("REPORT", "https://p1-contacts.icloud.com/123/carddavhome/card/"): CARDS}.get((method, url))
        if method in ("PUT", "DELETE"):
            return httpx.Response(201 if method == "PUT" else 204, request=httpx.Request(method, url))
        assert body, (method, url)
        return httpx.Response(207, text=body, request=httpx.Request(method, url))
    monkeypatch.setattr(ap.httpx, "request", fake)
    monkeypatch.setattr(ap.apple, "creds", lambda: ("me@icloud.com", PW))
    ap.apple._dav.clear()
    ap.apple._contacts = None
    return seen


def test_calendar_discovery_list_add_delete(dav):
    ev = ap.apple.calendar_list(30)
    assert ev == [{"id": "https://p1-caldav.icloud.com/123/calendars/home/e1.ics", "calendar": "Home", "title": "Dentist",
                   "start": "2026-12-10T09:00:00+00:00", "end": "2026-12-10T10:00:00+00:00", "all_day": False, "location": "Plymouth"}]
    made = ap.apple.calendar_add("Lunch", "2026-12-24T13:00", calendar="home")
    put = next(s for s in dav if s[0] == "PUT")
    assert put[2]["If-None-Match"] == "*" and "SUMMARY:Lunch" in put[3] and made["calendar"] == "Home"
    assert ap.apple.calendar_add("Holiday", "2026-12-25")["end"] == "2026-12-26"
    with pytest.raises(ValueError):
        ap.apple.calendar_delete("https://evil.example/x.ics")       # only ids under the owner's calendar home
    assert ap.apple.calendar_delete(ev[0]["id"])["deleted"] == ev[0]["id"]


def test_contacts_search_by_name_email_phone(dav):
    assert ap.apple.contacts_search("alice")[0]["emails"] == ["alice@example.com"]
    assert ap.apple.contacts_search("900123")[0]["name"] == "Alice Smith"
    assert ap.apple.contacts_search("nobody") == []


def test_reminders_honest_when_unreachable(dav):
    r = ap.apple.reminders_list()
    assert r["lists"] == [] and "no public API" in r["note"]


class FakeIMAP:
    log = []

    def __init__(self, host, port, timeout=None):
        assert (host, port) == (ap.IMAP_HOST, ap.IMAP_PORT)

    def login(self, u, p):
        if p != PW:
            raise imaplib.IMAP4.error("[AUTHENTICATIONFAILED] Authentication failed.")

    def select(self, mb, readonly=False):
        FakeIMAP.log.append(("select", mb, readonly))
        return "OK", [b"1"]

    def uid(self, cmd, *args):
        FakeIMAP.log.append((cmd, args))
        if cmd == "SEARCH":
            return "OK", [b"7 9"]
        raw = (b"From: Bob <bob@x.com>\r\nSubject: Hi\r\nDate: Sat, 5 Dec 2026\r\nMessage-ID: <m9@x>\r\n\r\nBody text")
        return "OK", [(b"9 (UID 9 FLAGS () BODY[] {10}", raw), b")"]

    def append(self, mb, flags, t, msg):
        FakeIMAP.log.append(("append", mb, flags))
        return "OK", [b""]

    def logout(self):
        pass


def test_mail_search_read_draft(monkeypatch):
    monkeypatch.setattr(ap.imaplib, "IMAP4_SSL", FakeIMAP)
    monkeypatch.setattr(ap.apple, "creds", lambda: ("me@icloud.com", PW))
    FakeIMAP.log.clear()
    res = ap.apple.mail_search("bob", unread_only=True, limit=5)
    assert res[0] == {"id": "9", "mailbox": "INBOX", "from": "Bob <bob@x.com>", "subject": "Hi", "date": "Sat, 5 Dec 2026", "unread": True}
    search = next(a for c, *a in FakeIMAP.log if c == "SEARCH")[0]
    assert search[1:] == ("UNSEEN", "OR", "FROM", '"bob"', "SUBJECT", '"bob"')
    assert all(l[2] is True for l in FakeIMAP.log if l[0] == "select")              # read-only: nothing marked read
    assert ap.apple.mail_read("9")["body"] == "Body text"
    assert all("PEEK" in str(a) for c, *a in FakeIMAP.log if c == "FETCH")
    assert ap.apple.mail_draft("bob@x.com", "Re: Hi", "ok", reply_to_id="9")["saved_to"] == "Drafts"
    with pytest.raises(ValueError):
        ap.apple.mail_read("1 OR 2")


def test_bad_password_is_a_plain_sentence(monkeypatch):
    monkeypatch.setattr(ap.imaplib, "IMAP4_SSL", FakeIMAP)
    monkeypatch.setattr(ap.apple, "creds", lambda: ("me@icloud.com", "wrong-password-x"))
    monkeypatch.setattr(manager, "available", lambda mid: (True, "ok"))
    out = registry.execute("icloud_mail_search", {"query": "x"}, DESK)
    assert out["ok"] is False and "Apple rejected the Apple ID / app-specific password" in str(out)


def test_sending_needs_approval_even_on_desktop(monkeypatch):
    monkeypatch.setattr(manager, "available", lambda mid: (True, "ok"))
    sent = []
    monkeypatch.setattr(ap.apple, "mail_send", lambda *a, **k: sent.append(a))
    res = registry.execute("icloud_mail_send", {"to": "a@x.com", "subject": "s", "body": "b"}, DESK)
    assert res.get("pending_approval") and not sent and registry.tools["icloud_mail_send"].risk == "dangerous"


def test_password_desktop_only_and_never_returned():
    from backend.api.app import app
    from security import auth
    if not auth.db.one("SELECT 1 FROM users WHERE username='remoteowner'"):
        auth.create_user("remoteowner", "remote-password-123")
    tok = auth.issue_token("remoteowner", "owner", "remote")
    with TestClient(app, client=("100.64.0.9", 5000)) as phone:
        r = phone.put("/api/modules/apple/config", headers={"Authorization": f"Bearer {tok}"}, json={"values": {"app_password": PW}})
        assert r.status_code == 403
    ap.apple.set_cfg({"apple_id": "me@icloud.com", "app_password": PW})
    try:
        cfg = {c["key"]: c for c in ap.apple.public_config()}
        assert cfg["app_password"]["value"] == "•••" and PW not in str(ap.apple.public_config())
        assert PW not in ap.apple.redact(f"login failed for {PW}")
    finally:
        from security.secrets import secret_store
        secret_store.set("module.apple.app_password", "")
        ap.apple.set_cfg({"apple_id": ""})


def test_mail_needs_an_apple_address_when_apple_id_is_gmail(monkeypatch):
    monkeypatch.setattr(ap.imaplib, "IMAP4_SSL", FakeIMAP)
    monkeypatch.setattr(ap.apple, "creds", lambda: ("me@gmail.com", PW))
    cfg = {"mail_address": ""}
    monkeypatch.setattr(ap.apple, "cfg", lambda k, d=None: cfg.get(k, d))
    with pytest.raises(ap.AppleError, match="needs your @icloud.com address"):
        ap.apple.mail_search("x")
    cfg["mail_address"] = "me@icloud.com"
    logins = []
    monkeypatch.setattr(FakeIMAP, "login", lambda self, u, p: logins.append(u))
    ap.apple.mail_search("x")
    assert logins == ["me@icloud.com"]
