"""Path-level locks so agents never modify the same file simultaneously."""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from typing import AsyncIterator


class LockTimeout(RuntimeError):
    pass


class LockManager:
    def __init__(self) -> None:
        self._held: dict[str, tuple[str, int]] = {}
        self._cond = asyncio.Condition()

    @staticmethod
    def _norm(p: str) -> str:
        return os.path.realpath(os.path.expanduser(p))

    def holder(self, path: str) -> str | None:
        h = self._held.get(self._norm(path))
        return h[0] if h else None

    def snapshot(self) -> dict[str, str]:
        return {p: o for p, (o, _) in self._held.items()}

    @asynccontextmanager
    async def hold(self, paths: list[str], owner: str, timeout: float = 60.0) -> AsyncIterator[None]:
        keys = sorted({self._norm(p) for p in paths})
        async with self._cond:
            try:
                await asyncio.wait_for(self._cond.wait_for(lambda: all(
                    k not in self._held or self._held[k][0] == owner for k in keys)), timeout=timeout)
            except asyncio.TimeoutError:
                busy = {k: self._held[k][0] for k in keys if k in self._held and self._held[k][0] != owner}
                raise LockTimeout(f"files are being modified by another task: {busy}")
            for k in keys:
                o, n = self._held.get(k, (owner, 0))
                self._held[k] = (owner, n + 1)
        try:
            yield
        finally:
            async with self._cond:
                for k in keys:
                    o, n = self._held.get(k, (owner, 1))
                    if n <= 1:
                        self._held.pop(k, None)
                    else:
                        self._held[k] = (o, n - 1)
                self._cond.notify_all()
