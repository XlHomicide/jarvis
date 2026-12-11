"""Performance instrumentation: a small in-memory record of real latency, never the slow disk.

Used by the Performance Monitor (web/frontend/js/perfmon.js) to show actual measurements instead
of guesses – tab-switch time, chat time-to-first-token, voice time-to-first-audio, and anywhere
else a real number is worth keeping. Bounded (deque maxlen) so it can never grow without limit.
"""
from __future__ import annotations

import time
from collections import deque
from threading import Lock

from core.events import bus

_MAX = 500
_lock = Lock()
_events: deque[dict] = deque(maxlen=_MAX)


def record(kind: str, ms: float | None = None, **fields) -> None:
    ev = {"kind": kind, "ts": time.time(), "ms": ms, **fields}
    with _lock:
        _events.append(ev)
    bus.publish("perf.event", ev)


def recent(kind: str | None = None, limit: int = 200) -> list[dict]:
    with _lock:
        items = list(_events)
    if kind:
        items = [e for e in items if e["kind"] == kind]
    return items[-limit:]


def summary() -> dict:
    with _lock:
        items = list(_events)
    by_kind: dict[str, list[float]] = {}
    for e in items:
        if e.get("ms") is not None:
            by_kind.setdefault(e["kind"], []).append(e["ms"])
    out = {}
    for k, vals in by_kind.items():
        v = sorted(vals)
        n = len(v)
        out[k] = {"count": n, "avg_ms": round(sum(v) / n, 1), "p50_ms": round(v[n // 2], 1),
                  "p95_ms": round(v[min(n - 1, int(n * 0.95))], 1), "max_ms": round(v[-1], 1)}
    return out
