"""Owner-configurable maintenance window (evolution/autonomy.py) and the daily maintenance job honouring it."""
from datetime import datetime

import pytest

from backend.services import kv
from evolution import autonomy


@pytest.fixture(autouse=True)
def _reset():
    kv.set("maintenance_window_start", "")
    kv.set("maintenance_window_end", "")
    yield


def test_unset_window_always_allows():
    ok, reason = autonomy.in_maintenance_window()
    assert ok and "no maintenance window" in reason


def test_simple_window_inside_and_outside():
    autonomy.set_maintenance_window("09:00", "17:00")
    assert autonomy.in_maintenance_window(datetime(2026, 1, 1, 12, 0))[0] is True
    assert autonomy.in_maintenance_window(datetime(2026, 1, 1, 20, 0))[0] is False


def test_overnight_wraparound_window():
    autonomy.set_maintenance_window("22:00", "07:00")
    assert autonomy.in_maintenance_window(datetime(2026, 1, 1, 23, 30))[0] is True
    assert autonomy.in_maintenance_window(datetime(2026, 1, 1, 3, 0))[0] is True
    assert autonomy.in_maintenance_window(datetime(2026, 1, 1, 12, 0))[0] is False


def test_rejects_bad_time_strings():
    with pytest.raises(ValueError):
        autonomy.set_maintenance_window("25:00", "07:00")
    with pytest.raises(ValueError):
        autonomy.set_maintenance_window("9am", "17:00")


def test_scheduled_maintenance_skips_outside_the_window(monkeypatch):
    from core.scheduler.scheduler import Scheduler
    kv.set("autonomy_mode", 3)
    autonomy.set_maintenance_window("22:00", "07:00")
    monkeypatch.setattr(autonomy, "in_maintenance_window", lambda now_dt=None: (False, "outside"))
    called = {"n": 0}
    import diagnostics.engine as diag
    monkeypatch.setattr(diag, "run", lambda *a, **k: called.__setitem__("n", called["n"] + 1) or {"results": {}})
    Scheduler()._maintenance()
    assert called["n"] == 0
