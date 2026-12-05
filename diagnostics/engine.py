"""Diagnostic engine.

Each check returns: status (ok|warning|error|info), a plain-English explanation,
recommendations, and optionally a ``fix`` – a named, approval-gated action. After
a fix is applied the check is re-run and the new result returned.
"""
from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

import psutil

from core.computer_control import system
from core.config import ROOT_DIR, settings
from database.db import db, now

CheckFn = Callable[[], dict]
CHECKS: dict[str, tuple[str, CheckFn]] = {}
FIXES: dict[str, tuple[str, list[str] | Callable[[], str], str]] = {}  # name -> (description, argv|fn, check)


def check(key: str, title: str):
    def deco(fn: CheckFn) -> CheckFn:
        CHECKS[key] = (title, fn)
        return fn
    return deco


def fix(name: str, description: str, action, recheck: str):
    FIXES[name] = (description, action, recheck)


def _r(status: str, summary: str, details=None, recommendations=None, fixes=None) -> dict:
    return {"status": status, "summary": summary, "details": details or {}, "recommendations": recommendations or [],
            "fixes": fixes or []}


@check("cpu", "CPU")
def _cpu():
    pct = psutil.cpu_percent(interval=0.5)
    load = psutil.getloadavg()
    n = psutil.cpu_count() or 1
    top = system.processes("cpu", 5)
    st = "ok" if load[0] < n * 1.5 else "warning"
    summ = f"{pct:.0f}% busy, load {load[0]:.1f} on {n} cores"
    recs = []
    if st == "warning":
        iow = getattr(psutil.cpu_times_percent(interval=0.3), "iowait", 0)
        summ += f" (iowait {iow:.0f}%)"
        recs.append("High load with low CPU usage usually means processes are waiting on disk I/O (slow or full disk)."
                    if iow > 20 or pct < 50 else "Close heavy processes listed in details.")
    return _r(st, summ, {"load": load, "top": top}, recs)


@check("memory", "Memory")
def _mem():
    vm, sw = psutil.virtual_memory(), psutil.swap_memory()
    st = "ok" if vm.percent < 85 else ("warning" if vm.percent < 95 else "error")
    recs = ["Close memory-heavy apps (browsers, Discord, Spotify)."] if st != "ok" else []
    if sw.total == 0 and vm.percent > 80:
        recs.append("No swap configured; consider a swap file to avoid out-of-memory kills.")
    return _r(st, f"{vm.percent:.0f}% used ({vm.available / 2**30:.1f} GB available)",
              {"top": system.processes("mem", 5), "swap_percent": sw.percent}, recs)


@check("storage", "Storage")
def _disk():
    du = psutil.disk_usage("/")
    st = "ok" if du.percent < 85 else ("warning" if du.percent < 95 else "error")
    recs = ["Run the File Agent cleanup recommendations to recover space."] if st != "ok" else []
    fixes = ["clean_user_caches"] if st != "ok" else []
    return _r(st, f"{du.percent:.0f}% used, {du.free / 2**30:.1f} GB free", {"total": du.total}, recs, fixes)


@check("disk_health", "Disk health (SMART)")
def _smart():
    if not shutil.which("smartctl"):
        return _r("info", "smartctl not installed", recommendations=["sudo apt install smartmontools"])
    results = {}
    for dev in ("/dev/sda", "/dev/nvme0n1"):
        if Path(dev).exists():
            rc, out, err = system.run_argv(["sudo", "-n", "smartctl", "-H", dev], timeout=20)
            if rc == 1 or "password" in err:
                results[dev] = "needs sudo"
            else:
                results[dev] = "PASSED" if "PASSED" in out or "OK" in out else (out.strip().splitlines() or ["unknown"])[-1]
    bad = [d for d, v in results.items() if v not in ("PASSED", "needs sudo")]
    return _r("warning" if bad else "ok" if results else "info",
              ", ".join(f"{d}: {v}" for d, v in results.items()) or "No disks found", results,
              ["Back up data on failing disks immediately."] if bad else [])


@check("network", "Network & internet")
def _net():
    details = {}
    try:
        socket.create_connection(("1.1.1.1", 443), timeout=4).close()
        details["internet"] = True
    except OSError:
        details["internet"] = False
    try:
        socket.getaddrinfo("api.openai.com", 443)
        details["dns"] = True
    except OSError:
        details["dns"] = False
    addrs = {k: [a.address for a in v if a.family == socket.AF_INET] for k, v in psutil.net_if_addrs().items()}
    details["interfaces"] = {k: v for k, v in addrs.items() if v and k != "lo"}
    if not details["internet"]:
        return _r("error", "No internet connectivity", details, ["Check Wi-Fi/Ethernet: nmcli device status"],
                  ["restart_networkmanager"])
    if not details["dns"]:
        return _r("error", "Internet reachable but DNS failing", details, ["Check /etc/resolv.conf"],
                  ["restart_networkmanager"])
    return _r("ok", "Online, DNS working", details)


@check("services", "Failed services")
def _services():
    failed = system.failed_services()
    if failed:
        return _r("warning", f"{len(failed)} failed: {', '.join(failed)}", {"failed": failed},
                  [f"Inspect with: journalctl -u {failed[0]} -n 50"])
    return _r("ok", "No failed system services")


@check("jarvis_service", "JARVIS background service")
def _jarvis():
    st = system.service_status("jarvis-core.service", user=True)
    state = st.get("ActiveState", "unknown")
    if state == "active":
        return _r("ok", "Running under systemd (user service)", st)
    return _r("warning", f"Service state: {state}. JARVIS is running manually, not under systemd.", st,
              ["Run scripts/install.sh to install the systemd service."])


@check("docker", "Docker")
def _docker():
    if not shutil.which("docker"):
        return _r("info", "Docker not installed")
    ov = system.docker_overview()
    if not ov.get("available"):
        rc, out, _ = system.run_argv(["systemctl", "is-active", "docker"])
        if out.strip() != "active":
            return _r("error", "Docker daemon is not running", {"state": out.strip()}, ["sudo systemctl start docker"],
                      ["start_docker"])
        return _r("warning", "Docker running but not accessible to your user",
                  recommendations=["sudo usermod -aG docker $USER, then log out and back in"], fixes=["docker_group"])
    cs = ov["containers"]
    exited = [c["Names"] for c in cs if c.get("State") == "exited" and not c.get("Status", "").startswith("Exited (0)")]
    st = "warning" if exited else "ok"
    return _r(st, f"{len(cs)} containers ({sum(c.get('State') == 'running' for c in cs)} running), "
                  f"{len(ov['images'])} images, {len(ov['volumes'])} volumes" + (" (via sudo)" if ov["via_sudo"] else ""),
              {"containers": cs, "disk": ov["disk"]},
              [f"Containers exited with errors: {', '.join(exited)}. Check docker logs."] if exited else [])


@check("python", "Python environment")
def _python():
    venv = ROOT_DIR / ".venv"
    details = {"python": sys.version.split()[0], "executable": sys.executable, "venv": venv.exists()}
    rc, out, err = system.run_argv([str(venv / "bin/python") if venv.exists() else "python3", "-m", "pip", "check"], timeout=60)
    details["pip_check"] = (out or err).strip()[:2000]
    st = "ok" if rc == 0 else "warning"
    return _r(st, f"Python {details['python']}; dependencies " + ("consistent" if rc == 0 else "have conflicts"),
              details, ["Run scripts/update.sh to reinstall dependencies"] if rc else [],
              ["reinstall_dependencies"] if rc else [])


@check("dependencies", "System dependencies")
def _deps():
    wanted = {"git": "git", "node": "nodejs", "npm": "npm", "notify-send": "libnotify-bin", "mpv": "mpv",
              "xdotool": "xdotool", "pdftotext": "poppler-utils", "tailscale": "tailscale", "ffmpeg": "ffmpeg"}
    missing = {b: p for b, p in wanted.items() if not shutil.which(b)}
    return _r("warning" if missing else "ok", "All present" if not missing else f"Missing: {', '.join(missing)}",
              {"missing": missing}, [f"sudo apt install {' '.join(sorted(set(missing.values())))}"] if missing else [])


@check("logs", "Application logs & crashes")
def _logs():
    rc, out, _ = system.run_argv(["journalctl", "--user", "-u", "jarvis-core.service", "-p", "err", "--since", "-24h",
                                  "--no-pager", "-o", "cat"], timeout=30)
    errs = [l for l in out.splitlines() if l.strip()][-20:]
    rc2, out2, _ = system.run_argv(["journalctl", "-p", "crit", "--since", "-24h", "--no-pager", "-o", "short", "-q"],
                                   timeout=30)
    crit = [l for l in out2.splitlines() if l.strip()][-20:]
    cores = list(Path("/var/lib/systemd/coredump").glob("*")) if Path("/var/lib/systemd/coredump").exists() else []
    st = "warning" if errs or crit or cores else "ok"
    return _r(st, f"{len(errs)} JARVIS errors, {len(crit)} critical system messages, {len(cores)} core dumps (24h)",
              {"jarvis_errors": errs, "critical": crit, "coredumps": [c.name for c in cores[-10:]]})


@check("database", "JARVIS database")
def _db():
    ok = db.integrity_ok()
    size = settings.db_path.stat().st_size if settings.db_path.exists() else 0
    return _r("ok" if ok else "error", f"Integrity {'OK' if ok else 'FAILED'}, {size / 2**20:.1f} MB, schema v{db.schema_version()}",
              recommendations=[] if ok else ["Restore the latest backup from Updates → Backups"])


@check("integrations", "Integrations")
def _integrations():
    from security.secrets import secret_store
    cfg = secret_store.configured()
    missing = [k for k in ("openai_api_key", "fish_api_key", "fish_voice_id", "twilio_account_sid") if not cfg.get(k)]
    return _r("warning" if "openai_api_key" in missing else ("info" if missing else "ok"),
              "All core integrations configured" if not missing else f"Not configured: {', '.join(missing)}", cfg,
              ["Add keys in Settings → API keys"] if missing else [])


# ---------------------------------------------------------------- fixes
def _clean_caches() -> str:
    freed = 0
    for args in (["pip", "cache", "purge"],):
        rc, out, err = system.run_argv([str(ROOT_DIR / ".venv/bin/python"), "-m", *args], timeout=300)
    for p in (Path.home() / ".cache/thumbnails", Path.home() / ".cache/mesa_shader_cache"):
        if p.exists():
            from core.computer_control.files import dir_size
            freed += dir_size(p, 10)
            shutil.rmtree(p, ignore_errors=True)
    rc, out, err = system.run_argv(["npm", "cache", "clean", "--force"], timeout=300)
    return f"Cleared pip/npm/thumbnail/shader caches (~{freed / 2**20:.0f} MB measured plus package caches)"


fix("clean_user_caches", "Clear regenerable user caches (pip, npm, thumbnails, shader cache)", _clean_caches, "storage")
fix("restart_networkmanager", "Restart NetworkManager (sudo)", ["sudo", "-n", "systemctl", "restart", "NetworkManager"], "network")
fix("start_docker", "Start the Docker daemon (sudo)", ["sudo", "-n", "systemctl", "start", "docker"], "docker")
fix("docker_group", "Add your user to the docker group (sudo; re-login required)",
    ["sudo", "-n", "usermod", "-aG", "docker", __import__("getpass").getuser()], "docker")
fix("reinstall_dependencies", "Reinstall JARVIS Python dependencies",
    [str(ROOT_DIR / ".venv/bin/python"), "-m", "pip", "install", "-r", str(ROOT_DIR / "requirements.txt")], "python")


def run(keys: list[str] | None = None) -> dict:
    results = {}
    for key, (title, fn) in CHECKS.items():
        if keys and key not in keys:
            continue
        t0 = time.time()
        try:
            res = fn()
        except Exception as exc:
            res = _r("error", f"Check crashed: {type(exc).__name__}: {exc}")
        res["title"] = title
        res["ms"] = int((time.time() - t0) * 1000)
        res["fixes"] = [{"name": f, "description": FIXES[f][0]} for f in res["fixes"] if f in FIXES]
        results[key] = res
    if not keys:
        db.insert("diagnostics_runs", results=json.dumps(results, default=str), created_at=now())
    counts = {s: sum(r["status"] == s for r in results.values()) for s in ("ok", "warning", "error", "info")}
    return {"results": results, "counts": counts, "ts": time.time()}


def apply_fix(name: str) -> dict:
    if name not in FIXES:
        raise KeyError(f"Unknown fix '{name}'")
    desc, action, recheck = FIXES[name]
    if callable(action):
        output = action()
        ok = True
    else:
        rc, out, err = system.run_argv(action, timeout=900)
        ok = rc == 0
        output = (out + err)[-3000:] or f"exit {rc}"
        if not ok and "password" in err.lower():
            output += "\nThis fix needs sudo. Run it in a terminal or allow passwordless sudo for this command."
    after = run([recheck])["results"].get(recheck)
    return {"fix": name, "description": desc, "ok": ok, "output": output, "recheck": after}


def last_run() -> dict | None:
    row = db.one("SELECT * FROM diagnostics_runs ORDER BY id DESC LIMIT 1")
    if row:
        row["results"] = json.loads(row["results"])
    return row
