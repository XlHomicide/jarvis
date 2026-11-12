"""In-process publish/subscribe bus used to push live updates to clients."""

from __future__ import annotations

import asyncio
import itertools
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("jarvis.events")


@dataclass
class Subscription:
    queue: asyncio.Queue
    scopes: set[str] = field(default_factory=set)  # empty = all events
    remote: bool = False
    id: int = 0


# Events a remote device may receive (anything else is local-only).
REMOTE_EVENT_PREFIXES = ("chat.", "task.", "notification", "approval.", "agent.", "metrics", "bot.", "voice.state")


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[int, Subscription] = {}
        self._ids = itertools.count(1)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()
        self._seq = itertools.count(1)

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    @property
    def subscriber_count(self) -> int:
        return len(self._subs)

    def subscribe(self, maxsize: int = 1000, remote: bool = False) -> Subscription:
        sub = Subscription(queue=asyncio.Queue(maxsize=maxsize), remote=remote, id=next(self._ids))
        with self._lock:
            self._subs[sub.id] = sub
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        with self._lock:
            self._subs.pop(sub.id, None)

    def publish(self, type_: str, data: Any = None) -> None:
        event = {"type": type_, "data": data, "ts": time.time(), "seq": next(self._seq)}
        loop = self._loop
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if loop is not None and running is not loop:
            try:
                loop.call_soon_threadsafe(self._dispatch, event)
            except RuntimeError:
                pass  # loop closed during shutdown
            return
        self._dispatch(event)

    def _dispatch(self, event: dict) -> None:
        with self._lock:
            subs = list(self._subs.values())
        for sub in subs:
            if sub.remote and not event["type"].startswith(REMOTE_EVENT_PREFIXES):
                continue
            q = sub.queue
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                try:
                    q.get_nowait()  # drop oldest
                    q.put_nowait(event)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    pass
