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


# ---------------------------------------------------------------- System Control Centre (stage 2)
import glob  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402

_io_prev: dict = {}
_io_lock = threading.Lock()


def _rate(key: str, value: float, now: float) -> float | None:
    """Per-second rate of a cumulative counter since the previous call (None on the first call)."""
    with _io_lock:
        prev = _io_prev.get(key)
        _io_prev[key] = (value, now)
    if not prev or now <= prev[1]:
        return None
    return max(0.0, (value - prev[0]) / (now - prev[1]))


def disks() -> dict:
    """Mounted filesystems plus live disk throughput and how busy the disks are."""
    now = time.time()
    parts = []
    u = psutil.disk_usage("/")          # the system as the owner sees it (an overlay on a live USB like this one)
    parts.append({"device": "system", "mount": "/", "fstype": "root", "total": u.total, "used": u.used, "free": u.free, "percent": u.percent})
    seen = {"/"}
    for p in psutil.disk_partitions(all=False):
        if p.fstype in ("squashfs", "tmpfs", "devtmpfs", "overlay", "iso9660") or p.device.startswith("/dev/loop") \
                or p.mountpoint.startswith(("/snap", "/boot/efi")) or p.mountpoint in seen:
            continue
        try:
            u = psutil.disk_usage(p.mountpoint)
        except OSError:
            continue
        seen.add(p.mountpoint)
        parts.append({"device": p.device, "mount": p.mountpoint, "fstype": p.fstype, "total": u.total, "used": u.used,
                      "free": u.free, "percent": u.percent})
    io = psutil.disk_io_counters()
    out = {"partitions": parts}
    if io:
        out["read_bps"] = _rate("disk_r", io.read_bytes, now)
        out["write_bps"] = _rate("disk_w", io.write_bytes, now)
        busy = _rate("disk_busy", getattr(io, "busy_time", 0) / 1000.0, now)
        out["busy_percent"] = None if busy is None else round(min(100.0, busy * 100), 1)
    return out


def network_rates() -> dict:
    now = time.time()
    n = psutil.net_io_counters()
    return {"sent_bps": _rate("net_s", n.bytes_sent, now), "recv_bps": _rate("net_r", n.bytes_recv, now)}


def gpu() -> dict:
    """What can honestly be read without root: NVIDIA utilisation via nvidia-smi; for Intel/AMD the current clock
    (usage percentages need root tools such as intel_gpu_top, so none is invented)."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5)
        if out.returncode == 0 and out.stdout.strip():
            name, util, mu, mt, temp = [x.strip() for x in out.stdout.splitlines()[0].split(",")]
            return {"supported": True, "name": name, "utilization_percent": float(util), "memory_used_mb": float(mu),
                    "memory_total_mb": float(mt), "temperature": float(temp)}
    except (OSError, subprocess.TimeoutExpired, ValueError):
        pass
    for card in sorted(glob.glob("/sys/class/drm/card[0-9]")):
        try:
            cur = int(open(f"{card}/gt_act_freq_mhz").read() if os.path.exists(f"{card}/gt_act_freq_mhz")
                      else open(f"{card}/gt_cur_freq_mhz").read())
            mx = int(open(f"{card}/gt_max_freq_mhz").read())
        except (OSError, ValueError):
            continue
        vendor = ""
        try:
            vendor = {"0x8086": "Intel", "0x1002": "AMD"}.get(open(f"{card}/device/vendor").read().strip(), "")
        except OSError:
            pass
        return {"supported": "partial", "name": f"{vendor} integrated graphics".strip(), "clock_mhz": cur, "max_clock_mhz": mx,
                "note": "Clock speed only – GPU usage % needs root tools (intel_gpu_top), so it is not shown."}
    return {"supported": False, "note": "No GPU monitoring available on this machine."}


def sensors() -> dict:
    temps = {}
    try:
        for name, entries in (psutil.sensors_temperatures() or {}).items():
            temps[name] = [{"label": e.label or name, "current": e.current, "high": e.high, "critical": e.critical} for e in entries]
    except (AttributeError, OSError):
        pass
    fans = {}
    try:
        fans = {k: [f.current for f in v] for k, v in (psutil.sensors_fans() or {}).items()}
    except (AttributeError, OSError):
        pass
    return {"temperatures": temps, "fans": fans}


def services(scope: str = "system") -> list[dict]:
    base = ["systemctl"] + (["--user"] if scope == "user" else [])
    try:
        out = subprocess.run(base + ["list-units", "--type=service", "--all", "--no-legend", "--plain", "--no-pager"],
                             capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    rows = []
    for line in out.splitlines():
        parts = line.split(None, 4)
        if len(parts) >= 4 and parts[0].endswith(".service"):
            rows.append({"name": parts[0], "load": parts[1], "active": parts[2], "sub": parts[3],
                         "description": parts[4] if len(parts) > 4 else "", "scope": scope})
    order = {"failed": 0, "active": 1, "activating": 1, "deactivating": 2, "inactive": 3}
    return sorted(rows, key=lambda r: (order.get(r["active"], 4), r["name"]))


def alerts(limit: int = 30) -> dict:
    rows = db.query("SELECT id, title, body, level, created_at FROM notifications WHERE category='health' ORDER BY id DESC LIMIT ?", (limit,))
    return {"thresholds": {"cpu": float(kv.get("alert_cpu", 95)), "mem": float(kv.get("alert_mem", 92)),
                           "disk": float(kv.get("alert_disk", 92))}, "recent": rows}


def set_thresholds(cpu: float | None = None, mem: float | None = None, disk: float | None = None) -> dict:
    for k, v in (("alert_cpu", cpu), ("alert_mem", mem), ("alert_disk", disk)):
        if v is not None:
            if not 10 <= float(v) <= 100:
                raise ValueError("Thresholds must be between 10 and 100 %")
            kv.set(k, float(v))
    return alerts(0)["thresholds"]


def memory_by_app(limit: int = 12) -> list[dict]:
    """Resident memory summed per program name – answers "what's using all my RAM?" better than single processes."""
    groups: dict[str, dict] = {}
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            rss = p.info["memory_info"].rss if p.info["memory_info"] else 0
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        g = groups.setdefault(p.info["name"] or "?", {"name": p.info["name"] or "?", "rss": 0, "processes": 0})
        g["rss"] += rss
        g["processes"] += 1
    total = psutil.virtual_memory().total
    out = sorted(groups.values(), key=lambda g: g["rss"], reverse=True)[:limit]
    for g in out:
        g["mb"] = round(g["rss"] / 2**20)
        g["percent"] = round(100 * g["rss"] / total, 1)
    return out


def why_slow() -> dict:
    """Measured findings about what is slowing the computer down right now (each one backed by a number)."""
    from core.computer_control import system
    cpu_times = psutil.cpu_times_percent(interval=1.0)
    s = snapshot()
    d = disks()
    time.sleep(1.0)
    d = disks()
    cores = s["cpu_count"] or 1
    blocked = 0
    for p in psutil.process_iter(["status"]):
        try:
            if p.info["status"] == psutil.STATUS_DISK_SLEEP:
                blocked += 1
        except psutil.NoSuchProcess:
            pass
    procs = system.processes("cpu", 6)
    mem_apps = memory_by_app(6)
    iowait = getattr(cpu_times, "iowait", 0.0)
    findings = []
    if iowait >= 25 or (d.get("busy_percent") or 0) >= 80:
        findings.append(f"The disk is the bottleneck: the CPUs spend {iowait:.0f}% of their time waiting for it"
                        + (f", it is {d['busy_percent']:.0f}% busy" if d.get("busy_percent") is not None else "")
                        + f" and {blocked} processes are stuck waiting on it.")
    if s["load"][0] > cores * 1.5:
        findings.append(f"The load average is {s['load'][0]} on {cores} CPU threads – more work is queued than the CPU can run.")
    if s["cpu"] >= 85:
        findings.append(f"CPU usage is {s['cpu']:.0f}%; busiest: " + ", ".join(f"{p['name']} {p['cpu_percent']:.0f}%" for p in procs[:3]) + ".")
    if s["mem"]["percent"] >= 85:
        findings.append(f"Memory is {s['mem']['percent']:.0f}% used; largest: " + ", ".join(f"{g['name']} {g['mb']} MB" for g in mem_apps[:3])
                        + (" – and there is no swap, so the system cannot page out." if not s["swap"]["total"] else "."))
    hot = [(n, t) for n, t in (s.get("temps") or {}).items() if t >= 85]
    if hot:
        findings.append("Running hot: " + ", ".join(f"{n} {t:.0f}°C" for n, t in hot) + " – the CPU may be throttling.")
    if s["disk"]["percent"] >= 90:
        findings.append(f"The system disk is {s['disk']['percent']:.0f}% full.")
    return {"findings": findings or ["Nothing stands out right now – CPU, memory, disk and temperatures are within normal ranges."],
            "measurements": {"cpu_percent": s["cpu"], "iowait_percent": round(iowait, 1), "load": s["load"], "cpu_threads": cores,
                             "memory_percent": s["mem"]["percent"], "swap_total": s["swap"]["total"],
                             "disk_busy_percent": d.get("busy_percent"), "disk_read_bps": d.get("read_bps"),
                             "disk_write_bps": d.get("write_bps"), "processes_waiting_on_disk": blocked,
                             "temperatures": s.get("temps")},
            "top_cpu": procs, "top_memory_by_app": mem_apps}
