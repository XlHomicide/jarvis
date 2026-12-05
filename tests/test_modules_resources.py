"""Resource guard: heavy module jobs are serialized, low-memory steps are killed, heavy loads are refused."""
import subprocess
import sys
import threading
import time

import pytest

import modules  # noqa: F401  (registers adapters)
from modules import base, resources
from modules.base import ModuleError, run_logged
from modules.manager import manager
from security.auth import SYSTEM


@pytest.fixture(autouse=True)
def _calm_io(request, monkeypatch):
    if "wait_for_io" not in request.node.name and "pressure" not in request.node.name:
        monkeypatch.setattr(resources, "wait_for_io", lambda *a, **k: 0.0)


def _wait(jid, timeout=20):
    t0 = time.time()
    while manager.jobs[jid]["status"] in ("running", "queued") and time.time() - t0 < timeout:
        time.sleep(0.05)
    return manager.jobs[jid]


def test_heavy_jobs_run_one_at_a_time():
    active, peak, lock = [0], [0], threading.Lock()

    def work(progress):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.3)
        with lock:
            active[0] -= 1
        return "ok"

    mid = next(iter(manager.modules))
    jids = [manager.run_job(mid, "install", SYSTEM, work)["job_id"] for _ in range(3)]
    for j in jids:
        assert _wait(j)["status"] == "done"
    assert peak[0] == 1
    assert any("Queued" in line for j in jids for line in manager.jobs[j]["log"])
    end = time.time() + 2                      # the slot is released in the job's cleanup, just after "done"
    while resources.heavy_slot._value != 1 and time.time() < end:
        time.sleep(0.02)
    assert resources.heavy_slot._value == 1  # slot released


def test_light_jobs_are_not_serialized():
    active, peak, lock = [0], [0], threading.Lock()

    def work(progress):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.3)
        with lock:
            active[0] -= 1

    mid = next(iter(manager.modules))
    jids = [manager.run_job(mid, "selftest", SYSTEM, work)["job_id"] for _ in range(3)]
    for j in jids:
        _wait(j)
    assert peak[0] > 1


def test_failed_heavy_job_releases_slot():
    def boom(progress):
        raise RuntimeError("nope")
    mid = next(iter(manager.modules))
    assert _wait(manager.run_job(mid, "update", SYSTEM, boom)["job_id"])["status"] == "error"
    end = time.time() + 5                     # the slot is released just after the job reports its status
    while resources.heavy_slot._value != 1 and time.time() < end:
        time.sleep(0.02)
    assert resources.heavy_slot._value == 1


def test_watchdog_kills_step_when_memory_low(monkeypatch):
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    with resources.MemoryWatchdog(p, floor_mb=10 ** 9, interval=0.05) as wd:
        p.wait(timeout=5)
    assert wd.tripped is not None


def test_run_logged_reports_memory_abort(monkeypatch):
    calls = iter([10 ** 6] + [0] * 1000)  # enough at the pre-check, then "exhausted"
    monkeypatch.setattr(resources, "mem_available_mb", lambda: next(calls))
    with pytest.raises(ModuleError, match="protect the system"):
        run_logged([sys.executable, "-c", "import time; time.sleep(30)"], lambda line: None)


def test_run_logged_refuses_to_start_when_memory_low(monkeypatch):
    monkeypatch.setattr(resources, "mem_available_mb", lambda: 100)
    with pytest.raises(ModuleError, match="Not starting step"):
        run_logged(["true"], lambda line: None)


def test_run_logged_uses_low_priority(monkeypatch):
    out = run_logged([sys.executable, "-c", "import os; print(os.nice(0))"], lambda line: None)
    import os
    assert int(out.strip().splitlines()[-1]) == min(19, os.nice(0) + 15)


def test_heavy_module_refused_when_memory_short(monkeypatch):
    monkeypatch.setattr(resources, "mem_available_mb", lambda: 2000)
    m = manager.get("ollama")
    with pytest.raises(ModuleError, match="Not enough free memory"):
        m.ensure_memory()


def test_heavy_module_allowed_with_headroom(monkeypatch):
    monkeypatch.setattr(resources, "mem_available_mb", lambda: 64000)
    manager.get("ollama").ensure_memory()


def test_unit_gets_memory_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(base, "UNIT_DIR", tmp_path)
    monkeypatch.setattr(base.subprocess, "run", lambda *a, **k: None)
    text = base.write_unit("x.service", "x", "/bin/true", memory_max="2G").read_text()
    assert "MemoryMax=2G" in text and "Nice=10" in text and "OOMScoreAdjust=500" in text


def test_bwrap_sandbox_hides_secrets_and_clears_env(tmp_path, monkeypatch):
    import shutil
    from pathlib import Path
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-leak")
    argv = base.bwrap_argv(tmp_path / "home", [tmp_path / "ws"], env={"X": "1"})
    joined = " ".join(argv)
    assert "--clearenv" in argv and "sk-should-not-leak" not in joined
    for hidden in (Path.home() / ".ssh", base.settings.data_dir):
        if hidden.exists():
            assert f"--tmpfs {hidden}" in joined
    if shutil.which("bwrap"):
        p = subprocess.run(argv + ["sh", "-c", "echo $OPENAI_API_KEY; ls -A ~/.ssh 2>/dev/null | wc -l; touch /etc/x 2>&1 || echo RO"],
                           capture_output=True, text=True, timeout=30, env={"HOME": str(Path.home()), "PATH": "/usr/bin:/bin"})
        out = p.stdout.split("\n")
        assert out[0] == "" and "RO" in p.stdout


def test_pressure_reads_psi():
    p = resources.pressure("io")
    assert set(p) >= {"some", "full"} and all(isinstance(v, float) for v in p.values())


def test_wait_for_io_waits_then_gives_up(monkeypatch):
    monkeypatch.setattr(resources, "pressure", lambda kind: {"some": 99.0, "full": 99.0, "full300": 20.0})
    monkeypatch.setattr(resources.time, "sleep", lambda s: None)
    lines = []
    assert resources.wait_for_io(lines.append, max_wait=0.05) >= 0.05
    assert any("disk is busy" in l for l in lines)


def test_wait_for_io_no_wait_when_calm(monkeypatch):
    monkeypatch.setattr(resources, "dirty_mb", lambda: 10)
    monkeypatch.setattr(resources, "pressure", lambda kind: {"some": 0.0, "full": 0.0})
    assert resources.wait_for_io(None) < 0.5


def test_chronic_io_baseline_does_not_block(monkeypatch):
    # a slow USB system disk: ~50% stall all the time, no spike -> no waiting
    monkeypatch.setattr(resources, "dirty_mb", lambda: 10)
    monkeypatch.setattr(resources, "pressure", lambda kind: {"some": 80.0, "full": 52.0, "full300": 50.0})
    assert resources.io_saturated()[0] is False
    assert resources.wait_for_io(None, max_wait=1) < 0.5


def test_io_spike_above_baseline_blocks(monkeypatch):
    monkeypatch.setattr(resources, "pressure", lambda kind: {"some": 95.0, "full": 80.0, "full300": 50.0})
    assert resources.io_saturated()[0] is True


def test_heavy_slot_is_cross_process(tmp_path):
    """A heavy job held by another process blocks this one (file lock, not just a thread lock)."""
    lock = tmp_path / "heavy.lock"
    slot = resources.HeavySlot(lock)
    holder = subprocess.Popen([sys.executable, "-c", f"""
import fcntl, time
fh = open({str(lock)!r}, "a"); fcntl.flock(fh, fcntl.LOCK_EX); print("held", flush=True); time.sleep(30)"""],
                              stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        assert slot.held() is True
        assert slot.acquire(blocking=False) is False
    finally:
        holder.kill(); holder.wait()
    assert slot.acquire(blocking=False) is True
    assert slot.held() is True
    slot.release()
    assert slot.held() is False


def test_dirty_backlog_counts_as_busy(monkeypatch):
    monkeypatch.setattr(resources, "pressure", lambda kind: {"some": 10.0, "full": 5.0, "full300": 5.0})
    monkeypatch.setattr(resources, "dirty_mb", lambda: 1900)
    assert resources.io_saturated()[0] is True
    monkeypatch.setattr(resources, "dirty_mb", lambda: 50)
    assert resources.io_saturated()[0] is False


def test_stale_health_never_blocks_a_chat(monkeypatch):
    """A stale cached result is returned at once; the slow re-check runs in the background."""
    import threading
    from modules import manager as mgr
    import modules.manager as mm
    mid = "browser-use"
    calls, gate = [], threading.Event()

    def slow_check(m_id, m):
        calls.append(m_id)
        gate.wait(5)
        return {"id": m_id, "operational": True, "status": "operational", "checked_at": time.time()}
    monkeypatch.setattr(mgr, "_check", slow_check)
    monkeypatch.setattr(mgr, "_refreshing", set())   # independent of the startup warm-up other tests trigger
    monkeypatch.setitem(mgr._health, mid, {"id": mid, "operational": False, "status": "stopped", "checked_at": 0})
    t = time.time()
    h = mgr.health(mid)
    assert time.time() - t < 0.5 and h["status"] == "stopped"      # last real result, instantly
    mgr.health(mid)                                                 # no second concurrent re-check
    time.sleep(0.2)
    assert calls == [mid]
    gate.set()


def test_expensive_check_reused_in_background_but_rerun_when_asked(monkeypatch):
    from modules import manager as mgr
    m = mgr.get("browser-use")
    runs = []
    monkeypatch.setattr(type(m), "check_installed", lambda self: (True, "ok"))
    monkeypatch.setattr(type(m), "check_configured", lambda self: (True, "ok"))
    monkeypatch.setattr(type(m), "check_running", lambda self: (None, "no service"))
    monkeypatch.setattr(type(m), "version", lambda self: "1")
    monkeypatch.setattr(type(m), "check_connection", lambda self: (runs.append(1) or True, "launched"))
    mgr._deep.pop("browser-use", None)
    mgr.health("browser-use", refresh=True)                    # explicit: runs the browser
    mgr.health("browser-use", refresh=True, deep=False)        # scheduled/background: reuses it
    assert len(runs) == 1
    assert "verified 0 min ago" in mgr._health["browser-use"]["connected_detail"]
    mgr.health("browser-use", refresh=True)                    # Health check button: runs it again
    assert len(runs) == 2


def test_first_check_running_reports_checking_not_blocking(monkeypatch):
    from modules import manager as mgr
    monkeypatch.delitem(mgr._health, "openhands", raising=False)
    monkeypatch.setattr(mgr, "_refreshing", {"openhands"})
    t = time.time()
    h = mgr.health("openhands")
    assert time.time() - t < 0.2 and h["status"] == "checking" and h["operational"] is False
