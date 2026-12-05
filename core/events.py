"""In-process event bus.

Every state change (new chat message, task update, approval request, metric
sample, notification…) is published here and fanned out to every connected
WebSocket client – desktop and web alike – so all interfaces stay in sync.
Safe to call from worker threads.
"""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any


class EventBus:
    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=500)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    @property
    def client_count(self) -> int:
        return len(self._subscribers)

    def _deliver(self, message: str) -> None:
        for q in list(self._subscribers):
            try:
                q.put_nowait(message)
            except asyncio.QueueFull:
                pass  # slow client: drop rather than block JARVIS

    def publish(self, event: str, data: Any = None) -> None:
        message = json.dumps({"event": event, "data": data, "ts": time.time()}, default=str)
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            self._deliver(message)
        else:
            loop.call_soon_threadsafe(self._deliver, message)


bus = EventBus()
