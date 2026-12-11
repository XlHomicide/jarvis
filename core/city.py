"""JARVIS City: a single snapshot of the REAL state of every agent, module and service, for the city view.

Nothing here is invented. Agent activity comes from the registry's live in-flight tool calls and the agent_runs history; module
state from the module manager's health cache and install/update jobs; services from the terminal manager, download manager, VPN /
Tor status, trading database, Discord bot processes, the RTM app's process check and the system. Where a figure is not measurable
(e.g. CPU per agent – agents are tool bundles inside one process) the field is None, never a made-up number."""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import psutil

from core.config import settings
from database.db import db

RECENT_S = 20            # an agent counts as "working" for this long after its last tool call
CACHE_S = 2.0
_cache: tuple[float, dict] | None = None
_lock = threading.Lock()
_procs: dict[int, psutil.Process] = {}
_res_cache: dict[str, tuple[float, dict]] = {}


def _unit_resources(unit: str | None) -> dict | None:
    """Real CPU / memory of a module's systemd user service (main process + children), cached 8 s."""
    if not unit:
        return None
    hit = _res_cache.get(unit)
    if hit and time.time() - hit[0] < 8:
        return hit[1]
    res = None
    try:
        p = subprocess.run(["systemctl", "--user", "show", unit, "-p", "MainPID", "--value"], capture_output=True, text=True, timeout=5)
        pid = int(p.stdout.strip() or 0)
        if pid:
            proc = _procs.setdefault(pid, psutil.Process(pid))
            kids = proc.children(recursive=True)
            cpu = proc.cpu_percent(interval=None) + sum(k.cpu_percent(interval=None) for k in kids)
            rss = proc.memory_info().rss + sum(k.memory_info().rss for k in kids if k.is_running())
            res = {"cpu_percent": round(cpu, 1), "rss_mb": round(rss / 2**20, 1), "pid": pid}
    except (ValueError, psutil.Error, subprocess.SubprocessError, OSError):
        res = None
    _res_cache[unit] = (time.time(), res)
    return res


def _agent_stats() -> dict[str, dict]:
    since = time.time() - 86400
    rows = db.query("SELECT agent, COUNT(*) AS runs, SUM(status='ok') AS ok, SUM(status='error') AS err, MAX(created_at) AS last, "
                    "AVG(duration_ms) AS avg_ms FROM agent_runs WHERE created_at>? GROUP BY agent", (since,))
    out = {r["agent"]: dict(r) for r in rows}
    for agent in out:
        last = db.one("SELECT tool, status, duration_ms, created_at FROM agent_runs WHERE agent=? ORDER BY id DESC LIMIT 1", (agent,))
        out[agent]["last_tool"], out[agent]["last_status"] = (last["tool"], last["status"]) if last else (None, None)
    return out


def _last_error(agent: str) -> dict | None:
    r = db.one("SELECT action, result, created_at FROM operations WHERE agent=? AND status IN ('error','refused') ORDER BY id DESC LIMIT 1", (agent,))
    return dict(r) if r else None


def _snapshot() -> dict:
    import agents  # noqa: F401
    import modules  # noqa: F401
    from core import downloads, terminal
    from core.orchestration.registry import registry
    from modules.manager import manager
    now = time.time()
    B: list[dict] = []          # buildings
    E: list[dict] = []          # connections
    running = registry.running()
    paused = registry.paused_agents()
    module_agents = {m.agent for m in manager.modules.values()}

    def add(**kw):
        B.append({"detail": {}, "tools": [], "controls": [], **kw})

    def edge(a, b, active=False, label=""):
        E.append({"from": a, "to": b, "active": bool(active), "label": label})

    # ---- headquarters + infrastructure
    me = psutil.Process(os.getpid())
    from backend.services import kv
    add(id="hq", kind="hq", district="core", name="JARVIS Headquarters", purpose="The core: orchestrates agents, modules and every request.",
        status="active" if running else "idle", task=(f"{len(running)} tool call(s) running" if running else None), page="dashboard",
        detail={"uptime_s": int(now - me.create_time()), "tools": len(registry.tools), "agents": len(registry.agents), "modules": len(manager.modules)})
    db_path = Path(settings.db_path)
    add(id="database", kind="infra", district="infra", name="Database", purpose="SQLite: conversations, approvals, history, trading, settings.", status="active",
        task=None, page="settings", detail={"size_mb": round(db_path.stat().st_size / 2**20, 1) if db_path.exists() else None, "path": str(db_path)})
    du = shutil.disk_usage(settings.data_dir)
    add(id="storage", kind="infra", district="infra", name="Storage", purpose="Disk holding JARVIS data, downloads and modules.",
        status="warning" if du.free / du.total < 0.1 else "active", page="system", detail={"free_gb": round(du.free / 2**30, 1), "used_percent": round((du.used / du.total) * 100)})
    net = psutil.net_io_counters()
    add(id="network", kind="infra", district="infra", name="Network", purpose="Connections to AI services, market data and your devices.",
        status="active" if bus_clients() else "idle", page="system", detail={"sent_mb": round(net.bytes_sent / 2**20), "recv_mb": round(net.bytes_recv / 2**20), "live_clients": bus_clients()})
    add(id="backend", kind="infra", district="infra", name="Backend Services", purpose="The FastAPI core process, scheduler and event bus.", status="active", page="system",
        detail={"pid": me.pid, "rss_mb": round(me.memory_info().rss / 2**20), "threads": me.num_threads(), "cpu_percent": me.cpu_percent(interval=None)})
    for b in ("database", "storage", "network", "backend"):
        edge("hq", b, b == "backend")

    # ---- services
    sessions = [s for s in terminal.list_sessions() if s["alive"]]
    busy_term = [s for s in sessions if s.get("foreground") and s["foreground"] not in ("bash", "zsh", "sh", "fish")]
    add(id="terminal", kind="service", district="services", name="Terminal Operations Centre", purpose="Real shell sessions (yours and JARVIS's own).",
        status="active" if busy_term else "idle", task=(", ".join(f"{s['foreground']}" for s in busy_term) or None), page="terminal",
        detail={"sessions": len(sessions), "ai_sessions": sum(1 for s in sessions if s["owner"] == "ai")})
    dl = [d for d in downloads.recent(30) if d["status"] in ("queued", "downloading")]
    add(id="downloads", kind="service", district="services", name="Download Centre", purpose="Files being fetched, with live progress.",
        status="active" if dl else "idle", task=(f"{dl[0]['filename']} {int(100 * dl[0]['downloaded_bytes'] / dl[0]['total_bytes'])}%" if dl and dl[0].get("total_bytes") else (dl[0]["filename"] if dl else None)),
        page="downloads", detail={"active": len(dl), "speed_bps": sum(d.get("speed_bps") or 0 for d in dl)})
    try:
        from core import nordvpn, tor_manager
        n, t = nordvpn.status(), tor_manager.status()
        pv = "NordVPN" if n.get("connected") else "Tor" if t.get("connected") else None
        add(id="vpn", kind="service", district="services", name="VPN Operations Centre", purpose="NordVPN, Tor and other VPN profiles.",
            status="active" if pv else ("warning" if (t.get("running") and not t.get("connected")) else "idle"),
            task=(f"{pv} connected" if pv else "Tor bootstrapping" if t.get("running") else None), page="vpn",
            detail={"nordvpn": "connected" if n.get("connected") else ("not installed" if not n.get("installed") else "off"), "tor": "running" if t.get("running") else "off"})
    except Exception as exc:
        add(id="vpn", kind="service", district="services", name="VPN Operations Centre", purpose="NordVPN, Tor and other VPN profiles.", status="error", task=None, page="vpn", detail={"error": f"{type(exc).__name__}: {exc}"})
    try:
        from core import trading
        acct = trading.paper_account()
        orders = db.one("SELECT COUNT(*) AS n, MAX(at) AS last FROM paper_orders")
        add(id="trading", kind="service", district="services", name="Trading Centre", purpose="Paper trading (virtual money) and broker connections.",
            status="active" if orders["last"] and now - orders["last"] < 300 else "idle", page="trading",
            detail={"paper_cash": round(acct["cash"], 2), "paper_orders": orders["n"], "brokers_connected": sum(1 for b in trading.broker_status() if b["real_trading_enabled"])})
    except Exception as exc:
        add(id="trading", kind="service", district="services", name="Trading Centre", purpose="Paper trading and broker connections.", status="error", page="trading", detail={"error": str(exc)})
    try:
        from core import discord_bots
        bots = discord_bots.list_bots()
        run = [b for b in bots if b["running"]]
        add(id="discord", kind="service", district="services", name="Discord Bot Development Centre", purpose="Generated Discord bots: editor, dependencies, run/stop.",
            status="active" if run else "idle", task=(", ".join(b["name"] for b in run) or None), page="discord", detail={"bots": len(bots), "running": len(run)})
    except Exception as exc:
        add(id="discord", kind="service", district="services", name="Discord Bot Development Centre", purpose="Generated Discord bots.", status="error", page="discord", detail={"error": str(exc)})
    for sid in ("terminal", "downloads", "vpn", "trading", "discord"):
        b = next(x for x in B if x["id"] == sid)
        edge("hq", sid, b["status"] == "active")
    edge("downloads", "network", bool(dl), "transfers")
    edge("vpn", "network", next(x for x in B if x["id"] == "vpn")["status"] == "active", "tunnel")
    edge("trading", "network", next(x for x in B if x["id"] == "trading")["status"] == "active", "market data")
    edge("downloads", "storage", bool(dl), "writes")

    # ---- modules
    jobs_by_mod: dict[str, dict] = {}
    for j in list(manager.jobs.values()):
        cur = jobs_by_mod.get(j["module"])
        if not cur or j["started"] > cur["started"]:
            jobs_by_mod[j["module"]] = j
    for mid, m in manager.modules.items():
        h = manager._health.get(mid) or {}
        job = jobs_by_mod.get(mid)
        tools = [n for n, t in registry.tools.items() if t.agent == m.agent]
        busy_tools = [r for r in running if r["agent"] == m.agent]
        detail = {"version": h.get("version"), "kind": m.kind, "installed": h.get("installed"), "configured": h.get("configured"), "running": h.get("running"),
                  "service": m.service_unit, "status_detail": h.get("connected_detail") or h.get("installed_detail"), "resources": _unit_resources(m.service_unit)}
        status, task = "idle", None
        if getattr(m, "kind", "") == "desktop-app":
            try:
                a = m.app_state()
                status = {"running": "active", "starting": "active", "crashed": "error", "not_installed": "missing", "stopped": "idle"}.get(a["state"], "idle")
                task = f"{m.name} window open" if a["state"] == "running" else a.get("detail")
                detail.update(app_state=a["state"], window=a.get("window"))
            except Exception as exc:
                status, detail["error"] = "error", f"{type(exc).__name__}: {exc}"
        elif not m.enabled:
            status = "disabled"
        elif h.get("status") == "operational":
            status = "active" if (busy_tools or (job and job["status"] == "running")) else "idle"
        elif h.get("status") == "not_installed":
            status = "missing"
        elif h.get("status") in ("not_configured", "stopped"):
            status = "warning"
        elif h.get("status") in ("error", "unavailable"):
            status = "error"
        if m.enabled and busy_tools:
            task = busy_tools[0]["tool"].replace("_", " ")
        if job:
            line = (job["log"] or [""])[-1][:120] if job.get("log") else ""
            detail["job"] = {"id": job["id"], "action": job["action"], "status": job["status"], "last_line": line, "error": job.get("error"),
                             "started": job["started"], "finished": job.get("finished")}
            if job["status"] in ("running", "queued"):
                status = "updating" if job["action"] == "update" else "installing"
                task = f"{job['action']}: {line}" if line else job["action"]
            elif job["status"] == "error" and (now - job.get("finished", now)) < 3600:
                status, task = "error", f"{job['action']} failed: {(job.get('error') or '')[:100]}"
        is_rtm = mid in ("arise-rtm", "bo2-injector")
        add(id=f"module:{mid}", kind="module", district="services" if is_rtm else "modules", name=("RTM Operations Centre" if mid == "arise-rtm" else m.name), purpose=m.description[:140],
            status=status, task=task, page="sideapps" if is_rtm else "modules", module=mid, enabled=m.enabled, tools=tools[:30], detail=detail)
        edge("hq", f"module:{mid}", status in ("active", "installing", "updating"))
        if mid in ("kokoro", "whisper"):
            pass
    # voice centre = the voice modules as one service building
    kok = next((b for b in B if b["id"] == "module:kokoro"), None)
    wh = next((b for b in B if b["id"] == "module:whisper"), None)
    voice_status = "error" if "error" in (kok and kok["status"], wh and wh["status"]) else "active" if (kok and kok["status"] == "active") else (kok["status"] if kok else "missing")
    add(id="voice", kind="service", district="services", name="Voice Processing Centre", purpose="Speech synthesis (Kokoro) and recognition (Fish Audio / Whisper).",
        status=voice_status if voice_status in ("active", "idle", "error", "warning", "missing", "disabled") else "idle", page="speech",
        detail={"kokoro": kok["status"] if kok else "n/a", "whisper": wh["status"] if wh else "n/a"})
    edge("hq", "voice", voice_status == "active")
    for dep in ("module:kokoro", "module:whisper"):
        if any(b["id"] == dep for b in B):
            edge("voice", dep, voice_status == "active", "speech")

    # ---- agents
    stats = _agent_stats()
    for key, ag in registry.agents.items():
        if key in module_agents or not ag.tools:
            continue
        s = stats.get(key, {})
        mine = [r for r in running if r["agent"] == key]
        last = s.get("last")
        recent = bool(last and now - last < RECENT_S)
        err = _last_error(key)
        if key in paused:
            status, task = "paused", None
        elif mine:
            status, task = "active", mine[0]["tool"].replace("_", " ")
        elif s.get("last_status") == "error" and last and now - last < 600:      # a fresh failure outranks "recently active"
            status, task = "warning", f"last call failed: {(s.get('last_tool') or '').replace('_', ' ')}"
        elif recent:
            status, task = "active", (s.get("last_tool") or "").replace("_", " ")
        else:
            status, task = "idle", None
        add(id=f"agent:{key}", kind="agent", district="agents", name=ag.name.replace(" Agent", ""), purpose=ag.description, status=status, task=task, agent=key,
            paused=key in paused, page="agents", tools=list(ag.tools)[:40],
            detail={"runs_24h": s.get("runs", 0), "ok_24h": int(s.get("ok") or 0), "failed_24h": int(s.get("err") or 0), "avg_ms": round(s["avg_ms"]) if s.get("avg_ms") else None,
                    "last_activity": last, "last_tool": s.get("last_tool"), "running_now": [r["tool"] for r in mine], "cpu_percent": None,
                    "cpu_note": "Agents are tool bundles inside the JARVIS process, so CPU is not measurable per agent; average call time is shown instead.",
                    "last_error": ({"action": err["action"], "message": (err["result"] or "")[:300], "at": err["created_at"]} if err else None)})
        edge("hq", f"agent:{key}", status == "active")
    return {"ts": now, "buildings": B, "connections": E,
            "summary": {"agents": sum(1 for b in B if b["kind"] == "agent"), "agents_active": sum(1 for b in B if b["kind"] == "agent" and b["status"] == "active"),
                        "modules": sum(1 for b in B if b["kind"] == "module"), "modules_problem": sum(1 for b in B if b["kind"] == "module" and b["status"] in ("error", "missing", "warning")),
                        "running_tool_calls": len(running)}}


def bus_clients() -> int:
    from core.events import bus
    return bus.client_count


def snapshot(fresh: bool = False) -> dict:
    global _cache
    with _lock:
        if not fresh and _cache and time.time() - _cache[0] < CACHE_S:
            return _cache[1]
        data = _snapshot()
        _cache = (time.time(), data)
        return data


def agent_activity(key: str, limit: int = 40) -> dict:
    """Logs for an agent: its recent tool calls and the operations (with errors explained)."""
    from core.errors import explain_dict
    from core.orchestration.registry import registry
    if key not in registry.agents:
        raise KeyError(f"Unknown agent '{key}'")
    runs = db.query("SELECT tool, status, duration_ms, created_at FROM agent_runs WHERE agent=? ORDER BY id DESC LIMIT ?", (key, limit))
    ops = db.query("SELECT action, status, result, source, created_at FROM operations WHERE agent=? ORDER BY id DESC LIMIT ?", (key, limit))
    for o in ops:
        if o["status"] in ("error", "refused"):
            o["explanation"] = explain_dict(o["result"])
        o["result"] = (o["result"] or "")[:400]
    return {"agent": key, "paused": key in registry.paused_agents(), "runs": runs, "operations": ops}


# ------------------------------------------------------------------ JARVIS City: one real status per application building
_STATUS = {"active": "active", "idle": "idle", "installing": "processing", "updating": "processing", "error": "failed", "warning": "warning",
           "paused": "paused", "missing": "idle", "disabled": "idle"}


def app_status(fresh: bool = False) -> dict:
    """Status of every application building in JARVIS City, derived from the same live snapshot as the Headquarters view.
    Values: active, idle, processing, paused, warning, failed, disconnected. Applications with no runtime activity of their own
    report "idle" – never invented activity."""
    snap = snapshot(fresh)
    B = {b["id"]: b for b in snap["buildings"]}
    out: dict[str, dict] = {}

    def norm(b: dict | None, **over) -> dict:
        if not b:
            return {"status": "idle", "task": None}
        st = _STATUS.get(b["status"], "idle")
        task = b.get("task") or ("not installed" if b["status"] == "missing" else "disabled" if b["status"] == "disabled" else None)
        return {"status": st, "task": task, **over}

    hq = B.get("hq")
    out["headquarters"] = norm(hq)
    busy = bool(hq and hq["status"] == "active")
    out["hub"] = {"status": "active" if busy else "idle", "task": hq.get("task") if busy else None}
    out["assistant"] = dict(out["hub"])
    out["voice"] = norm(B.get("voice"))
    agents = [b for b in snap["buildings"] if b["kind"] == "agent"]
    act, pau, bad = [a for a in agents if a["status"] == "active"], [a for a in agents if a["status"] == "paused"], [a for a in agents if a["status"] == "warning"]
    out["agents"] = ({"status": "warning", "task": f"{len(bad)} agent(s) had a failed call"} if bad else
                     {"status": "active", "task": f"{len(act)} agent(s) working"} if act else
                     {"status": "paused", "task": f"{len(pau)} agent(s) paused"} if pau and len(pau) == len(agents) else {"status": "idle", "task": None})
    for k in ("terminal", "downloads", "trading", "discord", "network"):
        out[k] = norm(B.get(k))
    vpn = B.get("vpn")
    nord = (vpn or {}).get("detail", {}).get("nordvpn")
    out["vpn"] = ({"status": "failed", "task": vpn["detail"]["error"]} if vpn and vpn["status"] == "error" else
                  {"status": "active", "task": "NordVPN connected"} if nord == "connected" else {"status": "disconnected", "task": "NordVPN not connected"})
    try:
        from core import tor_manager
        t = tor_manager.status()
        out["tor"] = ({"status": "active", "task": "Tor connected"} if t.get("connected") else {"status": "processing", "task": "Tor bootstrapping"} if t.get("running")
                      else {"status": "disconnected", "task": "Tor not running" if t.get("installed", True) else "Tor not installed"})
    except Exception as exc:
        out["tor"] = {"status": "failed", "task": f"{type(exc).__name__}: {str(exc)[:80]}"}
    mods = [b for b in snap["buildings"] if b["kind"] == "module"]
    proc = [m for m in mods if m["status"] in ("installing", "updating")]
    err = [m for m in mods if m["status"] == "error"]
    out["modules"] = ({"status": "processing", "task": proc[0].get("task")} if proc else {"status": "warning", "task": f"{len(err)} module(s) with a problem"} if err else {"status": "idle", "task": None})
    out["sideapps"] = norm(B.get("module:arise-rtm"))
    backend, storage = B.get("backend"), B.get("storage")
    out["system"] = ({"status": "warning", "task": f"disk {storage['detail']['used_percent']}% full"} if storage and storage["status"] == "warning" else {"status": "active", "task": None})
    out["updates"] = {"status": "idle", "task": None}
    # --- Operations / Agent Network / Intelligence / Remote / Automation: straight from their own tables and worker state
    from core import agent_network, workflows
    from core.orchestration.registry import registry
    n_run = len(registry.running()) + len(agent_network._running_role) + len(workflows._running)
    pend = db.one("SELECT COUNT(*) AS n FROM approvals WHERE status='pending'")["n"] + db.one("SELECT COUNT(*) AS n FROM agent_tasks WHERE status='queued'")["n"]
    out["operations"] = ({"status": "active", "task": f"{n_run} running"} if n_run else {"status": "warning", "task": f"{pend} waiting"} if pend else {"status": "idle", "task": None})
    working = [r for r in agent_network._running_role]
    bad = db.one("SELECT COUNT(*) AS n FROM agent_tasks WHERE status IN ('failed','interrupted') AND finished_at>?", (time.time() - 600,))["n"]
    out["agentnet"] = ({"status": "active", "task": f"{len(working)} agent(s) working"} if working else {"status": "warning", "task": f"{bad} recent failure(s)"} if bad else {"status": "idle", "task": None})
    open_items = db.one("SELECT COUNT(*) AS n FROM project_items WHERE status='open'")["n"]
    out["intel"] = {"status": "idle", "task": f"{open_items} open project item(s)" if open_items else None}
    out["automation"] = ({"status": "active", "task": f"{len(workflows._running)} workflow(s) running"} if workflows._running else {"status": "idle", "task": None})
    try:
        from core import remote
        t = remote.tailnet()
        busy = db.one("SELECT COUNT(*) AS n FROM remote_commands WHERE finished_at IS NULL")["n"]
        out["remote"] = ({"status": "disconnected", "task": "Tailscale not installed"} if not t.get("installed") else {"status": "disconnected", "task": f"Tailscale {t.get('state') or 'stopped'}"} if not t.get("running")
                          else {"status": "warning", "task": "Funnel is ON – public exposure"} if t.get("public_exposure") else {"status": "active", "task": f"{busy} remote command(s)"} if busy else {"status": "idle", "task": f"{sum(1 for d in t['devices'] if d['online'])} device(s) online"})
    except Exception as exc:
        out["remote"] = {"status": "failed", "task": f"{type(exc).__name__}: {str(exc)[:80]}"}
    for aid, b in out.items():
        b["task"] = (b.get("task") or None) and str(b["task"])[:120]
    return {"ts": snap["ts"], "apps": out, "summary": snap.get("summary", {})}
