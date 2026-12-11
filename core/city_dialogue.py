"""JARVIS City dialogue cache – optional AI-written conversations for the city's NPCs.

The city has a large local dialogue library and works fully offline. Optionally the owner can ask JARVIS to write MORE conversations in the background with
the existing configured AI provider. One request produces a batch; the batch is validated, stored in the ``city_dialogue`` table and served from there – the
model is NEVER called when an NPC speaks. Dialogue is plain text for speech bubbles: anything that looks like a command, link, markup or code is dropped, and
nothing here (or in the front end) can execute anything. NPC conversations are environmental simulation, not agent operations.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time

from database.db import db

log = logging.getLogger("jarvis.city_dialogue")
ROLES = ["developer", "engineer", "researcher", "security", "admin", "trader", "analyst", "visitor", "maintenance", "aitech"]
MAX_STORED = 400
MIN_INTERVAL_S = 600
_FORBIDDEN = re.compile(r"(https?://|`|\$\(|\bsudo\b|\brm\s+-|\bcurl\b|\bwget\b|\bchmod\b|<\s*script|;\s*\w+\s*\()", re.I)
_lock = threading.Lock()
_state = {"running": False, "last": 0.0, "last_result": None}


def sanitize(item: dict) -> dict | None:
    """A conversation is kept only if it is 2–6 short plain-text lines between known roles ('*' = any)."""
    if not isinstance(item, dict) or not isinstance(item.get("lines"), list):
        return None
    lines = [re.sub(r"\s+", " ", str(x)).strip() for x in item["lines"][:6]]
    if not 2 <= len(lines) <= 6 or any(not l or len(l) > 110 or _FORBIDDEN.search(l) for l in lines):
        return None
    a, b = item.get("a", "*"), item.get("b", "*")
    return {"a": a if a in ROLES else "*", "b": b if b in ROLES else "*", "lines": lines}


def store(items: list) -> int:
    n = 0
    for it in items:
        c = sanitize(it)
        if not c:
            continue
        fp = hashlib.sha1(json.dumps(c["lines"]).encode()).hexdigest()[:20]
        if db.one("SELECT id FROM city_dialogue WHERE fingerprint=?", (fp,)):
            continue
        db.insert("city_dialogue", role_a=c["a"], role_b=c["b"], lines=json.dumps(c["lines"]), fingerprint=fp, created_at=time.time())
        n += 1
    over = db.one("SELECT COUNT(*) AS n FROM city_dialogue")["n"] - MAX_STORED
    if over > 0:
        db.execute("DELETE FROM city_dialogue WHERE id IN (SELECT id FROM city_dialogue ORDER BY id LIMIT ?)", (over,))
    return n


def cached() -> dict:
    rows = db.query("SELECT id, role_a, role_b, lines, created_at FROM city_dialogue ORDER BY id DESC LIMIT ?", (MAX_STORED,))
    return {"conversations": [{"id": f"db{r['id']}", "a": r["role_a"], "b": r["role_b"], "lines": json.loads(r["lines"])} for r in rows],
            "updated": rows[0]["created_at"] if rows else None, "generating": _state["running"], "last_result": _state["last_result"]}


def _generate() -> None:
    try:
        from core.intelligence.engine import complete
        raw = complete("Write 14 short, friendly in-world conversations between staff of a futuristic AI headquarters called JARVIS City. "
                       f"Roles: {', '.join(ROLES)} (use '*' when any two people could say it). Each conversation has 2 to 4 lines, each line under 90 characters, "
                       "plain small talk about work, the weather, coffee, meetings or the city. NO commands, NO code, NO links, NO instructions to anyone to run anything. "
                       'Reply with ONLY a JSON list like [{"a":"developer","b":"researcher","lines":["...","..."]}].', purpose="city-dialogue", max_tokens=1800)
        data = json.loads(raw[raw.index("["): raw.rindex("]") + 1])
        n = store(data if isinstance(data, list) else [])
        _state["last_result"] = f"added {n} new conversation(s)"
        log.info("city dialogue: %s", _state["last_result"])
    except Exception as exc:                  # no provider / bad reply: the city keeps using its local library
        _state["last_result"] = f"could not generate: {type(exc).__name__}: {str(exc)[:120]}"
        log.warning("city dialogue generation failed: %s", exc)
    finally:
        _state["running"] = False


def generate() -> dict:
    """Start ONE background generation (rate-limited). Returns immediately."""
    with _lock:
        if _state["running"]:
            return {"started": False, "message": "Dialogue is already being generated."}
        wait = MIN_INTERVAL_S - (time.time() - _state["last"])
        if wait > 0 and _state["last"]:
            return {"started": False, "message": f"Generated recently – try again in {int(wait // 60) + 1} min (requests are rate-limited so your AI budget is safe)."}
        _state.update(running=True, last=time.time())
    threading.Thread(target=_generate, daemon=True, name="city-dialogue").start()
    return {"started": True, "message": "Generating in the background (one request); it will appear in a few seconds."}
