"""Live system metrics + threshold alerts."""
from __future__ import annotations

import os
import socket
import time

import psutil

from backend.services import kv
from core.events import bus
from database.db import db

_last_alert: dict[str, float] = {}
_ALERT_COOLDOWN = 1800


def snapshot() -> dict:
    vm = psutil.virtual_memory()
    sw = psutil.swap_memory()
    du = psutil.disk_usage("/")
    net = psutil.net_io_counters()
    try:
        load = os.getloadavg()
    except OSError:
        load = (0, 0, 0)
    temps = {}
    try:
        for name, entries in (psutil.sensors_temperatures() or {}).items():
            if entries:
                temps[name] = round(max(e.current for e in entries), 1)
    except (AttributeError, OSError):
        pass
    battery = None
    try:
        b = psutil.sensors_battery()
        if b:
            battery = {"percent": round(b.percent), "plugged": b.power_plugged}
    except (AttributeError, OSError):
        pass
    return {
        "ts": time.time(), "hostname": socket.gethostname(),
        "cpu": psutil.cpu_percent(interval=None), "cpu_per_core": psutil.cpu_percent(percpu=True),
        "cpu_count": psutil.cpu_count(), "load": [round(x, 2) for x in load],
        "mem": {"total": vm.total, "used": vm.total - vm.available, "available": vm.available, "percent": vm.percent},
        "swap": {"total": sw.total, "used": sw.used, "percent": sw.percent},
        "disk": {"total": du.total, "used": du.used, "free": du.free, "percent": du.percent},
        "net": {"sent": net.bytes_sent, "recv": net.bytes_recv},
        "uptime": time.time() - psutil.boot_time(), "processes": len(psutil.pids()),
        "temps": temps, "battery": battery,
    }


def sample_and_store() -> dict:
    s = snapshot()
    db.execute("INSERT OR REPLACE INTO metrics(ts,cpu,mem,disk,net_sent,net_recv,load1) VALUES(?,?,?,?,?,?,?)",
               (s["ts"], s["cpu"], s["mem"]["percent"], s["disk"]["percent"], s["net"]["sent"], s["net"]["recv"],
                s["load"][0]))
    db.execute("DELETE FROM metrics WHERE ts<?", (time.time() - 7 * 86400,))
    bus.publish("metrics", s)
    _check_thresholds(s)
    return s


def _check_thresholds(s: dict) -> None:
    from backend.services.notifications import notify
    checks = [("cpu", s["cpu"], kv.get("alert_cpu", 95), "CPU usage high"),
              ("mem", s["mem"]["percent"], kv.get("alert_mem", 92), "Memory usage high"),
              ("disk", s["disk"]["percent"], kv.get("alert_disk", 92), "Disk almost full")]
    for key, value, limit, title in checks:
        if value >= float(limit) and time.time() - _last_alert.get(key, 0) > _ALERT_COOLDOWN:
            _last_alert[key] = time.time()
            level = "critical" if key == "disk" and value >= 98 else "warning"
            notify(title, f"{title}: {value:.0f}% (threshold {limit}%).", level=level, category="health")


def history(hours: int = 6) -> list[dict]:
    rows = db.query("SELECT * FROM metrics WHERE ts>? ORDER BY ts", (time.time() - hours * 3600,))
    step = max(1, len(rows) // 300)
    return rows[::step]
