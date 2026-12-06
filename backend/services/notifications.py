"""Notification service: persisted, broadcast to all clients, optionally sent to
the Linux desktop (notify-send) and escalated to a phone call for critical events."""
from __future__ import annotations

import os
import shutil
import subprocess

from core.events import bus
from database.db import db, now


def notify(title: str, body: str = "", level: str = "info", category: str = "general",
           desktop: bool = True, call: bool = False) -> dict:
    nid = db.insert("notifications", title=title, body=body, level=level, category=category, created_at=now())
    item = {"id": nid, "title": title, "body": body, "level": level, "category": category,
            "read": 0, "created_at": now()}
    bus.publish("notification", item)
    from core import mobile
    mobile.on_notification(item)      # Web Push to the phone (approvals; other alerts only if the owner turned them on)
    if desktop:
        _desktop_notify(title, body, level)
    if call or (level == "critical" and _setting_bool("call_on_critical")):
        try:
            from backend.integrations.telephony import telephony
            if telephony.configured():
                telephony.call_owner(f"{title}. {body}", purpose=f"alert:{category}")
        except Exception as exc:  # never let alerting crash the caller
            db.insert("notifications", title="Phone alert failed", body=str(exc), level="warning",
                      category="telephony", created_at=now())
    return item


def _setting_bool(key: str) -> bool:
    row = db.one("SELECT value FROM settings_kv WHERE key=?", (key,))
    return bool(row and row["value"] in ("1", "true", "yes"))


def _desktop_notify(title: str, body: str, level: str) -> None:
    exe = shutil.which("notify-send")
    if not exe or not os.environ.get("DISPLAY"):
        return
    urgency = {"critical": "critical", "warning": "normal"}.get(level, "low")
    try:
        subprocess.Popen([exe, "-a", "JARVIS", "-u", urgency, title, body[:400]],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def list_notifications(limit: int = 100, unread_only: bool = False) -> list[dict]:
    q = "SELECT * FROM notifications" + (" WHERE read=0" if unread_only else "") + " ORDER BY id DESC LIMIT ?"
    return db.query(q, (limit,))


def mark_read(nid: int | None = None) -> None:
    if nid is None:
        db.execute("UPDATE notifications SET read=1 WHERE read=0")
    else:
        db.execute("UPDATE notifications SET read=1 WHERE id=?", (nid,))
    bus.publish("notifications.read", {"id": nid})
