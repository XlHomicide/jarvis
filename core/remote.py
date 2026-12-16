"""Remote Command System – the laptop as seen and driven from your other devices, over the existing Tailscale setup only.

JARVIS never opens a public port: remote devices reach it through the tailnet (Tailscale Serve). This module reports the real tailnet state
(which devices are online, whether Funnel – public exposure – is on), the laptop's live status and metrics, and runs remote commands:
* kind "task": an instruction handed to the agent network (specialist agents, normal approvals);
* kind "shell": a terminal command through the registry's ``terminal_run`` tool – a remote principal never gets desktop trust, so risky commands
  create an approval that must be granted on the desktop (or with Face ID); the command waits for that decision and then reports its real result.
Every command and its outcome is stored in ``remote_commands``.
"""
from __future__ import annotations

import json
import logging
import socket
import threading
import time

import psutil

from core.events import bus
from database.db import db
from security.auth import Principal

log = logging.getLogger("jarvis.remote")
_net_last: list = [0.0, None]
KINDS = ("task", "shell")
MAX_WAIT = 600


class RemoteError(ValueError):
    pass


def tailnet() -> dict:
    from core.computer_control import network as net
    ts = net.tailscale(max_age=10)
    if not ts.get("installed"):
        return {"installed": False, "note": "Tailscale is not installed on this laptop, so there is no remote path. Install it and run 'tailscale up'."}
    me = ts.get("self") or {}
    return {"installed": True, "running": ts.get("running"), "state": ts.get("state"), "tailnet": ts.get("tailnet"), "self": me,
            "devices": [{"name": (p.get("dns") or "").split(".")[0] or p.get("name"), "os": p.get("os"), "online": bool(p.get("online")), "ip": p.get("ip"),
                         "last_seen": p.get("last_seen"), "direct": p.get("direct"), "relay": p.get("relay")} for p in ts.get("peers") or []],
            "serve": ts.get("serve"), "funnel": ts.get("funnel"), "public_exposure": bool(ts.get("funnel")), "note": ts.get("note")}


def laptop() -> dict:
    from core.config import settings
    ts = tailnet()
    return {"hostname": socket.gethostname(), "online": True, "uptime_s": int(time.time() - psutil.boot_time()),
            "jarvis_listens_on": f"{settings.host}:{settings.port}", "loopback_only": settings.host in ("127.0.0.1", "localhost", "::1"),
            "tailscale": {"installed": ts.get("installed"), "running": ts.get("running"), "reachable_from_tailnet": bool(ts.get("running") and ts.get("serve")), "funnel": ts.get("funnel")},
            "live_clients": bus.client_count}


def metrics() -> dict:
    n = psutil.net_io_counters(); now = time.time(); rate = None
    if _net_last[1] and now - _net_last[0] > 0.5:
        dt = now - _net_last[0]
        rate = {"down_bps": (n.bytes_recv - _net_last[1].bytes_recv) / dt, "up_bps": (n.bytes_sent - _net_last[1].bytes_sent) / dt}
    _net_last[:] = [now, n]
    vm, du = psutil.virtual_memory(), psutil.disk_usage("/")
    return {"cpu": psutil.cpu_percent(interval=0.2), "load": [round(x, 2) for x in psutil.getloadavg()], "mem": {"percent": vm.percent, "used": vm.used, "total": vm.total},
            "disk": {"percent": du.percent, "free": du.free, "total": du.total}, "net": {"sent": n.bytes_sent, "recv": n.bytes_recv, **(rate or {})}, "ts": now}


def apps() -> dict:
    from core import city
    st = city.app_status()
    return {"ts": st["ts"], "apps": st["apps"]}


# ------------------------------------------------------------------ commands
def _row(r: dict) -> dict:
    r = dict(r)
    r["result"] = json.loads(r["result"]) if r.get("result") else None
    return r


def get(cid: int) -> dict:
    r = db.one("SELECT * FROM remote_commands WHERE id=?", (int(cid),))
    if not r:
        raise RemoteError(f"No command #{cid}")
    return _row(r)


def recent(limit: int = 50) -> list[dict]:
    return [_row(r) for r in db.query("SELECT * FROM remote_commands ORDER BY id DESC LIMIT ?", (int(limit),))]


def submit(kind: str, command: str, via: str, created_by: str, device: str | None = None) -> dict:
    command = (command or "").strip()
    if kind not in KINDS:
        raise RemoteError(f"Command kind must be one of: {', '.join(KINDS)}")
    if not command:
        raise RemoteError("Type a command")
    if len(command) > 2000:
        raise RemoteError("Command too long (2000 characters)")
    via = "desktop" if via == "desktop" else "remote"
    dup = db.one("SELECT id FROM remote_commands WHERE kind=? AND command=? AND (status='running' OR status LIKE 'waiting%')", (kind, command))
    if dup:
        return {**get(dup["id"]), "duplicate": True}
    cid = db.insert("remote_commands", device=(device or "")[:60], kind=kind, command=command, status="running", created_by=created_by, created_via=via, created_at=time.time(), started_at=time.time())
    threading.Thread(target=_run, args=(cid, kind, command, via, created_by), daemon=True, name=f"remote-{cid}").start()
    bus.publish("remote.command", {"id": cid, "status": "running"})
    return {**get(cid), "duplicate": False}


def _finish(cid: int, status: str, result=None, error: str | None = None) -> None:
    db.update("remote_commands", cid, status=status, result=json.dumps(result, default=str)[:20000] if result is not None else None, error=error, finished_at=time.time())
    bus.publish("remote.command", {"id": cid, "status": status})


def _run(cid: int, kind: str, command: str, via: str, who: str) -> None:
    try:
        if kind == "task":
            from core import agent_network as an
            t = an.create(command, "main", title=f"Remote: {command[:70]}", created_by=who, created_via=via)
            deadline = time.time() + MAX_WAIT
            while time.time() < deadline and get(cid)["status"] == "running":
                cur = an.get(t["id"])
                if cur["status"] in ("done", "failed", "cancelled", "interrupted"):
                    return _finish(cid, "done" if cur["status"] == "done" else "failed", {"task": cur["id"], "result": cur["result"]}, cur["error"])
                time.sleep(1.5)
            return _finish(cid, "failed", None, f"still running after {MAX_WAIT}s – follow task #{t['id']} in the Operations Centre")
        from core.orchestration.registry import registry
        r = registry.execute("terminal_run", {"command": command, "timeout": 60}, Principal(username=f"remote:{who}", client=via))
        if r.get("pending_approval"):
            aid = r["approval_id"]
            db.update("remote_commands", cid, status=f"waiting for approval #{aid}", approval_id=aid)
            deadline = time.time() + MAX_WAIT
            while time.time() < deadline:
                if get(cid)["status"] == "cancelled":
                    return
                ap = registry.get_approval(aid)
                if ap["status"] in ("pending", "approved"):          # "approved" is transient: decide() hasn't run the tool yet
                    time.sleep(1.5)
                    continue
                res = json.loads(ap["result"] or "{}") if ap.get("result") else {}
                return _finish(cid, "done" if ap["status"] == "completed" else "failed", res.get("result"), None if ap["status"] == "completed" else ("rejected on the desktop" if ap["status"] == "rejected" else res.get("error")))
            return _finish(cid, "failed", None, "approval not granted in time")
        _finish(cid, "done" if r.get("ok") else "failed", r.get("result"), None if r.get("ok") else (r.get("error") or r.get("message")))
    except Exception as exc:
        log.exception("remote command %s failed", cid)
        _finish(cid, "failed", None, f"{type(exc).__name__}: {str(exc)[:300]}")


def cancel(cid: int) -> dict:
    c = get(cid)
    if c["finished_at"]:
        raise RemoteError(f"Command #{cid} already finished ({c['status']})")
    db.update("remote_commands", int(cid), status="cancelled", finished_at=time.time(), error="Cancelled by the owner")
    if c.get("approval_id"):
        try:
            from core.orchestration.registry import registry
            if registry.get_approval(c["approval_id"])["status"] == "pending":
                db.update("approvals", c["approval_id"], status="rejected", decided_at=time.time(), decided_by="owner (command cancelled)")
        except Exception:
            pass
    return get(cid)


def recover() -> int:
    n = 0
    for r in db.query("SELECT id FROM remote_commands WHERE finished_at IS NULL"):
        db.update("remote_commands", r["id"], status="interrupted", error="JARVIS restarted while this command was active", finished_at=time.time())
        n += 1
    return n
