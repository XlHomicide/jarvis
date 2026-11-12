"""System monitoring and service-control tools."""

from __future__ import annotations

import os
import time
from datetime import datetime
from typing import Any, Literal

import psutil

from jarvis.ai.tools import RiskAssessment, ToolContext, ToolResult, tool
from jarvis.security.command_policy import Risk
from jarvis.services.files import human
from jarvis.services.terminal import run_exec


def _gb(n: float) -> str:
    return human(n)


@tool("get_time", "Current local date, time and timezone.", "system")
async def get_time(ctx: ToolContext) -> ToolResult:
    now = datetime.now().astimezone()
    return ToolResult(True, now.strftime("%A %d %B %Y, %H:%M"), {"iso": now.isoformat(), "tz": str(now.tzinfo)})


@tool("system_status", "Live CPU, memory, swap, disks, network, temperature, battery and uptime.", "system")
async def system_status(ctx: ToolContext) -> ToolResult:
    s = ctx.app.monitor.snapshot()
    disks = [f"{d['mount']}: {_gb(d['free'])} free of {_gb(d['total'])} ({d['percent']}% used)" for d in s["disks"]]
    summary = (f"CPU {s['cpu']['percent']}%, RAM {s['memory']['percent']}% ({_gb(s['memory']['available'])} available), "
               f"{'; '.join(disks[:3])}")
    return ToolResult(True, summary, {
        "cpu": s["cpu"], "memory": {**s["memory"], "available_h": _gb(s["memory"]["available"]), "total_h": _gb(s["memory"]["total"])},
        "swap": s["swap"], "disks": [{**d, "free_h": _gb(d["free"]), "total_h": _gb(d["total"])} for d in s["disks"]],
        "network": s["network"], "battery": s["battery"], "uptime_h": round(s["uptime_s"] / 3600, 1), "processes": s["processes"]},
        verified=True)


@tool("disk_usage", "Disk space on every mounted filesystem, including USB drives and Kali persistence.", "system")
async def disk_usage(ctx: ToolContext) -> ToolResult:
    disks = ctx.app.monitor.disks()
    pers = ctx.app.monitor.persistence_info()
    rows = [{"mount": d["mount"], "device": d["device"], "fstype": d["fstype"], "total": _gb(d["total"]),
             "used": _gb(d["used"]), "free": _gb(d["free"]), "percent_used": d["percent"], "removable": d["removable"]}
            for d in disks]
    root = next((d for d in disks if d["mount"] == "/"), disks[0] if disks else None)
    summary = f"{_gb(root['free'])} free on {root['mount']} ({root['percent']}% of {_gb(root['total'])} used)" if root else "no disks found"
    return ToolResult(True, summary, {"filesystems": rows, "persistence": pers}, verified=True)


@tool("top_processes", "Processes using the most memory or CPU.", "system",
      params={"sort_by": "memory or cpu", "limit": "how many processes"})
async def top_processes(ctx: ToolContext, sort_by: Literal["memory", "cpu"] = "memory", limit: int = 10) -> ToolResult:
    rows = await ctx.app.monitor.top_processes(sort_by, max(1, min(limit, 50)))
    for r in rows:
        r["rss_h"] = _gb(r["rss"])
    top = ", ".join(f"{r['name']} ({r['rss_h'] if sort_by == 'memory' else str(r['cpu']) + '%'})" for r in rows[:5])
    return ToolResult(True, f"Top by {sort_by}: {top}", rows, verified=True)


@tool("process_info", "Details about one process (command line, cwd, memory, children).", "system")
async def process_info(ctx: ToolContext, pid: int) -> ToolResult:
    try:
        return ToolResult(True, data=ctx.app.monitor.process_info(pid))
    except psutil.NoSuchProcess:
        return ToolResult.fail(f"No process with pid {pid}")


def _kill_risk(ctx: ToolContext, args: dict[str, Any]) -> RiskAssessment:
    pid = int(args.get("pid", 0))
    if pid in (0, 1) or pid == os.getpid():
        return RiskAssessment(Risk.BLOCKED, ["refusing to kill init or JARVIS itself"])
    try:
        p = psutil.Process(pid)
        name, user = p.name(), p.username()
    except psutil.Error:
        return RiskAssessment(Risk.MEDIUM, ["process not found"], f"terminate pid {pid}")
    me = psutil.Process().username()
    if user != me:
        return RiskAssessment(Risk.HIGH, [f"process belongs to {user} (requires privileges)"], f"terminate {name} (pid {pid}, user {user})")
    return RiskAssessment(Risk.MEDIUM, ["terminates a process"], f"terminate {name} (pid {pid})")


@tool("kill_process", "Terminate a process by PID (SIGTERM, or SIGKILL with force).", "system", Risk.MEDIUM, risk_fn=_kill_risk)
async def kill_process(ctx: ToolContext, pid: int, force: bool = False) -> ToolResult:
    try:
        p = psutil.Process(pid)
        name = p.name()
        p.kill() if force else p.terminate()
        try:
            p.wait(timeout=6)
        except psutil.TimeoutExpired:
            if not force:
                return ToolResult(False, error=f"{name} (pid {pid}) did not exit after SIGTERM; retry with force=true", verified=False)
        alive = psutil.pid_exists(pid) and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
        return ToolResult(not alive, f"{name} (pid {pid}) terminated" if not alive else f"{name} still running", verified=not alive)
    except psutil.NoSuchProcess:
        return ToolResult(True, f"pid {pid} is not running", verified=True)
    except psutil.AccessDenied:
        return ToolResult.fail(f"Access denied terminating pid {pid} (owned by another user)")


@tool("diagnose_slowness", "Analyse why the laptop is slow: CPU, memory, swap, disk, I/O wait, temperature.", "system", timeout=60)
async def diagnose_slowness(ctx: ToolContext) -> ToolResult:
    d = await ctx.app.monitor.diagnose_slowness()
    summary = " ".join(f["detail"] for f in d["findings"][:4])
    return ToolResult(True, summary, d, verified=True)


@tool("list_services", "List systemd services (system or user scope), optionally filtered by state (running, failed, inactive).", "system")
async def list_services(ctx: ToolContext, scope: Literal["system", "user"] = "system", state: str = "") -> ToolResult:
    rows = await ctx.app.monitor.list_services(user=scope == "user", state=state)
    if not rows and state == "":
        failed = await ctx.app.monitor.systemd_failed()
        if not failed.get("available"):
            return ToolResult.fail("systemd is not available here: " + str(failed.get("system_error") or failed.get("error")))
    return ToolResult(True, f"{len(rows)} {scope} services" + (f" in state {state}" if state else ""), rows[:200])


@tool("failed_services", "List failed systemd units (system and user).", "system")
async def failed_services(ctx: ToolContext) -> ToolResult:
    res = await ctx.app.monitor.systemd_failed()
    if not res.get("available"):
        return ToolResult.fail("systemd unavailable: " + str(res.get("system_error") or res.get("error")))
    n = len(res["system"]) + len(res["user"])
    return ToolResult(True, f"{n} failed units" if n else "No failed systemd units.", res, verified=True)


@tool("service_status", "Detailed status of a systemd unit.", "system")
async def service_status(ctx: ToolContext, unit: str, user: bool = False) -> ToolResult:
    st = await ctx.app.monitor.service_status(unit, user=user)
    if not st.get("available"):
        return ToolResult.fail(st.get("error", "unavailable"), st)
    return ToolResult(True, f"{unit}: {st['active']} ({st['sub']})", st, verified=True)


def _svc_risk(ctx: ToolContext, args: dict[str, Any]) -> RiskAssessment:
    action = args.get("action", "")
    user = args.get("user", False)
    unit = args.get("unit", "")
    if action in ("enable", "disable", "mask", "unmask"):
        return RiskAssessment(Risk.HIGH, [f"{action} changes startup configuration"], f"systemctl {action} {unit}")
    if not user:
        return RiskAssessment(Risk.HIGH, ["system service control requires root privileges"], f"sudo systemctl {action} {unit}")
    return RiskAssessment(Risk.MEDIUM, [f"{action} a user service"], f"systemctl --user {action} {unit}")


@tool("control_service", "Start, stop, restart, reload, enable or disable a systemd unit, then verify its state.", "system",
      Risk.MEDIUM, risk_fn=_svc_risk, timeout=90)
async def control_service(ctx: ToolContext, unit: str, action: Literal["start", "stop", "restart", "reload", "enable", "disable"],
                          user: bool = False) -> ToolResult:
    argv = ["systemctl"] + (["--user"] if user else []) + [action, unit]
    if not user:
        argv = ["sudo", "-n"] + argv
    rc, out, err = await run_exec(argv, timeout=80)
    if rc != 0:
        msg = (err or out).strip()
        if "password is required" in msg:
            msg = ("Root privileges are needed and sudo requires a password. I can open a terminal with the command so you can "
                   f"enter it: sudo systemctl {action} {unit}")
        return ToolResult.fail(msg[:600])
    st = await ctx.app.monitor.service_status(unit, user=user)
    want = {"start": "active", "restart": "active", "reload": "active", "stop": "inactive"}.get(action)
    ok = want is None or st.get("active") == want or (want == "inactive" and st.get("active") in ("inactive", "failed"))
    return ToolResult(ok, f"{unit} is now {st.get('active')} ({st.get('sub')})", st, verified=ok,
                      error="" if ok else f"expected {want} but unit is {st.get('active')}")


@tool("docker_status", "List Docker containers and whether they are running.", "system")
async def docker_status(ctx: ToolContext) -> ToolResult:
    d = await ctx.app.monitor.docker()
    if not d["available"]:
        return ToolResult.fail(d["error"], d)
    return ToolResult(True, f"{d['running']} of {d['total']} containers running", d, verified=True)


def _docker_risk(ctx: ToolContext, args: dict[str, Any]) -> RiskAssessment:
    a = args.get("action")
    if a == "remove":
        return RiskAssessment(Risk.HIGH, ["deletes a container"], f"docker rm {args.get('container')}")
    return RiskAssessment(Risk.MEDIUM, [f"{a} a container"], f"docker {a} {args.get('container')}")


@tool("docker_control", "Start, stop, restart or remove a Docker container, or fetch its recent logs.", "system", Risk.MEDIUM,
      risk_fn=_docker_risk, timeout=120)
async def docker_control(ctx: ToolContext, container: str, action: Literal["start", "stop", "restart", "logs", "remove"]) -> ToolResult:
    if action == "logs":
        rc, out, err = await run_exec(["docker", "logs", "--tail", "120", container], timeout=20)
        return ToolResult(rc == 0, data=(out + err)[-12000:], error="" if rc == 0 else err[:300])
    argv = ["docker", "rm" if action == "remove" else action, container]
    rc, out, err = await run_exec(argv, timeout=100)
    if rc != 0:
        return ToolResult.fail((err or out).strip()[:500])
    rc, state, _ = await run_exec(["docker", "inspect", "-f", "{{.State.Status}}", container], timeout=10)
    state = state.strip() if rc == 0 else ("removed" if action == "remove" else "unknown")
    want = {"start": "running", "restart": "running", "stop": "exited", "remove": "removed"}[action]
    return ToolResult(state == want, f"{container} is {state}", {"state": state}, verified=state == want)


@tool("usb_storage", "Removable/USB drives with capacity and usage, plus Kali live-persistence status.", "system")
async def usb_storage(ctx: ToolContext) -> ToolResult:
    d = await ctx.app.monitor.usb_storage()
    for dev in d["devices"]:
        dev["size_h"] = _gb(dev.get("size", 0))
        if "free" in dev:
            dev["free_h"] = _gb(dev["free"])
    n = len(d["devices"])
    return ToolResult(True, f"{n} removable device(s)" + (" — persistence active" if d["persistence"].get("persistence") else ""), d,
                      verified=True)


@tool("disk_health", "Disk health (SMART where accessible).", "system", timeout=60)
async def disk_health(ctx: ToolContext) -> ToolResult:
    return ToolResult(True, data=await ctx.app.monitor.disk_health())


@tool("network_status", "Network interfaces, addresses, throughput and listening ports.", "system")
async def network_status(ctx: ToolContext) -> ToolResult:
    snap = ctx.app.monitor.snapshot()
    return ToolResult(True, f"rx {human(snap['network']['rx_bps'])}/s, tx {human(snap['network']['tx_bps'])}/s",
                      {"interfaces": await ctx.app.monitor.network_interfaces(),
                       "listening": await ctx.app.monitor.listening_ports(), "rates": snap["network"]})


@tool("storage_growth", "How fast a filesystem is filling up, from recorded history.", "system")
async def storage_growth(ctx: ToolContext, mount: str = "/") -> ToolResult:
    g = ctx.app.monitor.storage_growth(mount)
    if g.get("growth_bytes_per_day") is not None:
        g["growth_per_day_h"] = human(g["growth_bytes_per_day"])
    g.pop("series", None)
    return ToolResult(True, data=g)


@tool("system_report", "Consolidated health report: disks, memory, failed services, Docker, bots and projects.", "system", timeout=180)
async def system_report(ctx: ToolContext) -> ToolResult:
    app = ctx.app
    snap = app.monitor.snapshot()
    report: dict[str, Any] = {"generated": time.strftime("%Y-%m-%d %H:%M"),
                              "cpu_percent": snap["cpu"]["percent"], "memory_percent": snap["memory"]["percent"],
                              "disks": [{"mount": d["mount"], "free": human(d["free"]), "percent_used": d["percent"]} for d in snap["disks"]]}
    report["failed_services"] = await app.monitor.systemd_failed()
    report["docker"] = await app.monitor.docker()
    report["bots"] = [{"name": b["name"], "state": b["state"], "mode": b.get("mode")} for b in await app.bots.status_all()]
    projects = []
    for p in app.projects.list():
        entry: dict[str, Any] = {"name": p["name"], "path": p["path"], "exists": p["exists"], "kind": p.get("kind")}
        if p["exists"]:
            syn = await app.projects.syntax_check(p["path"])
            entry["syntax_errors"] = syn["errors"][:5]
            entry["healthy"] = syn["ok"]
        projects.append(entry)
    report["projects"] = projects
    issues = []
    for d in snap["disks"]:
        if d["percent"] > 90:
            issues.append(f"{d['mount']} is {d['percent']}% full")
    for b in report["bots"]:
        if b["state"] not in ("online",):
            issues.append(f"bot {b['name']} is {b['state']}")
    for p in projects:
        if p.get("syntax_errors"):
            issues.append(f"project {p['name']} has syntax errors")
        if not p["exists"]:
            issues.append(f"project {p['name']} directory is missing")
    fs = report["failed_services"]
    if fs.get("available"):
        issues += [f"service {u['unit']} failed" for u in fs.get("system", []) + fs.get("user", [])]
    report["issues"] = issues
    return ToolResult(True, f"{len(issues)} issue(s) found" if issues else "No issues detected.", report, verified=True)
