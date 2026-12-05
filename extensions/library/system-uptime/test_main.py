from jarvis_ext import PermissionDenied, TestAPI

import main


def make(snapshot, perms=("system.read",)):
    api = TestAPI(permissions=list(perms), responses={"system_snapshot": snapshot})
    main.register(api)
    return api


def test_healthy_report():
    r = make({"cpu": 12, "memory": {"percent": 40}, "disk": {"percent": 50}, "uptime_s": 93784}).invoke("uptime_report")
    assert r["verdict"] == "healthy"
    assert r["uptime"] == "1d 2h 3m"


def test_critical_when_any_metric_high():
    r = make({"cpu": 5, "memory": {"percent": 95}, "disk": {"percent": 10}, "uptime_s": 60}).invoke("uptime_report")
    assert r["verdict"] == "critical"


def test_busy_and_unknown_uptime():
    r = make({"cpu": 80, "memory": {"percent": 10}, "disk": {"percent": 10}}).invoke("uptime_report")
    assert r["verdict"] == "busy" and r["uptime"] == "unknown"


def test_requires_permission():
    api = make({"cpu": 1}, perms=())
    try:
        api.invoke("uptime_report")
    except PermissionDenied:
        return
    raise AssertionError("expected PermissionDenied")
