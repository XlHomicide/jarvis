"""Morning briefing / daily summary built only from real connected data."""
from __future__ import annotations

import json
import time
from datetime import datetime

from backend.services import kv, personal
from backend.services.notifications import notify
from core.events import bus
from database.db import db, now


def gather() -> dict:
    sections = set(kv.get("briefing_sections", []))
    data: dict = {"date": datetime.now().strftime("%A %d %B %Y"), "time": datetime.now().strftime("%H:%M"),
                  "user": kv.get("user_name") or "sir"}
    errors = {}

    def safe(name, fn):
        if name not in sections:
            return
        try:
            data[name] = fn()
        except Exception as exc:
            errors[name] = f"{type(exc).__name__}: {exc}"

    from backend.integrations import info
    safe("weather", info.weather)
    safe("calendar", lambda: [{"title": e["title"], "start": datetime.fromtimestamp(e["start_at"]).strftime("%H:%M"),
                               "location": e["location"]} for e in personal.list_events(1)])
    safe("tasks", lambda: [{"title": t["title"], "due": datetime.fromtimestamp(t["due_at"]).strftime("%a %H:%M") if t["due_at"] else None,
                            "priority": t["priority"]} for t in personal.list_tasks("open")[:10]])
    safe("reminders", lambda: [{"text": r["text"], "at": datetime.fromtimestamp(r["remind_at"]).strftime("%H:%M")}
                               for r in personal.list_reminders() if r["remind_at"] < time.time() + 86400])
    safe("news", lambda: [h["title"] for h in info.headlines(kv.get("news_feeds"), 5)])
    safe("tech", lambda: [h["title"] for h in info.headlines(kv.get("tech_feeds"), 4)])
    safe("markets", lambda: [{"symbol": p.get("symbol"), "price": p.get("price") or p.get("price_usd"),
                              "change": p.get("change_pct", p.get("change_24h_pct")), "error": p.get("error")}
                             for p in info.check_watchlist()])
    safe("notifications", lambda: [n["title"] for n in db.query(
        "SELECT title FROM notifications WHERE read=0 AND category!='briefing' ORDER BY id DESC LIMIT 8")])

    def health():
        from core.monitoring.monitor import snapshot
        s = snapshot()
        return {"cpu": s["cpu"], "mem": s["mem"]["percent"], "disk": s["disk"]["percent"],
                "disk_free_gb": round(s["disk"]["free"] / 2**30, 1)}
    safe("health", health)

    def updates():
        from updater.manager import updater
        return updater.status(refresh=False)
    safe("updates", updates)

    def overnight():
        since = time.time() - 12 * 3600
        ops = db.query("SELECT action, status, source FROM operations WHERE created_at>? ORDER BY id DESC LIMIT 15", (since,))
        alerts = db.query("SELECT title, level FROM notifications WHERE created_at>? AND level IN ('warning','critical')", (since,))
        return {"operations": ops, "alerts": alerts}
    safe("overnight", overnight)
    data["errors"] = errors
    return data


def compose(data: dict) -> str:
    try:
        from core.intelligence.engine import complete
        return complete(
            "Write a spoken morning briefing from this JSON. Start with a greeting using the name, then date/time, "
            "then cover only sections present, in this order: weather, calendar, tasks, reminders, notable alerts/"
            "overnight events, computer health, pending updates, markets, a few headlines and tech news. Mention any "
            "sections that failed to load in one short sentence. Natural speech, no markdown, under 250 words. "
            "Do not invent anything that is not in the data.\n\n" + json.dumps(data, default=str),
            purpose="briefing", system="You are JARVIS, a concise, warm British AI butler.", max_tokens=700)
    except Exception:
        return _plain(data)


def _plain(d: dict) -> str:
    parts = [f"Good morning, {d['user']}. It is {d['time']} on {d['date']}."]
    if w := d.get("weather"):
        parts.append(f"In {w['location']} it's {w['now']['temp_c']:.0f} degrees and {w['now']['conditions']}, "
                     f"with a high of {w['forecast'][0]['max_c']:.0f}.")
    if (cal := d.get("calendar")) is not None:
        parts.append(f"You have {len(cal)} events today" + (": " + "; ".join(f"{e['start']} {e['title']}" for e in cal) if cal else "."))
    if (t := d.get("tasks")) is not None:
        parts.append(f"{len(t)} open tasks.")
    if h := d.get("health"):
        parts.append(f"System health: CPU {h['cpu']:.0f}%, memory {h['mem']:.0f}%, disk {h['disk']:.0f}% used.")
    if news := d.get("news"):
        parts.append("Headlines: " + "; ".join(news[:3]) + ".")
    if d.get("errors"):
        parts.append(f"I couldn't load: {', '.join(d['errors'])}.")
    return " ".join(parts)


def deliver(speak: bool | None = None) -> dict:
    data = gather()
    text = compose(data)
    bid = db.insert("briefings", content=text, data=json.dumps(data, default=str), created_at=now())
    item = {"id": bid, "content": text, "data": data, "created_at": now()}
    bus.publish("briefing", item)
    notify("Morning briefing ready", text[:200] + ("…" if len(text) > 200 else ""), category="briefing")
    if speak if speak is not None else kv.get("briefing_speak", True):
        try:
            from voice.fish_audio import speak_anywhere
            item["speech"] = speak_anywhere(text)
        except Exception as exc:
            item["speech"] = {"spoken": False, "error": str(exc)}
    return item


def latest() -> dict | None:
    row = db.one("SELECT * FROM briefings ORDER BY id DESC LIMIT 1")
    if row:
        row["data"] = json.loads(row["data"] or "{}")
    return row


def daily_summary() -> str:
    since = time.time() - 86400
    done = db.query("SELECT title FROM tasks WHERE completed_at>?", (since,))
    ops = db.one("SELECT COUNT(*) AS n FROM operations WHERE created_at>?", (since,))["n"]
    msgs = db.one("SELECT COUNT(*) AS n FROM messages WHERE created_at>? AND role='user'", (since,))["n"]
    open_t = len(personal.list_tasks("open"))
    text = (f"Today you completed {len(done)} tasks" + (f" ({', '.join(t['title'] for t in done[:5])})" if done else "")
            + f", {open_t} remain open. I handled {msgs} requests and performed {ops} operations.")
    notify("Daily summary", text, category="summary")
    return text
