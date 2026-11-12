"""Live system monitoring, alerting and diagnostics.

Sampling is adaptive: every ``interval_s`` while a HUD is connected, every
``idle_interval_s`` otherwise, keeping idle CPU usage negligible.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Callable

import psutil

from jarvis.core.config import SettingsManager
from jarvis.core.db import Database
from jarvis.core.events import EventBus
from jarvis.services.terminal import run_exec

log = logging.getLogger("jarvis.monitor")

REAL_FS = {"ext2", "ext3", "ext4", "xfs", "btrfs", "f2fs", "vfat", "exfat", "ntfs", "ntfs3", "fuseblk", "zfs",
           "overlay", "iso9660", "hfsplus", "jfs", "reiserfs", "nilfs2", "udf", "fuse.sshfs"}
SKIP_MOUNT_PREFIX = ("/proc", "/sys", "/dev", "/run/user/", "/snap/", "/var/lib/docker", "/run/credentials")


def _gb(n: float) -> float:
    return round(n / 1024 ** 3, 2)


class SystemMonitor:
    def __init__(self, settings: SettingsManager, db: Database, bus: EventBus):
        self.settings = settings
        self.db = db
        self.bus = bus
        self._last_net: tuple[float, Any] | None = None
        self._last_disk_io: tuple[float, Any] | None = None
        self._last_snapshot: dict[str, Any] = {}
        self._alert_last: dict[str, float] = {}
        self._cpu_high_since: float | None = None
        self._last_history = 0.0
        self._known_failed: set[str] = set()
        self._task: asyncio.Task | None = None
        self.notify: Callable[..., Any] | None = None
        self.has_clients: Callable[[], bool] = lambda: False
        psutil.cpu_percent(None)

    # ---------------------------------------------------------- snapshot
    def snapshot(self) -> dict[str, Any]:
        now = time.time()
        vm = psutil.virtual_memory()
        sw = psutil.swap_memory()
        per_cpu = psutil.cpu_percent(None, percpu=True)
        cpu = round(sum(per_cpu) / len(per_cpu), 1) if per_cpu else 0.0
        try:
            freq = psutil.cpu_freq()
            freq_mhz = round(freq.current) if freq else None
        except (OSError, NotImplementedError, AttributeError):
            freq_mhz = None
        try:
            load = [round(x, 2) for x in os.getloadavg()]
        except OSError:
            load = []
        net = psutil.net_io_counters()
        rx_rate = tx_rate = 0.0
        if self._last_net:
            dt = now - self._last_net[0]
            if dt > 0:
                rx_rate = max(0.0, (net.bytes_recv - self._last_net[1].bytes_recv) / dt)
                tx_rate = max(0.0, (net.bytes_sent - self._last_net[1].bytes_sent) / dt)
        self._last_net = (now, net)
        read_rate = write_rate = 0.0
        try:
            dio = psutil.disk_io_counters()
            if dio and self._last_disk_io:
                dt = now - self._last_disk_io[0]
                if dt > 0:
                    read_rate = max(0.0, (dio.read_bytes - self._last_disk_io[1].read_bytes) / dt)
                    write_rate = max(0.0, (dio.write_bytes - self._last_disk_io[1].write_bytes) / dt)
            if dio:
                self._last_disk_io = (now, dio)
        except (OSError, RuntimeError):
            pass
        snap = {
            "ts": now,
            "cpu": {"percent": cpu, "per_core": per_cpu, "cores": psutil.cpu_count(logical=True),
                    "physical": psutil.cpu_count(logical=False), "freq_mhz": freq_mhz, "load": load,
                    "temperature_c": self.cpu_temperature()},
            "memory": {"total": vm.total, "used": vm.total - vm.available, "available": vm.available,
                       "percent": vm.percent},
            "swap": {"total": sw.total, "used": sw.used, "percent": sw.percent},
            "disks": self.disks(),
            "disk_io": {"read_bps": round(read_rate), "write_bps": round(write_rate)},
            "network": {"rx_bps": round(rx_rate), "tx_bps": round(tx_rate), "rx_total": net.bytes_recv,
                        "tx_total": net.bytes_sent},
            "battery": self.battery(),
            "uptime_s": int(now - psutil.boot_time()),
            "processes": len(psutil.pids()),
        }
        self._last_snapshot = snap
        return snap

    def cpu_temperature(self) -> float | None:
        try:
            temps = psutil.sensors_temperatures()
        except (AttributeError, OSError):
            return None
        if not temps:
            return None
        for key in ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz", "thinkpad"):
            if key in temps and temps[key]:
                vals = [t.current for t in temps[key] if t.current]
                if vals:
                    return round(max(vals), 1)
        vals = [t.current for arr in temps.values() for t in arr if t.current]
        return round(max(vals), 1) if vals else None

    def battery(self) -> dict[str, Any] | None:
        try:
            b = psutil.sensors_battery()
        except (AttributeError, OSError):
            return None
        if b is None:
            return None
        return {"percent": round(b.percent, 1), "plugged": b.power_plugged,
                "secs_left": b.secsleft if b.secsleft not in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN) else None}

    def disks(self) -> list[dict[str, Any]]:
        out = []
        seen: set[str] = set()
        removable = self._removable_devices()
        for part in psutil.disk_partitions(all=False):
            if part.fstype not in REAL_FS or part.mountpoint.startswith(SKIP_MOUNT_PREFIX):
                continue
            if part.device in seen and part.fstype != "overlay":
                continue
            seen.add(part.device)
            try:
                u = psutil.disk_usage(part.mountpoint)
            except (PermissionError, OSError):
                continue
            dev = os.path.basename(part.device)
            base = re.sub(r"(p?\d+)$", "", dev) if not dev.startswith("nvme") else re.sub(r"p\d+$", "", dev)
            out.append({"device": part.device, "mount": part.mountpoint, "fstype": part.fstype, "total": u.total,
                        "used": u.used, "free": u.free, "percent": u.percent,
                        "removable": base in removable or dev in removable,
                        "persistence": "persistence" in part.mountpoint.lower()})
        return out

    @staticmethod
    def _removable_devices() -> set[str]:
        out = set()
        for dev in Path("/sys/block").glob("*"):
            try:
                if (dev / "removable").read_text().strip() == "1":
                    out.add(dev.name)
                    continue
                link = os.path.realpath(dev)
                if "/usb" in link:
                    out.add(dev.name)
            except OSError:
                continue
        return out

    # --------------------------------------------------------- processes
    async def top_processes(self, sort_by: str = "memory", limit: int = 15) -> list[dict[str, Any]]:
        def sample() -> list[dict[str, Any]]:
            procs = []
            for p in psutil.process_iter(["pid", "name"]):
                try:
                    p.cpu_percent(None)
                    procs.append(p)
                except psutil.Error:
                    pass
            time.sleep(0.6)
            cores = psutil.cpu_count() or 1
            rows = []
            for p in procs:
                try:
                    with p.oneshot():
                        mem = p.memory_info()
                        rows.append({
                            "pid": p.pid, "name": p.name(), "user": p.username(),
                            "cpu": round(p.cpu_percent(None) / cores, 1), "rss": mem.rss,
                            "memory_percent": round(p.memory_percent(), 2), "status": p.status(),
                            "started": p.create_time(),
                            "cmdline": " ".join(p.cmdline())[:300],
                        })
                except (psutil.Error, OSError):
                    continue
            key = "cpu" if sort_by == "cpu" else "rss"
            rows.sort(key=lambda r: r[key], reverse=True)
            return rows[:limit]

        return await asyncio.to_thread(sample)

    def process_info(self, pid: int) -> dict[str, Any]:
        p = psutil.Process(pid)
        with p.oneshot():
            info = {"pid": pid, "name": p.name(), "exe": _safe(p.exe), "cmdline": " ".join(_safe(p.cmdline) or []),
                    "cwd": _safe(p.cwd), "user": p.username(), "status": p.status(), "started": p.create_time(),
                    "rss": p.memory_info().rss, "threads": p.num_threads(), "ppid": p.ppid(),
                    "children": [c.pid for c in p.children()],
                    "open_files": len(_safe(p.open_files) or []),
                    "connections": len(_safe(lambda: p.net_connections(kind="inet")) or [])}
        return info

    # ------------------------------------------------------- services
    async def systemd_failed(self) -> dict[str, Any]:
        if not shutil.which("systemctl"):
            return {"available": False, "error": "systemctl not installed"}
        result: dict[str, Any] = {"available": True, "system": [], "user": []}
        for scope, extra in (("system", []), ("user", ["--user"])):
            rc, out, err = await run_exec(["systemctl", *extra, "list-units", "--failed", "--plain", "--no-legend",
                                           "--no-pager"], timeout=8)
            if rc is None or ("System has not been booted with systemd" in err) or ("Failed to connect" in err):
                result[f"{scope}_error"] = (err or "unavailable").strip()[:200]
                if scope == "system":
                    result["available"] = False
                continue
            units = []
            for line in out.splitlines():
                parts = line.split(None, 4)
                if len(parts) >= 4:
                    units.append({"unit": parts[0], "load": parts[1], "active": parts[2], "sub": parts[3],
                                  "description": parts[4] if len(parts) > 4 else ""})
            result[scope] = units
        return result

    async def service_status(self, unit: str, user: bool = False) -> dict[str, Any]:
        if not shutil.which("systemctl"):
            return {"unit": unit, "available": False, "error": "systemctl not installed"}
        args = ["systemctl"] + (["--user"] if user else []) + [
            "show", unit, "--no-pager", "-p", "Id,Description,LoadState,ActiveState,SubState,MainPID,NRestarts,"
            "ExecMainStartTimestamp,ExecMainStatus,Result,FragmentPath,UnitFileState,MemoryCurrent"]
        rc, out, err = await run_exec(args, timeout=8)
        if rc != 0:
            return {"unit": unit, "available": False, "error": (err or out).strip()[:300]}
        props = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        return {"unit": unit, "available": True, "scope": "user" if user else "system",
                "description": props.get("Description", ""), "load": props.get("LoadState"),
                "active": props.get("ActiveState"), "sub": props.get("SubState"),
                "main_pid": int(props.get("MainPID", "0") or 0), "restarts": int(props.get("NRestarts", "0") or 0),
                "since": props.get("ExecMainStartTimestamp", ""), "result": props.get("Result", ""),
                "exit_status": props.get("ExecMainStatus", ""), "unit_file": props.get("FragmentPath", ""),
                "enabled": props.get("UnitFileState", ""),
                "memory": int(props["MemoryCurrent"]) if props.get("MemoryCurrent", "").isdigit() else None}

    async def list_services(self, user: bool = False, state: str = "") -> list[dict[str, Any]]:
        if not shutil.which("systemctl"):
            return []
        args = ["systemctl"] + (["--user"] if user else []) + ["list-units", "--type=service", "--all", "--plain",
                                                                "--no-legend", "--no-pager"]
        rc, out, _ = await run_exec(args, timeout=10)
        if rc != 0:
            return []
        rows = []
        for line in out.splitlines():
            parts = line.split(None, 4)
            if len(parts) >= 4:
                row = {"unit": parts[0], "load": parts[1], "active": parts[2], "sub": parts[3],
                       "description": parts[4] if len(parts) > 4 else "", "scope": "user" if user else "system"}
                if not state or row["active"] == state or row["sub"] == state:
                    rows.append(row)
        return rows

    async def docker(self) -> dict[str, Any]:
        if not shutil.which("docker"):
            return {"available": False, "error": "docker CLI not installed", "containers": []}
        rc, out, err = await run_exec(["docker", "ps", "-a", "--format", "{{json .}}"], timeout=10)
        if rc != 0:
            msg = (err or out).strip()
            hint = ""
            if "permission denied" in msg.lower():
                hint = " (add your user to the 'docker' group: sudo usermod -aG docker $USER, then log out/in)"
            elif "cannot connect" in msg.lower() or "is the docker daemon running" in msg.lower():
                hint = " (Docker daemon is not running: sudo systemctl start docker)"
            return {"available": False, "error": msg[:300] + hint, "containers": []}
        containers = []
        for line in out.splitlines():
            try:
                c = json.loads(line)
            except ValueError:
                continue
            containers.append({"id": c.get("ID"), "name": c.get("Names"), "image": c.get("Image"),
                               "state": c.get("State"), "status": c.get("Status"), "ports": c.get("Ports"),
                               "created": c.get("CreatedAt")})
        running = sum(1 for c in containers if c["state"] == "running")
        return {"available": True, "containers": containers, "running": running, "total": len(containers)}

    async def usb_storage(self) -> dict[str, Any]:
        devices: list[dict[str, Any]] = []
        if shutil.which("lsblk"):
            rc, out, _ = await run_exec(["lsblk", "-J", "-b", "-o",
                                         "NAME,PATH,SIZE,TYPE,MOUNTPOINT,FSTYPE,LABEL,RM,HOTPLUG,TRAN,MODEL,FSUSE%"], timeout=8)
            if rc == 0:
                try:
                    data = json.loads(out)
                except ValueError:
                    data = {"blockdevices": []}

                def walk(nodes, parent=None):
                    for n in nodes or []:
                        removable = str(n.get("rm")) in ("1", "True", "true") or str(n.get("hotplug")) in ("1", "True", "true") or (n.get("tran") == "usb")
                        if parent is not None:
                            removable = removable or parent.get("_removable", False)
                        n["_removable"] = removable
                        if removable and n.get("type") in ("disk", "part", "crypt", "lvm"):
                            entry = {"name": n.get("name"), "path": n.get("path"), "size": int(n.get("size") or 0),
                                     "type": n.get("type"), "mount": n.get("mountpoint"), "fstype": n.get("fstype"),
                                     "label": n.get("label"), "model": n.get("model") or (parent or {}).get("model"),
                                     "transport": n.get("tran") or (parent or {}).get("tran")}
                            if n.get("mountpoint"):
                                try:
                                    u = psutil.disk_usage(n["mountpoint"])
                                    entry.update({"used": u.used, "free": u.free, "percent": u.percent})
                                except OSError:
                                    pass
                            devices.append(entry)
                        walk(n.get("children"), n)

                walk(data.get("blockdevices"))
        persistence = self.persistence_info()
        return {"devices": devices, "persistence": persistence}

    @staticmethod
    def persistence_info() -> dict[str, Any]:
        info: dict[str, Any] = {"live_system": False, "persistence": False, "mounts": []}
        try:
            cmdline = Path("/proc/cmdline").read_text()
        except OSError:
            cmdline = ""
        if "boot=live" in cmdline:
            info["live_system"] = True
        if "persistence" in cmdline:
            info["persistence_requested"] = True
        try:
            mounts = Path("/proc/mounts").read_text().splitlines()
        except OSError:
            mounts = []
        for line in mounts:
            parts = line.split()
            if len(parts) < 3:
                continue
            dev, mnt, fs = parts[:3]
            if "persistence" in mnt or mnt.startswith("/run/live/persistence") or (mnt == "/" and fs == "overlay" and info["live_system"]):
                entry: dict[str, Any] = {"device": dev, "mount": mnt, "fstype": fs}
                try:
                    u = psutil.disk_usage(mnt)
                    entry.update({"total": u.total, "used": u.used, "free": u.free, "percent": u.percent})
                except OSError:
                    pass
                info["mounts"].append(entry)
                if "persistence" in mnt:
                    info["persistence"] = True
        return info

    async def disk_health(self) -> dict[str, Any]:
        disks = [d.name for d in Path("/sys/block").glob("*") if not d.name.startswith(("loop", "ram", "zram", "dm-", "sr"))]
        results = []
        for d in disks:
            entry: dict[str, Any] = {"device": f"/dev/{d}"}
            try:
                state = (Path("/sys/block") / d / "device" / "state").read_text().strip()
                entry["kernel_state"] = state
            except OSError:
                pass
            if shutil.which("smartctl"):
                rc, out, err = await run_exec(["smartctl", "-H", "-j", f"/dev/{d}"], timeout=10)
                if rc is not None and out.strip().startswith("{"):
                    try:
                        j = json.loads(out)
                        passed = j.get("smart_status", {}).get("passed")
                        entry["smart_passed"] = passed
                        msgs = [m.get("string") for m in j.get("smartctl", {}).get("messages", [])]
                        if passed is None and msgs:
                            entry["note"] = "; ".join(m for m in msgs if m)[:200]
                    except ValueError:
                        entry["note"] = "unparseable smartctl output"
                else:
                    entry["note"] = "SMART needs root: run 'sudo smartctl -H /dev/%s'" % d
            else:
                entry["note"] = "smartmontools not installed (sudo apt install smartmontools)"
            results.append(entry)
        return {"disks": results}

    async def listening_ports(self) -> list[dict[str, Any]]:
        out = []
        try:
            conns = psutil.net_connections(kind="inet")
        except (psutil.AccessDenied, OSError):
            conns = []
        for c in conns:
            if c.status == psutil.CONN_LISTEN and c.laddr:
                name = ""
                if c.pid:
                    try:
                        name = psutil.Process(c.pid).name()
                    except psutil.Error:
                        pass
                out.append({"address": c.laddr.ip, "port": c.laddr.port, "pid": c.pid, "process": name})
        out.sort(key=lambda r: r["port"])
        return out

    async def network_interfaces(self) -> list[dict[str, Any]]:
        stats = psutil.net_if_stats()
        addrs = psutil.net_if_addrs()
        io = psutil.net_io_counters(pernic=True)
        out = []
        for name, st in stats.items():
            out.append({"name": name, "up": st.isup, "speed_mbps": st.speed, "mtu": st.mtu,
                        "addresses": [a.address for a in addrs.get(name, []) if a.family.name in ("AF_INET", "AF_INET6")],
                        "rx": io[name].bytes_recv if name in io else 0, "tx": io[name].bytes_sent if name in io else 0})
        return out

    # ------------------------------------------------------ diagnosis
    async def diagnose_slowness(self) -> dict[str, Any]:
        snap = self.snapshot()
        await asyncio.sleep(0.5)
        snap = self.snapshot()
        findings: list[dict[str, str]] = []
        top_cpu = await self.top_processes("cpu", 8)
        top_mem = await self.top_processes("memory", 8)
        cores = snap["cpu"]["cores"] or 1
        if snap["cpu"]["percent"] > 80:
            names = ", ".join(f"{p['name']} ({p['cpu']}%)" for p in top_cpu[:3])
            findings.append({"severity": "high", "area": "cpu", "detail": f"CPU is at {snap['cpu']['percent']}%. Top consumers: {names}."})
        if snap["cpu"]["load"] and snap["cpu"]["load"][0] > cores * 1.5:
            findings.append({"severity": "medium", "area": "load", "detail": f"Load average {snap['cpu']['load'][0]} exceeds 1.5× core count ({cores})."})
        mem = snap["memory"]
        if mem["percent"] > 85:
            names = ", ".join(f"{p['name']} ({_gb(p['rss'])} GB)" for p in top_mem[:3])
            findings.append({"severity": "high", "area": "memory", "detail": f"Memory is {mem['percent']}% used ({_gb(mem['available'])} GB free). Largest: {names}."})
        if snap["swap"]["total"] and snap["swap"]["percent"] > 40:
            findings.append({"severity": "medium", "area": "swap", "detail": f"Swap is {snap['swap']['percent']}% used — the system is paging to disk."})
        for d in snap["disks"]:
            if d["percent"] >= 95:
                findings.append({"severity": "high", "area": "disk", "detail": f"{d['mount']} is {d['percent']}% full ({_gb(d['free'])} GB free)."})
            elif d["percent"] >= 88:
                findings.append({"severity": "medium", "area": "disk", "detail": f"{d['mount']} is {d['percent']}% full."})
        try:
            iow = psutil.cpu_times_percent(interval=0.5).iowait
            if iow > 15:
                findings.append({"severity": "medium", "area": "io", "detail": f"High I/O wait ({iow}%): processes are waiting on disk."})
        except AttributeError:
            pass
        t = snap["cpu"]["temperature_c"]
        if t and t > 85:
            findings.append({"severity": "high", "area": "thermal", "detail": f"CPU temperature is {t}°C — likely thermal throttling."})
        zombies = sum(1 for p in psutil.process_iter(["status"]) if p.info.get("status") == psutil.STATUS_ZOMBIE)
        if zombies > 10:
            findings.append({"severity": "low", "area": "processes", "detail": f"{zombies} zombie processes present."})
        if not findings:
            findings.append({"severity": "info", "area": "overall", "detail": "No resource bottleneck detected right now."})
        return {"findings": findings, "top_cpu": top_cpu[:5], "top_memory": top_mem[:5],
                "snapshot": {k: snap[k] for k in ("cpu", "memory", "swap", "disks")}}

    # -------------------------------------------------- background loop
    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="system-monitor")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    async def _loop(self) -> None:
        service_check_at = 0.0
        while True:
            cfg = self.settings.current.monitor
            try:
                snap = await asyncio.to_thread(self.snapshot)
                if self.has_clients():
                    self.bus.publish("metrics", snap)
                await self._check_alerts(snap)
                now = time.time()
                if now - self._last_history >= cfg.history_every_s:
                    self._last_history = now
                    await asyncio.to_thread(self._record_history, snap)
                if now - service_check_at > 120:
                    service_check_at = now
                    await self._check_services()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("monitor iteration failed")
            await asyncio.sleep(cfg.interval_s if self.has_clients() else cfg.idle_interval_s)

    def _record_history(self, snap: dict[str, Any]) -> None:
        rows = [(snap["ts"], "cpu", snap["cpu"]["percent"]), (snap["ts"], "mem", snap["memory"]["percent"])]
        for d in snap["disks"]:
            rows.append((snap["ts"], f"disk_used:{d['mount']}", d["used"]))
        self.db.executemany("INSERT INTO metrics(ts, key, value) VALUES(?,?,?)", rows)

    def storage_growth(self, mount: str = "/", days: int = 7) -> dict[str, Any]:
        rows = self.db.query("SELECT ts, value FROM metrics WHERE key=? AND ts>? ORDER BY ts",
                             (f"disk_used:{mount}", time.time() - days * 86400))
        if len(rows) < 2:
            return {"mount": mount, "samples": len(rows), "growth_bytes_per_day": None,
                    "note": "Not enough history yet (samples are recorded every 10 minutes)."}
        first, last = rows[0], rows[-1]
        span = (last["ts"] - first["ts"]) / 86400
        rate = (last["value"] - first["value"]) / span if span > 0 else 0
        free = None
        try:
            free = psutil.disk_usage(mount).free
        except OSError:
            pass
        eta_days = round(free / rate, 1) if rate and rate > 0 and free else None
        return {"mount": mount, "samples": len(rows), "growth_bytes_per_day": round(rate),
                "days_until_full": eta_days, "series": rows[-200:]}

    def _alert(self, key: str, level: str, title: str, body: str) -> None:
        now = time.time()
        cooldown = self.settings.current.monitor.alert_cooldown_s
        if now - self._alert_last.get(key, 0) < cooldown:
            return
        self._alert_last[key] = now
        if self.notify:
            self.notify(title=title, body=body, level=level, category="system")

    async def _check_alerts(self, snap: dict[str, Any]) -> None:
        cfg = self.settings.current.monitor
        for d in snap["disks"]:
            free_pct = 100 - d["percent"]
            if free_pct < cfg.disk_free_percent_warn or _gb(d["free"]) < cfg.disk_free_gb_warn:
                self._alert(f"disk:{d['mount']}", "warning" if free_pct > 3 else "critical", "Low disk space",
                            f"{d['mount']} has {_gb(d['free'])} GB free ({free_pct:.1f}%).")
        if snap["memory"]["percent"] > cfg.mem_percent_warn:
            self._alert("memory", "warning", "High memory usage",
                        f"Memory is {snap['memory']['percent']}% used; {_gb(snap['memory']['available'])} GB available.")
        if snap["cpu"]["percent"] > cfg.cpu_percent_warn:
            if self._cpu_high_since is None:
                self._cpu_high_since = time.time()
            elif time.time() - self._cpu_high_since > cfg.cpu_sustain_s:
                self._alert("cpu", "warning", "Sustained high CPU",
                            f"CPU has been above {cfg.cpu_percent_warn:.0f}% for over {cfg.cpu_sustain_s}s.")
        else:
            self._cpu_high_since = None
        t = snap["cpu"].get("temperature_c")
        if t and t > cfg.temp_warn_c:
            self._alert("thermal", "warning", "High CPU temperature", f"CPU temperature is {t}°C.")

    async def _check_services(self) -> None:
        cfg = self.settings.current.monitor
        failed = await self.systemd_failed()
        if not failed.get("available"):
            return
        current = {f"{scope}:{u['unit']}" for scope in ("system", "user") for u in failed.get(scope, [])}
        for key in current - self._known_failed:
            self._alert(f"svc:{key}", "error", "Service failed", f"{key.split(':', 1)[1]} ({key.split(':')[0]}) has failed.")
        self._known_failed = current
        for unit in cfg.watched_services:
            user = unit.startswith("user:")
            name = unit.split(":", 1)[1] if ":" in unit else unit
            st = await self.service_status(name, user=user)
            if st.get("available") and st.get("active") not in ("active", "activating", "reloading"):
                self._alert(f"watch:{unit}", "error", "Watched service is down", f"{name} is {st.get('active')} ({st.get('sub')}).")

    def prune(self, days: int) -> int:
        cur = self.db.execute("DELETE FROM metrics WHERE ts < ?", (time.time() - days * 86400,))
        return cur.rowcount


def _safe(fn):
    try:
        return fn()
    except (psutil.Error, OSError):
        return None
