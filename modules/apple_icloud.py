"""Apple iCloud – Mail, Calendar, Contacts (and legacy Reminders) for the owner's own Apple account.

Apple offers no OAuth API for these: iCloud speaks the open standards instead – IMAP/SMTP (mail), CalDAV (calendars,
legacy reminders) and CardDAV (contacts) – and accepts an *app-specific password* (account.apple.com → Sign-In and
Security → App-Specific Passwords), never the real Apple ID password. The app-specific password is stored encrypted in
the JARVIS secret store, can only be set from the desktop, is never returned or logged, and can be revoked at Apple at
any time.

Not reachable – Apple publishes no API for them: Photos, Find My, iMessage, Notes, iCloud Drive, and Reminders created
after the iOS 13 "upgraded reminders" change.

Sending mail is "dangerous" (always needs approval); drafts and events are "moderate"; reading is safe. Disabled until
the owner enables it and enters the Apple ID + app-specific password.
"""
from __future__ import annotations

import email
import email.utils
import html
import imaplib
import re
import smtplib
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.header import decode_header, make_header
from email.mime.text import MIMEText
from urllib.parse import urljoin

import httpx

from modules.base import Field, Module, ModuleError
from modules.manager import manager

IMAP_HOST, IMAP_PORT = "imap.mail.me.com", 993
SMTP_HOST, SMTP_PORT = "smtp.mail.me.com", 587
CALDAV_URL = "https://caldav.icloud.com/"
CARDDAV_URL = "https://contacts.icloud.com/"
NS = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:caldav", "a": "urn:ietf:params:xml:ns:carddav",
      "cs": "http://calendarserver.org/ns/", "ic": "http://apple.com/ns/ical/"}
MAX_TEXT = 12000
CONTACTS_TTL = 300


class AppleError(ModuleError):
    pass


def _hdr(v: str | None) -> str:
    if not v:
        return ""
    try:
        return str(make_header(decode_header(v)))
    except Exception:
        return v


def _text_of(msg: email.message.Message) -> str:
    """Plain text of a message: text/plain preferred, else HTML stripped."""
    plain, htm = None, None
    for part in (msg.walk() if msg.is_multipart() else [msg]):
        if part.get_content_maintype() == "multipart" or part.get("Content-Disposition", "").startswith("attachment"):
            continue
        try:
            payload = part.get_payload(decode=True) or b""
            text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        except Exception:
            continue
        if part.get_content_type() == "text/plain" and plain is None:
            plain = text
        elif part.get_content_type() == "text/html" and htm is None:
            htm = text
    if plain is None and htm is not None:
        plain = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", " ", htm)))
        plain = re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", plain))
    return (plain or "").strip()[:MAX_TEXT]


def _imap_quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def parse_vcards(text: str) -> list[dict]:
    """Minimal vCard 3/4 reader: name, organisation, emails, phones (enough to search contacts)."""
    out = []
    unfolded = re.sub(r"\r?\n[ \t]", "", text)
    for card in re.findall(r"BEGIN:VCARD(.*?)END:VCARD", unfolded, flags=re.S | re.I):
        c = {"name": "", "organisation": "", "emails": [], "phones": []}
        for line in card.splitlines():
            if ":" not in line:
                continue
            key, val = line.split(":", 1)
            prop = key.split(";")[0].split(".")[-1].upper()
            val = val.replace("\\,", ",").replace("\\;", ";").replace("\\n", " ").strip()
            if prop == "FN":
                c["name"] = val
            elif prop == "N" and not c["name"]:
                parts = [p for p in val.split(";") if p]
                c["name"] = " ".join(reversed(parts[:2])) if parts else ""
            elif prop == "ORG":
                c["organisation"] = val.replace(";", " ").strip()
            elif prop == "EMAIL" and val:
                c["emails"].append(val)
            elif prop == "TEL" and val:
                c["phones"].append(val)
        if c["name"] or c["emails"] or c["phones"]:
            out.append(c)
    return out


class Apple(Module):
    id = "apple"
    name = "Apple iCloud"
    description = "Your Apple account: iCloud Mail (read, drafts, send with approval), Calendar, Contacts, legacy Reminders."
    homepage = "https://account.apple.com"
    kind = "external-service"
    agent = "apple"
    requirements = ("Your Apple ID email and an app-specific password (account.apple.com → Sign-In and Security → "
                    "App-Specific Passwords). Two-factor authentication must be on for your Apple ID.")
    fields = [
        Field("apple_id", "Apple ID email", desktop_only=True,
              help="The email you sign in to iCloud with (e.g. name@icloud.com)."),
        Field("mail_address", "iCloud Mail address", desktop_only=True,
              help="Only needed for Mail when your Apple ID is not an Apple address (e.g. a Gmail Apple ID): your "
                   "@icloud.com address. iCloud Mail logs in and sends with it. Leave empty if your Apple ID ends in "
                   "@icloud.com, @me.com or @mac.com."),
        Field("app_password", "App-specific password", secret=True,
              help="Create one at account.apple.com → Sign-In and Security → App-Specific Passwords (format xxxx-xxxx-xxxx-xxxx). "
                   "Never your real Apple ID password."),
    ]
    deep_check_ttl = 600

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._dav: dict[str, dict] = {}            # base url -> {"home": url}
        self._contacts: tuple[float, list[dict]] | None = None
        self.service_status: dict = {}

    # ---- credentials / health ----------------------------------------------------------------------------------
    def creds(self) -> tuple[str, str]:
        user, pw = (self.cfg("apple_id") or "").strip(), (self.cfg("app_password") or "").strip()
        if not user or not pw:
            raise AppleError("Apple ID and app-specific password not set – JARVIS → Modules → Apple iCloud (desktop).")
        return user, pw

    def mail_user(self) -> str:
        """iCloud Mail only accepts an Apple address (@icloud.com / @me.com / @mac.com) for IMAP and SMTP."""
        user, _ = self.creds()
        addr = (self.cfg("mail_address") or "").strip() or user
        if not re.search(r"@(icloud|me|mac)\.com$", addr, re.I):
            raise AppleError("iCloud Mail needs your @icloud.com address (your Apple ID is not an Apple address) – add it "
                             "under Modules → Apple iCloud → iCloud Mail address. If you have none, turn on iCloud Mail "
                             "on your iPhone: Settings → [your name] → iCloud → iCloud Mail.")
        return addr

    def check_installed(self):
        return True, "built in (IMAP/SMTP, CalDAV, CardDAV – no extra software)"

    def check_configured(self):
        try:
            self.creds()
        except AppleError as exc:
            return False, str(exc)
        return True, "Apple ID and app-specific password set"

    def check_running(self):
        return None, "cloud service"

    PROBES = {
        "Mail": lambda self: self._imap().logout(),
        "Calendar": lambda self: self._home(CALDAV_URL, "c", "calendar-home-set"),
        "Contacts": lambda self: self._home(CARDDAV_URL, "a", "addressbook-home-set"),
    }

    def check_connection(self):
        try:
            self.creds()
        except AppleError as exc:
            return False, str(exc)
        ok, bad = [], {}
        for name, probe in self.PROBES.items():
            try:
                probe(self)
                ok.append(name)
            except Exception as exc:
                bad[name] = self._why(exc)
        self.service_status = {"working": ok, "failing": bad}
        if not ok:
            return False, next(iter(bad.values()))
        detail = "working: " + ", ".join(ok)
        if bad:
            detail += " · not working: " + "; ".join(f"{k} ({v})" for k, v in bad.items())
        return True, detail

    def selftest(self):
        ok, why = self.check_connection()
        return {"ok": ok, "detail": why}

    def _why(self, exc: Exception) -> str:
        msg = self.redact(str(exc))
        if isinstance(exc, AppleError):
            return msg
        if isinstance(exc, (imaplib.IMAP4.error, smtplib.SMTPAuthenticationError)) and re.search(r"auth|login|credential|535|invalid", msg, re.I):
            return "Apple rejected the Apple ID / app-specific password – check them, or create a new app-specific password."
        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (401, 403):
            return "Apple rejected the Apple ID / app-specific password (401) – check them, or create a new app-specific password."
        if isinstance(exc, (httpx.TransportError, OSError, TimeoutError)):
            return f"Could not reach iCloud ({type(exc).__name__}) – check the internet connection."
        return f"{type(exc).__name__}: {msg[:300]}"

    # ---- mail (IMAP / SMTP) ------------------------------------------------------------------------------------
    def _imap(self) -> imaplib.IMAP4_SSL:
        _, pw = self.creds()
        user = self.mail_user()
        m = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT, timeout=30)
        try:
            m.login(user, pw)
        except Exception:
            try:
                m.logout()
            except Exception:
                pass
            raise
        return m

    def mail_search(self, query: str = "", unread_only: bool = False, limit: int = 10, mailbox: str = "INBOX") -> list[dict]:
        limit = max(1, min(int(limit or 10), 50))
        crit: list[str] = []
        if unread_only:
            crit.append("UNSEEN")
        q = (query or "").strip()
        if q:
            crit += ["OR", "FROM", _imap_quote(q), "SUBJECT", _imap_quote(q)]
        m = self._imap()
        try:
            typ, _ = m.select(_imap_quote(mailbox), readonly=True)
            if typ != "OK":
                raise AppleError(f"Mailbox '{mailbox}' not found")
            typ, data = m.uid("SEARCH", None, *(crit or ["ALL"]))
            uids = (data[0] or b"").split()[-limit:][::-1]
            out = []
            for uid in uids:
                typ, d = m.uid("FETCH", uid, "(FLAGS BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
                hdr = next((x[1] for x in d if isinstance(x, tuple)), b"")
                flags = " ".join(x.decode(errors="replace") if isinstance(x, bytes) else
                                 x[0].decode(errors="replace") for x in d if x)
                msg = email.message_from_bytes(hdr)
                out.append({"id": uid.decode(), "mailbox": mailbox, "from": _hdr(msg.get("From")),
                            "subject": _hdr(msg.get("Subject")), "date": msg.get("Date", ""),
                            "unread": "\\Seen" not in flags})
            return out
        finally:
            m.logout()

    def mail_read(self, message_id: str, mailbox: str = "INBOX") -> dict:
        if not re.fullmatch(r"\d{1,12}", str(message_id)):
            raise ValueError("message_id must be an id from icloud_mail_search")
        m = self._imap()
        try:
            m.select(_imap_quote(mailbox), readonly=True)
            typ, d = m.uid("FETCH", str(message_id), "(BODY.PEEK[])")
            raw = next((x[1] for x in d if isinstance(x, tuple)), None)
            if not raw:
                raise LookupError(f"No message {message_id} in {mailbox}")
            msg = email.message_from_bytes(raw)
            return {"id": str(message_id), "from": _hdr(msg.get("From")), "to": _hdr(msg.get("To")),
                    "subject": _hdr(msg.get("Subject")), "date": msg.get("Date", ""),
                    "message_id": msg.get("Message-ID", ""), "body": _text_of(msg)}
        finally:
            m.logout()

    def _compose(self, to: str, subject: str, body: str, reply_to_id: str | None) -> MIMEText:
        user = self.mail_user()
        msg = MIMEText(body, "plain", "utf-8")
        msg["From"], msg["To"], msg["Subject"] = user, to, subject
        msg["Date"] = email.utils.formatdate(localtime=True)
        msg["Message-ID"] = email.utils.make_msgid(domain="icloud.com")
        if reply_to_id:
            orig = self.mail_read(reply_to_id)
            if orig.get("message_id"):
                msg["In-Reply-To"] = msg["References"] = orig["message_id"]
        return msg

    def mail_draft(self, to: str, subject: str, body: str, reply_to_id: str | None = None) -> dict:
        msg = self._compose(to, subject, body, reply_to_id)
        m = self._imap()
        try:
            typ, d = m.append('"Drafts"', "(\\Draft)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
            if typ != "OK":
                raise AppleError(f"iCloud refused to save the draft: {d}")
        finally:
            m.logout()
        return {"saved_to": "Drafts", "to": to, "subject": subject}

    def mail_send(self, to: str, subject: str, body: str, reply_to_id: str | None = None) -> dict:
        _, pw = self.creds()
        user = self.mail_user()
        msg = self._compose(to, subject, body, reply_to_id)
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30) as s:
            s.starttls()
            s.login(user, pw)
            refused = s.sendmail(user, [a for _, a in email.utils.getaddresses([to])], msg.as_string())
        if refused:
            raise AppleError(f"iCloud refused some recipients: {', '.join(refused)}")
        return {"sent": True, "to": to, "subject": subject}

    # ---- DAV helpers ---------------------------------------------------------------------------------------------
    def _req(self, method: str, url: str, body: str | None = None, depth: str | None = None, **headers) -> httpx.Response:
        user, pw = self.creds()
        h = {"Content-Type": "application/xml; charset=utf-8", **headers}
        if depth is not None:
            h["Depth"] = depth
        r = httpx.request(method, url, content=body, headers=h, auth=(user, pw), timeout=30, follow_redirects=True)
        r.raise_for_status()
        return r

    def _propfind(self, url: str, props: str, depth: str = "0") -> tuple[ET.Element, str]:
        body = f'<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:c="{NS["c"]}" xmlns:a="{NS["a"]}" xmlns:cs="{NS["cs"]}"><d:prop>{props}</d:prop></d:propfind>'
        r = self._req("PROPFIND", url, body, depth)
        return ET.fromstring(r.content), str(r.url)

    def _home(self, base: str, ns: str, home_prop: str) -> str:
        with self._lock:
            if base in self._dav:
                return self._dav[base]["home"]
        root, url = self._propfind(base, "<d:current-user-principal/>")
        href = root.find(".//d:current-user-principal/d:href", NS)
        if href is None or not (href.text or "").strip():
            raise AppleError("iCloud did not return your account principal")
        principal = urljoin(url, href.text.strip())
        root, purl = self._propfind(principal, f"<{ns}:{home_prop}/>")
        h = root.find(f".//{ns}:{home_prop}/d:href", NS)
        if h is None:
            raise AppleError(f"iCloud did not return the {home_prop}")
        home = urljoin(purl, h.text.strip())
        with self._lock:
            self._dav[base] = {"home": home}
        return home

    def _collections(self, base: str, ns: str, home_prop: str, kind: str) -> list[dict]:
        home = self._home(base, ns, home_prop)
        root, url = self._propfind(home, "<d:resourcetype/><d:displayname/><c:supported-calendar-component-set/>", "1")
        out = []
        for resp in root.findall("d:response", NS):
            if resp.find(f".//d:resourcetype/{ns}:{kind}", NS) is None:
                continue
            comps = [c.get("name") for c in resp.findall(".//c:supported-calendar-component-set/c:comp", NS)]
            name = resp.findtext(".//d:displayname", default="", namespaces=NS)
            out.append({"url": urljoin(url, resp.findtext("d:href", namespaces=NS)), "name": name, "components": comps})
        return out

    def calendars(self) -> list[dict]:
        return self._collections(CALDAV_URL, "c", "calendar-home-set", "calendar")

    # ---- calendar ------------------------------------------------------------------------------------------------
    def _query(self, cal_url: str, comp: str, start: datetime | None = None, end: datetime | None = None) -> list[tuple[str, str]]:
        tr = (f'<c:time-range start="{start:%Y%m%dT%H%M%SZ}" end="{end:%Y%m%dT%H%M%SZ}"/>' if start and end else "")
        expand = (f'<c:expand start="{start:%Y%m%dT%H%M%SZ}" end="{end:%Y%m%dT%H%M%SZ}"/>' if start and end else "")
        body = (f'<?xml version="1.0"?><c:calendar-query xmlns:d="DAV:" xmlns:c="{NS["c"]}"><d:prop><d:getetag/>'
                f'<c:calendar-data>{expand}</c:calendar-data></d:prop><c:filter><c:comp-filter name="VCALENDAR">'
                f'<c:comp-filter name="{comp}">{tr}</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>')
        root = ET.fromstring(self._req("REPORT", cal_url, body, "1").content)
        return [(urljoin(cal_url, r.findtext("d:href", namespaces=NS)), r.findtext(".//c:calendar-data", default="", namespaces=NS))
                for r in root.findall("d:response", NS)]

    @staticmethod
    def _iso(v) -> str:
        if isinstance(v, datetime):
            return v.isoformat()
        if isinstance(v, date):
            return v.isoformat()
        return str(v or "")

    def calendar_list(self, days: int = 7, query: str | None = None) -> list[dict]:
        from icalendar import Calendar
        now = datetime.now(timezone.utc)
        end = now + timedelta(days=max(1, min(int(days or 7), 90)))
        events = []
        for cal in self.calendars():
            if cal["components"] and "VEVENT" not in cal["components"]:
                continue
            for href, data in self._query(cal["url"], "VEVENT", now, end):
                try:
                    ics = Calendar.from_ical(data)
                except Exception:
                    continue
                for ev in ics.walk("VEVENT"):
                    title = str(ev.get("SUMMARY", ""))
                    if query and query.lower() not in (title + " " + str(ev.get("LOCATION", ""))).lower():
                        continue
                    start = ev.get("DTSTART").dt if ev.get("DTSTART") else None
                    events.append({"id": href, "calendar": cal["name"], "title": title,
                                   "start": self._iso(start), "end": self._iso(ev.get("DTEND").dt if ev.get("DTEND") else ""),
                                   "all_day": isinstance(start, date) and not isinstance(start, datetime),
                                   "location": str(ev.get("LOCATION", ""))})
        return sorted(events, key=lambda e: e["start"])[:100]

    def _pick_calendar(self, name: str | None, comp: str) -> dict:
        cals = [c for c in self.calendars() if not c["components"] or comp in c["components"]]
        if not cals:
            raise AppleError(f"No iCloud calendar accepts {comp}")
        if name:
            match = [c for c in cals if name.lower() in c["name"].lower()]
            if not match:
                raise LookupError(f"No iCloud calendar named '{name}'. Calendars: {', '.join(c['name'] for c in cals)}")
            return match[0]
        return cals[0]

    def calendar_add(self, title: str, start: str, end: str | None = None, calendar: str | None = None,
                     location: str | None = None, notes: str | None = None) -> dict:
        from icalendar import Calendar, Event
        def parse(v):
            return date.fromisoformat(v) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) else datetime.fromisoformat(v)
        s = parse(start)
        e = parse(end) if end else (s + timedelta(days=1) if not isinstance(s, datetime) else s + timedelta(hours=1))
        if e <= s:
            raise ValueError("end must be after start")
        cal = self._pick_calendar(calendar, "VEVENT")
        uid = f"{uuid.uuid4()}@jarvis"
        ev = Event()
        ev.add("uid", uid)
        ev.add("dtstamp", datetime.now(timezone.utc))
        ev.add("summary", title)
        ev.add("dtstart", s)
        ev.add("dtend", e)
        if location:
            ev.add("location", location)
        if notes:
            ev.add("description", notes)
        ics = Calendar()
        ics.add("prodid", "-//JARVIS//iCloud//EN")
        ics.add("version", "2.0")
        ics.add_component(ev)
        url = cal["url"].rstrip("/") + f"/{uid.split('@')[0]}.ics"
        self._req("PUT", url, ics.to_ical().decode(), None, **{"Content-Type": "text/calendar; charset=utf-8", "If-None-Match": "*"})
        return {"created": True, "id": url, "calendar": cal["name"], "title": title, "start": self._iso(s), "end": self._iso(e)}

    def calendar_delete(self, event_id: str) -> dict:
        home = self._home(CALDAV_URL, "c", "calendar-home-set")
        if not (event_id.startswith(home) and event_id.endswith(".ics")):
            raise ValueError("event_id must be an id from icloud_calendar_list")
        self._req("DELETE", event_id, None, None)
        return {"deleted": event_id}

    def reminders_list(self) -> dict:
        """Legacy (pre-iOS 13) reminders are VTODOs on CalDAV; upgraded Reminders are not reachable by any API."""
        from icalendar import Calendar
        lists = [c for c in self.calendars() if "VTODO" in c["components"]]
        items = []
        for cal in lists:
            for href, data in self._query(cal["url"], "VTODO"):
                try:
                    for t in Calendar.from_ical(data).walk("VTODO"):
                        if str(t.get("STATUS", "")).upper() == "COMPLETED":
                            continue
                        items.append({"list": cal["name"], "title": str(t.get("SUMMARY", "")),
                                      "due": self._iso(t.get("DUE").dt if t.get("DUE") else "")})
                except Exception:
                    continue
        note = None if lists else ("No reminder lists are reachable: Apple moved Reminders to a private format "
                                   "(\"upgraded reminders\", iOS 13+) that has no public API.")
        return {"lists": [c["name"] for c in lists], "open_reminders": items, "note": note}

    # ---- contacts ------------------------------------------------------------------------------------------------
    def _all_contacts(self) -> list[dict]:
        if self._contacts and time.time() - self._contacts[0] < CONTACTS_TTL:
            return self._contacts[1]
        books = self._collections(CARDDAV_URL, "a", "addressbook-home-set", "addressbook")
        cards: list[dict] = []
        body = (f'<?xml version="1.0"?><a:addressbook-query xmlns:d="DAV:" xmlns:a="{NS["a"]}"><d:prop><d:getetag/>'
                f'<a:address-data/></d:prop></a:addressbook-query>')
        for b in books:
            root = ET.fromstring(self._req("REPORT", b["url"], body, "1").content)
            for r in root.findall("d:response", NS):
                cards += parse_vcards(r.findtext(".//a:address-data", default="", namespaces=NS))
        self._contacts = (time.time(), cards)
        return cards

    def contacts_search(self, query: str, limit: int = 20) -> list[dict]:
        q = (query or "").strip().lower()
        if not q:
            raise ValueError("Give a name, email or number to search for")
        digits = re.sub(r"\D", "", q)
        hits = [c for c in self._all_contacts()
                if q in (c["name"] + " " + c["organisation"]).lower() or any(q in e.lower() for e in c["emails"])
                or (len(digits) >= 4 and any(digits in re.sub(r"\D", "", p) for p in c["phones"]))]
        return hits[:max(1, min(int(limit or 20), 100))]


apple = manager.register(Apple())
S = {"type": "string"}
N = {"type": "integer"}
B = {"type": "boolean"}


def _p(req=None, **props):
    return {"type": "object", "properties": props, "required": list(req or [])}


def _friendly(fn):
    """iCloud errors become one plain sentence (what failed, what to do); secrets are redacted."""
    import functools

    @functools.wraps(fn)
    def run(a):
        try:
            return fn(a)
        except (AppleError, ValueError, KeyError, LookupError):
            raise
        except Exception as exc:
            raise AppleError(apple._why(exc)) from None
    return run


@manager.tool("apple", "icloud_mail_search", "Search the owner's iCloud Mail (sender or subject contains the text; optionally unread only). Returns ids for icloud_mail_read.",
              _p(query=S, unread_only=B, limit=N, mailbox=S))
@_friendly
def _mail_search(a):
    return apple.mail_search(a.get("query") or "", bool(a.get("unread_only")), a.get("limit") or 10, a.get("mailbox") or "INBOX")


@manager.tool("apple", "icloud_mail_read", "Read one iCloud Mail message in full by id (from icloud_mail_search). Does not mark it as read.",
              _p(["message_id"], message_id=S, mailbox=S))
@_friendly
def _mail_read(a):
    return apple.mail_read(a["message_id"], a.get("mailbox") or "INBOX")


@manager.tool("apple", "icloud_mail_draft", "Save an email as a draft in iCloud Mail (not sent). Optional reply_to_id replies to that message.",
              _p(["to", "subject", "body"], to=S, subject=S, body=S, reply_to_id=S), risk="moderate")
@_friendly
def _mail_draft(a):
    return apple.mail_draft(a["to"], a["subject"], a["body"], a.get("reply_to_id"))


@manager.tool("apple", "icloud_mail_send", "Send an email from the owner's iCloud Mail. Always needs the owner's approval. Optional reply_to_id replies to that message.",
              _p(["to", "subject", "body"], to=S, subject=S, body=S, reply_to_id=S), risk="dangerous")
@_friendly
def _mail_send(a):
    return apple.mail_send(a["to"], a["subject"], a["body"], a.get("reply_to_id"))


@manager.tool("apple", "icloud_calendar_list", "List events from the owner's iCloud calendars for the next N days (optional text filter).",
              _p(days=N, query=S))
@_friendly
def _cal_list(a):
    return apple.calendar_list(a.get("days") or 7, a.get("query"))


@manager.tool("apple", "icloud_calendar_add", "Add an event to an iCloud calendar. start/end: ISO date-time (2026-12-24T15:00) or a date for all-day; calendar: name (default: the first).",
              _p(["title", "start"], title=S, start=S, end=S, calendar=S, location=S, notes=S), risk="moderate")
@_friendly
def _cal_add(a):
    return apple.calendar_add(a["title"], a["start"], a.get("end"), a.get("calendar"), a.get("location"), a.get("notes"))


@manager.tool("apple", "icloud_calendar_delete", "Delete an iCloud calendar event by id (from icloud_calendar_list).",
              _p(["event_id"], event_id=S), risk="dangerous")
@_friendly
def _cal_delete(a):
    return apple.calendar_delete(a["event_id"])


@manager.tool("apple", "icloud_contacts_search", "Search the owner's iCloud contacts by name, organisation, email or phone number.",
              _p(["query"], query=S, limit=N))
@_friendly
def _contacts(a):
    return apple.contacts_search(a["query"], a.get("limit") or 20)


@manager.tool("apple", "icloud_reminders_list", "Open reminders from legacy iCloud reminder lists (reminders upgraded in iOS 13+ are not reachable by any API).")
@_friendly
def _reminders(a):
    return apple.reminders_list()
