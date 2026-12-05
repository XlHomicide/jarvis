"""Small key/value store for user preferences (non-secret)."""
from __future__ import annotations

import json
from typing import Any

from database.db import db, now

DEFAULTS: dict[str, Any] = {
    "assistant_name": "JARVIS",
    "user_name": "",
    "briefing_enabled": True,
    "briefing_time": "07:30",
    "briefing_speak": True,
    "briefing_sections": ["greeting", "weather", "calendar", "tasks", "reminders", "news", "tech", "markets",
                          "notifications", "health", "updates", "overnight"],
    "location_name": "London",
    "latitude": 51.5072,
    "longitude": -0.1276,
    "news_feeds": ["https://feeds.bbci.co.uk/news/rss.xml"],
    "tech_feeds": ["https://hnrss.org/frontpage", "https://www.theverge.com/rss/index.xml"],
    "calendar_ics_urls": [],
    "voice_enabled": True,
    "wake_word": "jarvis",
    "voice_speed": 1.0,
    "voice_volume": 1.0,
    "continuous_conversation": True,
    "call_on_critical": False,
    "alert_cpu": 95,
    "alert_mem": 92,
    "alert_disk": 92,
    "auto_check_updates": True,
    "update_channel": "stable",
    "project_dirs": ["~/Desktop/JARVIS"],
    "downloads_dir": "~/Downloads",
    "allowed_roots": ["~"],
    "ai_provider": "openai",        # openai (primary) | ollama (optional local provider)
    "stt_provider": "auto",         # auto (Fish Audio → OpenAI) | whisper (local first, then auto)
}


def get(key: str, default: Any = None) -> Any:
    row = db.one("SELECT value FROM settings_kv WHERE key=?", (key,))
    if row is None:
        return DEFAULTS.get(key, default)
    try:
        return json.loads(row["value"])
    except (ValueError, TypeError):
        return row["value"]


def set(key: str, value: Any) -> None:  # noqa: A001 - module-level API
    db.execute(
        "INSERT INTO settings_kv(key, value, updated_at) VALUES(?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
        (key, json.dumps(value), now()),
    )


def all_settings() -> dict[str, Any]:
    out = dict(DEFAULTS)
    for row in db.query("SELECT key, value FROM settings_kv"):
        try:
            out[row["key"]] = json.loads(row["value"])
        except (ValueError, TypeError):
            out[row["key"]] = row["value"]
    return out
