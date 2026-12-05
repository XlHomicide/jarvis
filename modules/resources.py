"""Resource guard for modules: keeps installs and local AI models from exhausting RAM.

Background: on 2026-12-05 Kali froze hard after three pip installs (one pulling torch) ran concurrently on a
machine with 15 GiB RAM and *no swap*, whose system disk is a USB flash drive (live-USB persistence). Without swap
the kernel drops page cache instead of OOM-killing, then re-reads programs from a USB stick that is already
saturated by install writes, so the desktop locks up. The guard therefore:

  * runs heavy lifecycle jobs (install / update / model pull) one at a time – later ones wait in a queue;
  * runs install steps at low CPU and I/O priority (nice 15, ionice idle);
  * watches free memory while a step runs and kills the step if MemAvailable falls below a floor;
  * refuses to start a model-serving module when there is not enough free memory for it, naming the
    other heavy modules that are running so the user can stop one;
  * caps each module service with a systemd MemoryMax so a runaway model is killed, not the desktop;
  * waits for disk I/O pressure (Linux PSI) spikes and large unwritten-data backlogs to settle before starting a
    heavy job or install step;
  * the one-at-a-time rule is system-wide (file lock), so separate processes cannot overlap heavy jobs.
"""
from __future__ import annotations

import shutil
import subprocess
import threading
import time
from pathlib import Path

# Memory that must stay available for the desktop, browser and JARVIS core while modules work.
FLOOR_MB = 1200
# Only one heavy job at a time (pip installs, model downloads/pulls, image pulls).
HEAVY_ACTIONS = {"install", "update", "pull"}
# Linux PSI "full" I/O stall: share of time in which *all* tasks were stalled on I/O. Heavy work waits while the
# last-10-s value exceeds both IO_FULL_MAX and the machine's own 5-minute baseline + IO_SPIKE. (A USB system disk
# can sit at a chronic ~50% baseline; a fixed threshold would then block every install for no benefit.)
IO_FULL_MAX = 25.0
IO_SPIKE = 15.0
IO_WAIT_MAX_S = 600
# Unwritten data queued for the disk. Above this, wait before starting more heavy writes (a USB stick drains a
# backlog of ~2 GB only very slowly, stalling every program that touches the disk meanwhile).
DIRTY_MAX_MB = 800


class HeavySlot:
    """One heavy job at a time *system-wide*: a thread lock plus an flock on a shared lock file, so the JARVIS core,
    install scripts and any other process using this module are serialized with each other."""

    def __init__(self, path: Path):
        self.path = path
        self._thread = threading.Lock()
        self._fh = None

    def acquire(self, blocking: bool = True) -> bool:
        import fcntl
        if not self._thread.acquire(blocking):
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a")
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            fh.close()
            self._thread.release()
            return False
        self._fh = fh
        return True

    def release(self) -> None:
        import fcntl
        if self._fh:
            fcntl.flock(self._fh, fcntl.LOCK_UN)
            self._fh.close()
            self._fh = None
        self._thread.release()

    def held(self) -> bool:
        """Is a heavy job running anywhere (this or another process)?"""
        import fcntl
        if self._fh:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a") as fh:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(fh, fcntl.LOCK_UN)
                return False
            except BlockingIOError:
                return True

    @property
    def _value(self) -> int:  # Semaphore-compatible: 1 = free, 0 = taken
        return 0 if self.held() else 1


def _lock_path() -> Path:
    from core.config import settings
    return settings.data_dir / "modules" / ".heavy-job.lock"


heavy_slot = HeavySlot(_lock_path())


def meminfo() -> dict[str, int]:
    out = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":", 1)
            out[k] = int(v.split()[0]) // 1024  # MiB
    return out


def mem_available_mb() -> int:
    return meminfo().get("MemAvailable", 0)


def pressure(kind: str) -> dict:
    """Linux pressure-stall info for cpu|memory|io: {"some": avg10, "full": avg10} in percent (0 if unavailable)."""
    out = {"some": 0.0, "full": 0.0, "full300": 0.0}
    try:
        for line in open(f"/proc/pressure/{kind}"):
            parts = line.split()
            out[parts[0]] = float(parts[1].split("=")[1])
            if parts[0] == "full":
                out["full300"] = float(parts[3].split("=")[1])
    except (OSError, IndexError, ValueError):
        pass
    return out


def dirty_mb() -> int:
    """Data written by programs but not yet on disk (MiB)."""
    m = meminfo()
    return m.get("Dirty", 0) + m.get("Writeback", 0)


def io_saturated(limit: float = IO_FULL_MAX) -> tuple[bool, dict]:
    """Is the disk busy: a stall *spike* (above both ``limit`` and its own 5-minute baseline + IO_SPIKE), or a write
    backlog over DIRTY_MAX_MB still waiting to reach the disk?"""
    p = pressure("io")
    p["dirty_mb"] = dirty_mb()
    return p["full"] > max(limit, p.get("full300", 0.0) + IO_SPIKE) or p["dirty_mb"] > DIRTY_MAX_MB, p


def wait_for_io(progress=None, limit: float = IO_FULL_MAX, max_wait: int = IO_WAIT_MAX_S) -> float:
    """Block while disk I/O pressure is spiking (see io_saturated), at most ``max_wait`` s. Returns seconds waited."""
    t0 = time.time()
    told = False
    while time.time() - t0 < max_wait:
        busy, p = io_saturated(limit)
        if not busy:
            break
        if progress and not told:
            progress(f"Waiting: disk is busy (I/O stall {p['full']:.0f}%, baseline {p.get('full300', 0):.0f}%, "
                     f"{p.get('dirty_mb', 0)} MiB not yet written); continuing when it settles.")
            told = True
        time.sleep(5)
    return time.time() - t0


def swap_total_mb() -> int:
    return meminfo().get("SwapTotal", 0)


def snapshot() -> dict:
    m = meminfo()
    return {"mem_total_mb": m.get("MemTotal"), "mem_available_mb": m.get("MemAvailable"),
            "swap_total_mb": m.get("SwapTotal"), "swap_free_mb": m.get("SwapFree"), "floor_mb": FLOOR_MB,
            "pressure": {k: pressure(k) for k in ("cpu", "memory", "io")}, "io_full_max": IO_FULL_MAX,
            "dirty_mb": dirty_mb(), "dirty_max_mb": DIRTY_MAX_MB, "heavy_job_running": heavy_slot.held()}


def low_priority(argv: list[str]) -> list[str]:
    """Prefix a command so it yields CPU and disk to the desktop."""
    pre = ["nice", "-n", "15"]
    if shutil.which("ionice"):
        pre += ["ionice", "-c", "3"]
    return pre + argv


class MemoryWatchdog:
    """Kill ``proc`` if available memory drops below ``floor_mb`` while it runs."""

    def __init__(self, proc: subprocess.Popen, floor_mb: int = FLOOR_MB, interval: float = 1.0):
        self.proc, self.floor, self.interval = proc, floor_mb, interval
        self.tripped: int | None = None
        self._t = threading.Thread(target=self._run, daemon=True)

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        return False

    def _run(self) -> None:
        while self.proc.poll() is None:
            avail = mem_available_mb()
            if avail < self.floor:
                self.tripped = avail
                try:
                    self.proc.kill()
                except ProcessLookupError:
                    pass
                return
            time.sleep(self.interval)


def check_can_load(name: str, need_mb: int, running_heavy: list[str]) -> tuple[bool, str]:
    """May a module that needs ``need_mb`` of RAM start now?"""
    avail = mem_available_mb()
    if avail - need_mb >= FLOOR_MB:
        return True, f"{avail} MiB available"
    others = f" Running heavy modules: {', '.join(running_heavy)} – stop one first." if running_heavy else ""
    return False, (f"Not enough free memory to start {name}: needs ~{need_mb} MiB plus a {FLOOR_MB} MiB safety "
                   f"floor, {avail} MiB available (swap: {swap_total_mb()} MiB).{others}")
