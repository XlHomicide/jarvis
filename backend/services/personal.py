"""Tasks, reminders, notes and calendar events (local + ICS subscriptions)."""
from __future__ import annotations

import time
from datetime import datetime, timedelta

from core.events import bus
from database.db import db, now


def _ts(value) -> float | None:
    """Accept epoch seconds, ISO strings ('2026-12-05 14:00', '2026-12-05T14:00') or None."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().replace("Z", "+00:00")
    for fmt in (None, "%Y-%m-%d %H:%M", "%Y-%m-%d", "%d/%m/%Y %H:%M", "%d/%m/%Y"):
        try:
            dt = datetime.fromisoformat(s) if fmt is None else datetime.strptime(s, fmt)
            return dt.timestamp()
        except ValueError:
            continue
    raise ValueError(f"Unrecognised date/time '{value}'. Use ISO format like 2026-12-05 14:00.")


def _changed(kind: str, action: str, item_id: int | None = None) -> None:
    bus.publish(f"{kind}.changed", {"action": action, "id": item_id})


# ---------------------------------------------------------------- tasks
def add_task(title: str, notes: str = "", due: str | None = None, priority: int = 2, source: str = "chat") -> dict:
    tid = db.insert("tasks", title=title, notes=notes, due_at=_ts(due), priority=int(priority), created_at=now(),
                    source=source)
    _changed("tasks", "add", tid)
    return db.one("SELECT * FROM tasks WHERE id=?", (tid,))


def list_tasks(status: str = "open") -> list[dict]:
    if status == "all":
        return db.query("SELECT * FROM tasks ORDER BY status, COALESCE(due_at, 9e12), priority")
    return db.query("SELECT * FROM tasks WHERE status=? ORDER BY COALESCE(due_at, 9e12), priority", (status,))


def update_task(task_id: int, **fields) -> dict:
    allowed = {k: v for k, v in fields.items() if k in {"title", "notes", "status", "priority", "due_at"} and v is not None}
    if "due_at" in allowed:
        allowed["due_at"] = _ts(allowed["due_at"])
    if allowed.get("status") == "done":
        allowed["completed_at"] = now()
    if allowed:
        db.update("tasks", task_id, **allowed)
    _changed("tasks", "update", task_id)
    return db.one("SELECT * FROM tasks WHERE id=?", (task_id,))


def delete_task(task_id: int) -> bool:
    n = db.execute("DELETE FROM tasks WHERE id=?", (task_id,))
    _changed("tasks", "delete", task_id)
    return bool(n)


# ---------------------------------------------------------------- reminders
def add_reminder(text: str, when: str, repeat: str | None = None, channel: str = "notify") -> dict:
    t = _ts(when)
    if t is None:
        raise ValueError("A reminder needs a time")
    if repeat not in (None, "", "daily", "weekly", "hourly"):
        raise ValueError("repeat must be daily, weekly or hourly")
    if channel not in ("notify", "speak", "call"):
        channel = "notify"
    rid = db.insert("reminders", text=text, remind_at=t, repeat=repeat or None, channel=channel, created_at=now())
    _changed("reminders", "add", rid)
    return db.one("SELECT * FROM reminders WHERE id=?", (rid,))


def list_reminders(include_delivered: bool = False) -> list[dict]:
    q = "SELECT * FROM reminders" + ("" if include_delivered else " WHERE delivered=0") + " ORDER BY remind_at"
    return db.query(q)


def delete_reminder(rid: int) -> bool:
    n = db.execute("DELETE FROM reminders WHERE id=?", (rid,))
    _changed("reminders", "delete", rid)
    return bool(n)


def due_reminders() -> list[dict]:
    return db.query("SELECT * FROM reminders WHERE delivered=0 AND remind_at<=?", (now(),))


def mark_reminder_delivered(r: dict) -> None:
    step = {"hourly": 3600, "daily": 86400, "weekly": 604800}.get(r.get("repeat") or "")
    if step:
        nxt = r["remind_at"]
        while nxt <= now():
            nxt += step
        db.execute("UPDATE reminders SET remind_at=? WHERE id=?", (nxt, r["id"]))
    else:
        db.execute("UPDATE reminders SET delivered=1 WHERE id=?", (r["id"],))
    _changed("reminders", "delivered", r["id"])


# ---------------------------------------------------------------- notes
def add_note(body: str, title: str = "") -> dict:
    nid = db.insert("notes", title=title or body[:50], body=body, created_at=now(), updated_at=now())
    _changed("notes", "add", nid)
    return db.one("SELECT * FROM notes WHERE id=?", (nid,))


def list_notes(query: str = "") -> list[dict]:
    if query:
        return db.query("SELECT * FROM notes WHERE title LIKE ? OR body LIKE ? ORDER BY updated_at DESC",
                        (f"%{query}%", f"%{query}%"))
    return db.query("SELECT * FROM notes ORDER BY updated_at DESC")


def update_note(nid: int, body: str | None = None, title: str | None = None) -> dict:
    fields = {k: v for k, v in {"body": body, "title": title}.items() if v is not None}
    if fields:
        db.update("notes", nid, **fields, updated_at=now())
    _changed("notes", "update", nid)
    return db.one("SELECT * FROM notes WHERE id=?", (nid,))


def delete_note(nid: int) -> bool:
    n = db.execute("DELETE FROM notes WHERE id=?", (nid,))
    _changed("notes", "delete", nid)
    return bool(n)


# ---------------------------------------------------------------- calendar
def add_event(title: str, start: str, end: str | None = None, location: str = "", description: str = "") -> dict:
    s = _ts(start)
    e = _ts(end) if end else (s + 3600 if s else None)
    eid = db.insert("events", title=title, start_at=s, end_at=e, location=location, description=description,
                    source="local")
    _changed("events", "add", eid)
    return db.one("SELECT * FROM events WHERE id=?", (eid,))


def list_events(days: int = 7, start: float | None = None) -> list[dict]:
    t0 = start or datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    return db.query("SELECT * FROM events WHERE start_at>=? AND start_at<? ORDER BY start_at", (t0, t0 + days * 86400))


def delete_event(eid: int) -> bool:
    n = db.execute("DELETE FROM events WHERE id=?", (eid,))
    _changed("events", "delete", eid)
    return bool(n)


def sync_ics(urls: list[str]) -> dict:
    """Import events from ICS calendar URLs (Google 'secret address', iCloud public link, Outlook, CalDAV export)."""
    import httpx
    from icalendar import Calendar
    imported, errors = 0, []
    horizon = time.time() + 60 * 86400
    for url in urls:
        try:
            r = httpx.get(url, timeout=30, follow_redirects=True)
            r.raise_for_status()
            cal = Calendar.from_ical(r.content)
            for comp in cal.walk("VEVENT"):
                start = comp.decoded("DTSTART")
                end = comp.decoded("DTEND") if comp.get("DTEND") else None
                to_ts = lambda d: (d if isinstance(d, datetime) else datetime(d.year, d.month, d.day)).timestamp()
                s = to_ts(start)
                if s < time.time() - 86400 or s > horizon:
                    continue
                uid = f"{comp.get('UID')}-{int(s)}"
                db.execute(
                    "INSERT INTO events(title,start_at,end_at,location,description,source,external_id) "
                    "VALUES(?,?,?,?,?,?,?) ON CONFLICT(source, external_id) DO UPDATE SET "
                    "title=excluded.title,start_at=excluded.start_at,end_at=excluded.end_at,location=excluded.location",
                    (str(comp.get("SUMMARY", "(no title)")), s, to_ts(end) if end else None,
                     str(comp.get("LOCATION", "")), str(comp.get("DESCRIPTION", ""))[:1000], "ics", uid))
                imported += 1
        except Exception as exc:
            errors.append({"url": url[:60] + "…", "error": str(exc)})
    _changed("events", "sync")
    return {"imported": imported, "errors": errors}


def agenda_text(days: int = 1) -> str:
    evs = list_events(days)
    if not evs:
        return "No calendar events."
    return "\n".join(f"{datetime.fromtimestamp(e['start_at']).strftime('%a %H:%M')} – {e['title']}"
                     + (f" ({e['location']})" if e["location"] else "") for e in evs)
