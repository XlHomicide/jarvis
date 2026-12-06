"""System Control Centre: real measurements from this machine, honest GPU reporting, real per-process CPU, services,
alert thresholds, and the 'why is my computer slow' analysis backed by numbers."""
import time

import pytest
from fastapi.testclient import TestClient

from core.computer_control import system
from core.monitoring import monitor


def test_disks_and_rates_are_measured():
    monitor.disks(); time.sleep(0.3)
    d = monitor.disks()
    assert d["partitions"] and any(p["mount"] == "/" for p in d["partitions"])
    assert d["read_bps"] is not None and d["write_bps"] is not None and 0 <= d["busy_percent"] <= 100
    monitor.network_rates(); time.sleep(0.2)
    n = monitor.network_rates()
    assert n["recv_bps"] is not None and n["recv_bps"] >= 0


def test_gpu_never_invents_a_usage_percentage():
    g = monitor.gpu()
    assert g["supported"] in (True, "partial", False)
    if g["supported"] == "partial":
        assert "utilization_percent" not in g and g["clock_mhz"] <= g["max_clock_mhz"] and "root" in g["note"]


def test_processes_report_real_cpu_and_memory():
    busy = time.time()
    system._proc_primed[0] = 0
    ps = system.processes("cpu", 400)
    assert ps and all({"pid", "name", "cpu_percent", "rss_mb"} <= set(p) for p in ps)
    me = next(p for p in system.processes("mem", 400) if p["pid"] == __import__("os").getpid())
    assert me["rss_mb"] > 10


def test_memory_by_app_groups_processes():
    g = monitor.memory_by_app(5)
    assert g and g[0]["mb"] >= g[-1]["mb"] and all(x["processes"] >= 1 for x in g)


def test_services_listed_with_states():
    rows = monitor.services("user")
    assert rows and all(r["name"].endswith(".service") for r in rows)


def test_thresholds_validated():
    old = monitor.alerts(0)["thresholds"]
    try:
        assert monitor.set_thresholds(cpu=90)["cpu"] == 90
        with pytest.raises(ValueError):
            monitor.set_thresholds(mem=5)
    finally:
        monitor.set_thresholds(**old)


def test_why_slow_findings_are_backed_by_numbers(monkeypatch):
    r = monitor.why_slow()
    m = r["measurements"]
    assert r["findings"] and {"iowait_percent", "load", "cpu_threads", "memory_percent", "processes_waiting_on_disk"} <= set(m)
    # a saturated disk is named as the bottleneck with its numbers
    class CT:
        iowait = 70.0
    monkeypatch.setattr(monitor.psutil, "cpu_times_percent", lambda interval=None: CT())
    monkeypatch.setattr(monitor.time, "sleep", lambda s: None)
    r = monitor.why_slow()
    assert any("disk is the bottleneck" in f and "70%" in f for f in r["findings"])


def test_endpoints():
    from backend.api.app import app
    from core.config import settings
    h = {"Authorization": f"Bearer {settings.desktop_token}"}
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        o = c.get("/api/system/overview", headers=h).json()
        assert {"snapshot", "disks", "net", "gpu", "sensors"} <= set(o)
        assert c.put("/api/system/alerts", json={"disk": 5}, headers=h).status_code == 400


def test_busy_reports_running_module_jobs():
    from backend.api.app import app
    from core.config import settings
    from modules.manager import manager
    h = {"Authorization": f"Bearer {settings.desktop_token}"}
    manager.jobs["t1"] = {"id": "t1", "module": "anythingllm", "action": "install", "status": "running", "log": ["Copying blob"], "started": 1.0}
    try:
        with TestClient(app, client=("127.0.0.1", 5000)) as c:
            b = c.get("/api/system/busy", headers=h).json()
        assert b["busy"] and b["module_jobs"][0]["module"] == "anythingllm"
    finally:
        manager.jobs.pop("t1", None)
