"""Notifications: stored history, live HUD toasts, native desktop popups, voice, plugins."""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import time
from typing import Any, Callable

from jarvis.core.db import Database
from jarvis.core.events import EventBus
from jarvis.security.secrets import redact

log = logging.getLogger("jarvis.notify")

LEVELS = {"info": 0, "success": 0, "warning": 1, "error": 2, "critical": 3}


class NotificationService:
    def __init__(self, db: Database, bus: EventBus):
        self.db = db
        self.bus = bus
        self.desktop_env: Callable[[], dict[str, str]] = lambda: {}
        self.speak: Callable[[str], Any] | None = None
        self.speak_enabled: Callable[[], bool] = lambda: False
        self.forwarders: list[Callable[[dict[str, Any]], Any]] = []
        self._recent: dict[str, tuple[float, int]] = {}

    def notify(self, title: str, body: str = "", level: str = "info", category: str = "general",
               desktop: bool = True, speak: bool | None = None, meta: dict[str, Any] | None = None) -> dict[str, Any] | None:
        title, body = redact(title)[:200], redact(body or "")[:2000]
        key = f"{category}:{title}"
        now = time.time()
        last = self._recent.get(key)
        if last and now - last[0] < 300:
            # collapse duplicates
            self._recent[key] = (last[0], last[1] + 1)
            self.db.execute("UPDATE notifications SET count=count+1, ts=?, body=? WHERE id=(SELECT MAX(id) FROM notifications WHERE title=? AND category=?)",
                            (now, body, title, category))
            return None
        self._recent[key] = (now, 1)
        if len(self._recent) > 500:
            self._recent = {k: v for k, v in self._recent.items() if now - v[0] < 300}
        cur = self.db.execute("INSERT INTO notifications(ts, level, title, body, category, meta) VALUES(?,?,?,?,?,?)",
                              (now, level, title, body, category, meta or {}))
        item = {"id": cur.lastrowid, "ts": now, "level": level, "title": title, "body": body, "category": category,
                "read": 0, "meta": meta or {}}
        self.bus.publish("notification", item)
        if desktop:
            self._desktop(title, body, level)
        do_speak = speak if speak is not None else (LEVELS.get(level, 0) >= 2 and self.speak_enabled())
        if do_speak and self.speak:
            try:
                res = self.speak(f"{title}. {body}" if body else title)
                if asyncio.iscoroutine(res):
                    asyncio.ensure_future(res)
            except Exception:
                log.exception("voice announcement failed")
        for fwd in self.forwarders:
            try:
                res = fwd(item)
                if asyncio.iscoroutine(res):
                    asyncio.ensure_future(res)
            except Exception:
                log.exception("notification forwarder failed")
        return item

    def _desktop(self, title: str, body: str, level: str) -> None:
        if not shutil.which("notify-send"):
            return
        env = self.desktop_env()
        if not env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY"):
            return
        urgency = {"critical": "critical", "error": "critical", "warning": "normal"}.get(level, "low")
        icon = {"error": "dialog-error", "critical": "dialog-error", "warning": "dialog-warning",
                "success": "emblem-ok-symbolic"}.get(level, "dialog-information")
        try:
            import os

            full_env = dict(os.environ)
            full_env.update(env)
            subprocess.Popen(["notify-send", "-a", "JARVIS", "-u", urgency, "-i", icon, title, body[:500]],
                             env=full_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            pass

    def list(self, limit: int = 100, unread_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM notifications"
        if unread_only:
            sql += " WHERE read=0"
        sql += " ORDER BY ts DESC LIMIT ?"
        return self.db.query(sql, (limit,))

    def mark_read(self, ids: list[int] | None = None) -> int:
        if ids:
            q = ",".join("?" * len(ids))
            return self.db.execute(f"UPDATE notifications SET read=1 WHERE id IN ({q})", ids).rowcount
        return self.db.execute("UPDATE notifications SET read=1 WHERE read=0").rowcount

    def clear(self) -> int:
        return self.db.execute("DELETE FROM notifications").rowcount

    def unread_count(self) -> int:
        return int(self.db.scalar("SELECT COUNT(*) FROM notifications WHERE read=0") or 0)
