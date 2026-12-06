"""Google – Gmail, Calendar, Drive, Contacts and Tasks for the owner's own Google account.

* OAuth "installed app" client: secrets/google_client_secret.json (owner-only, git-ignored).
* Connecting (desktop only): JARVIS opens Google's consent page in the desktop browser; Google redirects back to a
  one-time listener on 127.0.0.1 (PKCE + state check). The resulting token is stored encrypted in the JARVIS secret
  store (never shown, never logged) and refreshed automatically. Disconnecting revokes it at Google and deletes it.
* Scopes, least needed for what the owner asked for: Gmail read + compose (drafts / send), Calendar events,
  Drive read-only, Contacts read-only, Tasks.
* Sending an email is "dangerous" (always needs the owner's approval); creating drafts, events and tasks is
  "moderate"; reading is safe. Disabled until the owner enables it and connects an account.
"""
from __future__ import annotations

import base64
import html
import json
import re
import secrets as pysecrets
import socket
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from email.mime.text import MIMEText
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from modules.base import Module, ModuleError
from modules.manager import manager

ROOT = Path(__file__).resolve().parent.parent
CLIENT_FILE = ROOT / "secrets" / "google_client_secret.json"
TOKEN_KEY = "module.google.token"
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/contacts.readonly",
    "https://www.googleapis.com/auth/tasks",
]
CONNECT_TIMEOUT = 300
MAX_TEXT = 12000


class Google(Module):
    id = "google"
    name = "Google"
    description = "Your Google account: Gmail (read, drafts, send with approval), Calendar, Drive (read), Contacts, Tasks."
    homepage = "https://console.cloud.google.com/apis/credentials"
    kind = "external-service"
    agent = "google"
    requirements = "Google OAuth desktop client (secrets/google_client_secret.json) with the Gmail, Calendar, Drive, People and Tasks APIs enabled; connect your account in Settings → Google."
    fields = []
    deep_check_ttl = 600

    def __init__(self) -> None:
        self._services: dict = {}
        self._creds = None
        self._lock = threading.Lock()
        self.connect_state: dict = {"state": "idle"}
        self.service_status: dict = {}

    # ---- health -----------------------------------------------------------------------------------------------
    def check_installed(self):
        try:
            import google_auth_oauthlib  # noqa: F401
            import googleapiclient  # noqa: F401
        except ImportError as exc:
            return False, f"Google libraries missing ({exc.name}) – pip install -r requirements.txt"
        if not CLIENT_FILE.exists():
            return False, f"OAuth client file missing: {CLIENT_FILE}"
        return True, "libraries and OAuth client present"

    def check_configured(self):
        from security.secrets import secret_store
        if not secret_store.get(TOKEN_KEY):
            return False, "No Google account connected – Settings → Google → Connect (desktop)."
        return True, "account connected"

    def check_running(self):
        return None, "cloud service"

    # one cheap read per service: a disabled API only affects its own tools, not the whole module
    PROBES = {
        "Gmail": lambda self: self.svc("gmail", "v1").users().getProfile(userId="me").execute(),
        "Calendar": lambda self: self.svc("calendar", "v3").calendarList().list(maxResults=1).execute(),
        "Drive": lambda self: self.svc("drive", "v3").about().get(fields="user").execute(),
        "Contacts": lambda self: self.svc("people", "v1").people().connections().list(
            resourceName="people/me", personFields="names", pageSize=1).execute(),
        "Tasks": lambda self: self.svc("tasks", "v1").tasklists().list(maxResults=1).execute(),
    }

    def check_connection(self):
        """Operational when the sign-in works and at least one service answers; the detail names any service whose
        API is not enabled (its own tools then report that clearly)."""
        try:
            self.credentials()
        except ModuleError as exc:
            return False, str(exc)
        except Exception as exc:
            return False, self._why(exc)
        ok, bad = [], {}
        for name, probe in self.PROBES.items():
            try:
                probe(self)
                ok.append(name)
            except Exception as exc:
                bad[name] = self._why(exc)
        self.service_status = {"working": ok, "failing": bad}
        if not ok:
            first = next(iter(bad.values()), "no Google service answered")
            return False, first
        detail = "working: " + ", ".join(ok)
        if bad:
            detail += " · not working: " + "; ".join(f"{k} ({v})" for k, v in bad.items())
        return True, detail

    def selftest(self):
        ok, why = self.check_connection()
        return {"ok": ok, "detail": why}

    # ---- credentials ------------------------------------------------------------------------------------------
    def _why(self, exc: Exception) -> str:
        msg = str(exc)
        if "accessNotConfigured" in msg or "has not been used in project" in msg or "is disabled" in msg:
            api = re.search(r"(Gmail|Calendar|Drive|People|Tasks)[^.]*API", msg)
            proj = re.search(r"project (\d+)", msg)
            name = api.group(0) if api else "This Google API"
            where = f" (project {proj.group(1)})" if proj else ""
            return (f"{name} is not enabled for JARVIS's Google Cloud project{where} – enable it in Google Cloud Console → "
                    f"APIs & Services → Library, then wait a few minutes.")
        if "insufficient" in msg.lower() and "scope" in msg.lower():
            return "This Google permission was not granted at sign-in – reconnect in Settings → Google and tick every box."
        if "invalid_grant" in msg:
            return "Google rejected the saved sign-in (revoked or expired) – reconnect in Settings → Google."
        return f"{type(exc).__name__}: {msg[:300]}"

    def credentials(self):
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from security.secrets import secret_store
        with self._lock:
            if self._creds is None:
                raw = secret_store.get(TOKEN_KEY)
                if not raw:
                    raise ModuleError("No Google account connected – Settings → Google → Connect (on the desktop).")
                self._creds = Credentials.from_authorized_user_info(json.loads(raw), SCOPES)
            c = self._creds
            if not c.valid:
                if c.expired and c.refresh_token:
                    try:
                        c.refresh(Request())
                    except Exception as exc:
                        raise ModuleError(self._why(exc)) from None
                    secret_store.set(TOKEN_KEY, c.to_json())
                else:
                    raise ModuleError("The Google sign-in is no longer valid – reconnect in Settings → Google.")
            return c

    def svc(self, api: str, version: str):
        from googleapiclient.discovery import build
        creds = self.credentials()
        key = (api, version)
        if key not in self._services:
            self._services[key] = build(api, version, credentials=creds, cache_discovery=False)
        return self._services[key]

    def account(self) -> dict:
        from security.secrets import secret_store
        if not secret_store.get(TOKEN_KEY):
            return {"connected": False}
        try:
            p = self.svc("gmail", "v1").users().getProfile(userId="me").execute()
            return {"connected": True, "email": p.get("emailAddress")}
        except Exception as exc:
            return {"connected": True, "email": None, "error": str(exc) if isinstance(exc, ModuleError) else self._why(exc)}

    # ---- connect / disconnect (desktop only, see routes) -------------------------------------------------------
    def connect(self) -> dict:
        """Start the OAuth flow: returns the consent URL (also opened in the desktop browser); a background listener
        on 127.0.0.1 completes it. Poll connect_state for the outcome."""
        ok, why = self.check_installed()
        if not ok:
            raise ModuleError(why)
        if self.connect_state.get("state") == "waiting" and time.time() < self.connect_state.get("until", 0):
            return {"url": self.connect_state["url"], "state": "waiting"}
        from google_auth_oauthlib.flow import InstalledAppFlow
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_FILE), SCOPES)
        flow.redirect_uri = f"http://localhost:{port}/"
        state = pysecrets.token_urlsafe(24)
        url, _ = flow.authorization_url(access_type="offline", prompt="consent", state=state, include_granted_scopes="true")
        result: dict = {}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):           # never log the code
                pass

            def do_GET(self):
                q = parse_qs(urlparse(self.path).query)
                if "code" not in q and "error" not in q:
                    self.send_response(404); self.end_headers(); return
                if q.get("state", [""])[0] != state:
                    result["error"] = "state mismatch (possible forged redirect) – try again"
                elif "error" in q:
                    result["error"] = f"Google: {q['error'][0]}"
                else:
                    result["code"] = q["code"][0]
                ok_ = "code" in result
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                msg = "JARVIS is connected to your Google account. You can close this tab." if ok_ else \
                    f"Not connected: {html.escape(result.get('error', ''))}"
                self.wfile.write(f"<html><body style='font-family:sans-serif;background:#07131f;color:#cfe8ff;padding:40px'><h2>{msg}</h2></body></html>".encode())

        server = HTTPServer(("127.0.0.1", port), Handler)
        server.timeout = 2
        self.connect_state = {"state": "waiting", "url": url, "until": time.time() + CONNECT_TIMEOUT}

        def wait():
            from security.secrets import secret_store
            try:
                while time.time() < self.connect_state["until"] and not result:
                    server.handle_request()
                if "code" in result:
                    flow.fetch_token(code=result["code"])
                    granted = set(flow.credentials.scopes or SCOPES)
                    secret_store.set(TOKEN_KEY, flow.credentials.to_json())
                    with self._lock:
                        self._creds, self._services = None, {}
                    acct = self.account()
                    missing = [s.rsplit("/", 1)[-1] for s in SCOPES if s not in granted]
                    self.connect_state = {"state": "connected", "email": acct.get("email"), "missing_scopes": missing}
                    manager.invalidate(self.id)
                else:
                    self.connect_state = {"state": "failed", "error": result.get("error") or "timed out – no answer from Google sign-in"}
            except Exception as exc:
                self.connect_state = {"state": "failed", "error": self._why(exc)}
            finally:
                server.server_close()
        threading.Thread(target=wait, name="google-oauth", daemon=True).start()
        try:
            subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             env={**__import__("os").environ, "DISPLAY": __import__("os").environ.get("DISPLAY", ":0")})
        except OSError:
            pass
        return {"url": url, "state": "waiting"}

    def disconnect(self) -> dict:
        from security.secrets import secret_store
        raw = secret_store.get(TOKEN_KEY)
        revoked = False
        if raw:
            try:
                import httpx
                tok = json.loads(raw).get("refresh_token") or json.loads(raw).get("token")
                r = httpx.post("https://oauth2.googleapis.com/revoke", params={"token": tok}, timeout=15)
                revoked = r.status_code == 200
            except Exception:
                pass
            secret_store.set(TOKEN_KEY, "")          # empty = delete
        with self._lock:
            self._creds, self._services = None, {}
        self.connect_state = {"state": "idle"}
        manager.invalidate(self.id)
        return {"disconnected": True, "revoked_at_google": revoked}

    # ---- Gmail ------------------------------------------------------------------------------------------------
    @staticmethod
    def _hdr(msg: dict, name: str) -> str:
        return next((h["value"] for h in msg.get("payload", {}).get("headers", []) if h["name"].lower() == name.lower()), "")

    @staticmethod
    def _body(payload: dict) -> str:
        def walk(p):
            mt = p.get("mimeType", "")
            data = p.get("body", {}).get("data")
            if mt == "text/plain" and data:
                return base64.urlsafe_b64decode(data + "==").decode("utf-8", "replace")
            for part in p.get("parts", []) or []:
                t = walk(part)
                if t:
                    return t
            if mt == "text/html" and data:
                raw = base64.urlsafe_b64decode(data + "==").decode("utf-8", "replace")
                return html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)))
            return ""
        return re.sub(r"\n{3,}", "\n\n", walk(payload)).strip()

    def gmail_search(self, query: str = "is:unread", limit: int = 10) -> list[dict]:
        g = self.svc("gmail", "v1").users()
        ids = g.messages().list(userId="me", q=query or "", maxResults=max(1, min(int(limit or 10), 25))).execute().get("messages", [])
        out = []
        for m in ids:
            msg = g.messages().get(userId="me", id=m["id"], format="metadata", metadataHeaders=["From", "To", "Subject", "Date"]).execute()
            out.append({"id": m["id"], "thread_id": msg.get("threadId"), "from": self._hdr(msg, "From"),
                        "subject": self._hdr(msg, "Subject"), "date": self._hdr(msg, "Date"),
                        "snippet": html.unescape(msg.get("snippet", "")), "unread": "UNREAD" in msg.get("labelIds", [])})
        return out

    def gmail_read(self, message_id: str) -> dict:
        msg = self.svc("gmail", "v1").users().messages().get(userId="me", id=message_id, format="full").execute()
        body = self._body(msg.get("payload", {}))
        return {"id": message_id, "thread_id": msg.get("threadId"), "from": self._hdr(msg, "From"), "to": self._hdr(msg, "To"),
                "subject": self._hdr(msg, "Subject"), "date": self._hdr(msg, "Date"),
                "body": body[:MAX_TEXT] + (f"… [{len(body) - MAX_TEXT} more characters]" if len(body) > MAX_TEXT else "")}

    def _mime(self, to: str, subject: str, body: str, reply_to_id: str | None) -> dict:
        m = MIMEText(body, "plain", "utf-8")
        m["To"], m["Subject"] = to, subject
        out: dict = {}
        if reply_to_id:
            orig = self.svc("gmail", "v1").users().messages().get(userId="me", id=reply_to_id, format="metadata",
                                                                   metadataHeaders=["Message-ID", "Subject"]).execute()
            mid = self._hdr(orig, "Message-ID")
            if mid:
                m["In-Reply-To"] = m["References"] = mid
            out["threadId"] = orig.get("threadId")
        out["raw"] = base64.urlsafe_b64encode(m.as_bytes()).decode()
        return out

    def gmail_draft(self, to: str, subject: str, body: str, reply_to_id: str | None = None) -> dict:
        d = self.svc("gmail", "v1").users().drafts().create(userId="me", body={"message": self._mime(to, subject, body, reply_to_id)}).execute()
        return {"draft_id": d["id"], "to": to, "subject": subject, "note": "Saved in Gmail → Drafts. Not sent."}

    def gmail_send(self, to: str, subject: str, body: str, reply_to_id: str | None = None) -> dict:
        s = self.svc("gmail", "v1").users().messages().send(userId="me", body=self._mime(to, subject, body, reply_to_id)).execute()
        return {"sent": True, "message_id": s["id"], "to": to, "subject": subject}

    # ---- Calendar ---------------------------------------------------------------------------------------------
    def calendar_list(self, days: int = 7, query: str | None = None) -> list[dict]:
        now = datetime.now(timezone.utc)
        kw = {"calendarId": "primary", "timeMin": now.isoformat(), "timeMax": (now + timedelta(days=max(1, min(int(days or 7), 90)))).isoformat(),
              "singleEvents": True, "orderBy": "startTime", "maxResults": 50}
        if query:
            kw["q"] = query
        items = self.svc("calendar", "v3").events().list(**kw).execute().get("items", [])
        return [{"id": e["id"], "summary": e.get("summary", "(no title)"), "start": e["start"].get("dateTime") or e["start"].get("date"),
                 "end": e["end"].get("dateTime") or e["end"].get("date"), "location": e.get("location"),
                 "attendees": [a.get("email") for a in e.get("attendees", [])][:10]} for e in items]

    def calendar_create(self, summary: str, start: str, end: str | None = None, location: str | None = None,
                        description: str | None = None) -> dict:
        def when(v):
            return {"date": v} if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) else {"dateTime": v, "timeZone": _tz()}
        if not end:
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", start):
                end = (datetime.fromisoformat(start) + timedelta(days=1)).date().isoformat()
            else:
                end = (datetime.fromisoformat(start) + timedelta(hours=1)).isoformat()
        body = {"summary": summary, "start": when(start), "end": when(end)}
        if location:
            body["location"] = location
        if description:
            body["description"] = description
        e = self.svc("calendar", "v3").events().insert(calendarId="primary", body=body).execute()
        return {"created": True, "id": e["id"], "summary": summary, "start": start, "end": end, "link": e.get("htmlLink")}

    def calendar_delete(self, event_id: str) -> dict:
        self.svc("calendar", "v3").events().delete(calendarId="primary", eventId=event_id).execute()
        return {"deleted": True, "id": event_id}

    # ---- Drive ------------------------------------------------------------------------------------------------
    def drive_search(self, query: str, limit: int = 10) -> list[dict]:
        q = query.replace("\\", "\\\\").replace("'", "\\'")
        r = self.svc("drive", "v3").files().list(q=f"(name contains '{q}' or fullText contains '{q}') and trashed=false",
                                                 pageSize=max(1, min(int(limit or 10), 30)),
                                                 fields="files(id,name,mimeType,modifiedTime,webViewLink,size)").execute()
        return r.get("files", [])

    def drive_read(self, file_id: str) -> dict:
        d = self.svc("drive", "v3").files()
        meta = d.get(fileId=file_id, fields="id,name,mimeType,size").execute()
        mt = meta["mimeType"]
        exports = {"application/vnd.google-apps.document": "text/plain", "application/vnd.google-apps.spreadsheet": "text/csv",
                   "application/vnd.google-apps.presentation": "text/plain"}
        if mt in exports:
            data = d.export(fileId=file_id, mimeType=exports[mt]).execute()
        elif mt.startswith("text/") or mt in ("application/json", "application/xml"):
            if int(meta.get("size") or 0) > 2_000_000:
                raise ModuleError(f"{meta['name']} is too large to read here ({meta['size']} bytes).")
            data = d.get_media(fileId=file_id).execute()
        else:
            return {"id": file_id, "name": meta["name"], "mimeType": mt, "text": None,
                    "note": "Not a text document – JARVIS can list it but not read its contents."}
        text = data.decode("utf-8", "replace") if isinstance(data, bytes) else str(data)
        return {"id": file_id, "name": meta["name"], "mimeType": mt,
                "text": text[:MAX_TEXT] + (f"… [{len(text) - MAX_TEXT} more characters]" if len(text) > MAX_TEXT else "")}

    # ---- Contacts ---------------------------------------------------------------------------------------------
    def contacts_search(self, query: str, limit: int = 10) -> list[dict]:
        p = self.svc("people", "v1").people()
        p.searchContacts(query="", readMask="names").execute()        # warm-up the search cache (Google requires it)
        r = p.searchContacts(query=query, readMask="names,emailAddresses,phoneNumbers,organizations",
                             pageSize=max(1, min(int(limit or 10), 30))).execute()
        out = []
        for item in r.get("results", []):
            c = item.get("person", {})
            out.append({"name": (c.get("names") or [{}])[0].get("displayName"),
                        "emails": [e.get("value") for e in c.get("emailAddresses", [])],
                        "phones": [x.get("value") for x in c.get("phoneNumbers", [])],
                        "organization": (c.get("organizations") or [{}])[0].get("name")})
        return out

    # ---- Tasks ------------------------------------------------------------------------------------------------
    def _tasklist(self, name: str | None) -> str:
        lists = self.svc("tasks", "v1").tasklists().list(maxResults=100).execute().get("items", [])
        if not lists:
            raise ModuleError("No Google Tasks list found.")
        if name:
            hit = next((l for l in lists if l["title"].lower() == name.lower()), None)
            if not hit:
                raise ModuleError(f"No task list called '{name}'. Lists: {', '.join(l['title'] for l in lists)}")
            return hit["id"]
        return lists[0]["id"]

    def tasks_list(self, list_name: str | None = None, include_done: bool = False) -> list[dict]:
        tl = self._tasklist(list_name)
        items = self.svc("tasks", "v1").tasks().list(tasklist=tl, showCompleted=bool(include_done), maxResults=100).execute().get("items", [])
        return [{"id": t["id"], "title": t.get("title"), "notes": t.get("notes"), "due": t.get("due"), "status": t.get("status")} for t in items]

    def tasks_add(self, title: str, notes: str | None = None, due: str | None = None, list_name: str | None = None) -> dict:
        body = {"title": title}
        if notes:
            body["notes"] = notes
        if due:
            body["due"] = (due if "T" in due else f"{due}T00:00:00.000Z")
        t = self.svc("tasks", "v1").tasks().insert(tasklist=self._tasklist(list_name), body=body).execute()
        return {"created": True, "id": t["id"], "title": title, "due": t.get("due")}

    def tasks_complete(self, task_id: str, list_name: str | None = None) -> dict:
        tl = self._tasklist(list_name)
        t = self.svc("tasks", "v1").tasks().patch(tasklist=tl, task=task_id, body={"status": "completed"}).execute()
        return {"completed": True, "id": task_id, "title": t.get("title")}


def _tz() -> str:
    try:
        return Path("/etc/timezone").read_text().strip() or "UTC"
    except OSError:
        return "UTC"


google = manager.register(Google())
S = {"type": "string"}
N = {"type": "integer"}


def _p(req=None, **props):
    return {"properties": props, "required": req or []}


def _friendly(fn):
    """Google API errors become a plain sentence (which service, what to do) instead of a raw HttpError."""
    import functools

    @functools.wraps(fn)
    def run(a):
        try:
            return fn(a)
        except (ModuleError, ValueError, KeyError, LookupError):
            raise
        except Exception as exc:
            raise ModuleError(google._why(exc)) from None
    return run


@manager.tool("google", "gmail_search", "Search the owner's Gmail (Gmail search syntax, e.g. 'is:unread', 'from:alice newer_than:7d'). Returns sender, subject, date, snippet.",
              _p(query=S, limit=N))
@_friendly
def _gmail_search(a):
    return google.gmail_search(a.get("query") or "is:unread", a.get("limit") or 10)


@manager.tool("google", "gmail_read", "Read one Gmail message in full by id (from gmail_search).", _p(["message_id"], message_id=S))
@_friendly
def _gmail_read(a):
    return google.gmail_read(a["message_id"])


@manager.tool("google", "gmail_draft", "Save an email as a Gmail draft (not sent). Optional reply_to_id replies in that thread.",
              _p(["to", "subject", "body"], to=S, subject=S, body=S, reply_to_id=S), risk="moderate")
@_friendly
def _gmail_draft(a):
    return google.gmail_draft(a["to"], a["subject"], a["body"], a.get("reply_to_id"))


@manager.tool("google", "gmail_send", "Send an email from the owner's Gmail. Always needs the owner's approval. Optional reply_to_id replies in that thread.",
              _p(["to", "subject", "body"], to=S, subject=S, body=S, reply_to_id=S), risk="dangerous")
@_friendly
def _gmail_send(a):
    return google.gmail_send(a["to"], a["subject"], a["body"], a.get("reply_to_id"))


@manager.tool("google", "google_calendar_list", "List events from the owner's Google Calendar for the next N days (optional text filter).",
              _p(days=N, query=S))
@_friendly
def _cal_list(a):
    return google.calendar_list(a.get("days") or 7, a.get("query"))


@manager.tool("google", "google_calendar_add", "Add an event to the owner's Google Calendar. start/end: ISO date-time (2026-12-24T15:00) or a date for all-day.",
              _p(["summary", "start"], summary=S, start=S, end=S, location=S, description=S), risk="moderate")
@_friendly
def _cal_add(a):
    return google.calendar_create(a["summary"], a["start"], a.get("end"), a.get("location"), a.get("description"))


@manager.tool("google", "google_calendar_delete", "Delete an event from the owner's Google Calendar by id.", _p(["event_id"], event_id=S),
              risk="dangerous")
@_friendly
def _cal_del(a):
    return google.calendar_delete(a["event_id"])


@manager.tool("google", "drive_search", "Search the owner's Google Drive by file name or contents.", _p(["query"], query=S, limit=N))
@_friendly
def _drive_search(a):
    return google.drive_search(a["query"], a.get("limit") or 10)


@manager.tool("google", "drive_read", "Read the text of a Google Doc / Sheet (CSV) / Slides or a text file in Drive by id.", _p(["file_id"], file_id=S))
@_friendly
def _drive_read(a):
    return google.drive_read(a["file_id"])


@manager.tool("google", "contacts_search", "Search the owner's Google Contacts by name, email or phone.", _p(["query"], query=S, limit=N))
@_friendly
def _contacts(a):
    return google.contacts_search(a["query"], a.get("limit") or 10)


@manager.tool("google", "google_tasks_list", "List the owner's Google Tasks (default list unless list_name is given).",
              _p(list_name=S, include_done={"type": "boolean"}))
@_friendly
def _tasks_list(a):
    return google.tasks_list(a.get("list_name"), a.get("include_done", False))


@manager.tool("google", "google_tasks_add", "Add a task to Google Tasks (due: YYYY-MM-DD).", _p(["title"], title=S, notes=S, due=S, list_name=S),
              risk="moderate")
@_friendly
def _tasks_add(a):
    return google.tasks_add(a["title"], a.get("notes"), a.get("due"), a.get("list_name"))


@manager.tool("google", "google_tasks_complete", "Mark a Google Tasks task as completed by id.", _p(["task_id"], task_id=S, list_name=S),
              risk="moderate")
@_friendly
def _tasks_done(a):
    return google.tasks_complete(a["task_id"], a.get("list_name"))
