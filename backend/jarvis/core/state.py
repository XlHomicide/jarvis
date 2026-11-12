"""Process-wide runtime state: emergency stop, automation switch, subsystem health."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class SubsystemStatus:
    name: str
    status: str = "starting"  # ok | degraded | unavailable | disabled | error | starting
    detail: str = ""
    updated_at: float = field(default_factory=time.time)


class RuntimeState:
    def __init__(self) -> None:
        self.started_at = time.time()
        self.emergency_stop = False
        self.emergency_reason = ""
        self.recovery_mode = False
        self.subsystems: dict[str, SubsystemStatus] = {}
        self._stop_callbacks: list[Callable[[], Any]] = []

    def set_status(self, name: str, status: str, detail: str = "") -> None:
        self.subsystems[name] = SubsystemStatus(name=name, status=status, detail=detail)

    def status_dict(self) -> dict[str, dict[str, Any]]:
        return {k: {"status": v.status, "detail": v.detail, "updated_at": v.updated_at}
                for k, v in self.subsystems.items()}

    def on_emergency_stop(self, cb: Callable[[], Any]) -> None:
        self._stop_callbacks.append(cb)

    @property
    def stop_callbacks(self) -> list[Callable[[], Any]]:
        return list(self._stop_callbacks)
