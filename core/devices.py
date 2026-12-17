"""Universal command execution – devices you pair (today: this laptop only; the companion script and protocol
generalise to any Linux/macOS/Windows/Termux machine you install it on and pair, without rework).

Pairing is always owner-approved, exactly like any other dangerous action (``agents/device_agent.py``'s
``device_pair`` tool is risk="dangerous" and goes through the same approval feed as installs/deletions – no
autonomy level waives it). Once a device is ``active``, running a job *on* it (``device_run``) skips the
per-command approval queue – a deliberate, narrow exception for this one tool, not a change to the general
approval floor. A device never hands JARVIS a secret it has to protect in transit: the companion generates
its own token locally and sends only its hash; JARVIS never needs to deliver a secret back.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time

from database.db import db, now

KINDS = ("shell", "python")
JOB_WAIT_POLL = 1.0


class DeviceError(ValueError):
    pass


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _row(d: dict) -> dict:
    d = dict(d)
    d.pop("token_hash", None)
    return d


def list_devices() -> list[dict]:
    return [_row(d) for d in db.query("SELECT * FROM paired_devices ORDER BY id DESC")]


def get_device(device_id: str) -> dict | None:
    d = db.one("SELECT * FROM paired_devices WHERE device_id=?", (device_id,))
    return _row(d) if d else None


# ------------------------------------------------------------------ pairing
def start_pairing(name: str, os_name: str, arch: str, python_version: str, token_hash: str, principal) -> dict:
    """Called when a companion script first connects. Creates the device record (pending) and raises the
    owner approval that must be granted before it can run anything."""
    from core.orchestration.registry import registry

    name = (name or "device").strip()[:60]
    if not token_hash:
        raise DeviceError("Missing token_hash")
    device_id = secrets.token_hex(8)
    db.insert("paired_devices", device_id=device_id, name=name, os=os_name, arch=arch, python_version=python_version,
              token_hash=token_hash, status="pending", created_at=now())
    r = registry.execute("device_pair", {"device_id": device_id, "name": name, "os": os_name},
                          principal=principal, conversation_id=None)
    aid = r.get("approval_id")
    if aid:
        db.execute("UPDATE paired_devices SET approval_id=? WHERE device_id=?", (aid, device_id))
    return {"device_id": device_id, "status": "pending", "approval_id": aid}


def pairing_status(device_id: str) -> str:
    """pending | active | revoked | not_found – revoked covers a rejected approval too."""
    d = db.one("SELECT status, approval_id FROM paired_devices WHERE device_id=?", (device_id,))
    if not d:
        return "not_found"
    if d["status"] == "pending" and d["approval_id"]:
        ap = db.one("SELECT status FROM approvals WHERE id=?", (d["approval_id"],))
        if ap and ap["status"] == "rejected":
            db.execute("UPDATE paired_devices SET status='revoked' WHERE device_id=?", (device_id,))
            return "revoked"
    return d["status"]


def activate(device_id: str) -> None:
    """Run by the device_pair tool handler once the owner has approved."""
    n = db.execute("UPDATE paired_devices SET status='active', paired_at=? WHERE device_id=? AND status='pending'", (now(), device_id))
    if not n:
        raise DeviceError(f"Device {device_id} is not awaiting pairing")


def revoke(device_id: str) -> None:
    db.execute("UPDATE paired_devices SET status='revoked' WHERE device_id=?", (device_id,))


def is_active(device_id: str) -> bool:
    d = db.one("SELECT status FROM paired_devices WHERE device_id=?", (device_id,))
    return bool(d and d["status"] == "active")


def authenticate(device_id: str, token: str | None) -> dict:
    """Verify a companion's bearer token. Only an active device can authenticate – pending/revoked never can,
    even with the right token, so rejecting an approval truly locks the device out."""
    if not token:
        raise DeviceError("Missing token")
    d = db.one("SELECT * FROM paired_devices WHERE device_id=?", (device_id,))
    if not d or d["status"] != "active" or not d["token_hash"]:
        raise DeviceError("Unknown or inactive device")
    if not hmac.compare_digest(_hash(token), d["token_hash"]):
        raise DeviceError("Bad token")
    db.execute("UPDATE paired_devices SET last_seen=? WHERE device_id=?", (now(), device_id))
    return _row(d)


# ------------------------------------------------------------------ jobs
def dispatch(device_id: str, kind: str, script: str, timeout: int = 60, source: str | None = None) -> dict:
    """``source`` is the dispatching principal's client ("desktop"/"remote"/"system"), recorded so a job
    started automatically from a phone/remote client can be told apart from a desktop one – see
    ``cancel_queued`` and ``agents/device_agent.py``'s ``set_mobile_automation``."""
    if kind not in KINDS:
        raise DeviceError(f"kind must be one of {KINDS}")
    if not is_active(device_id):
        raise DeviceError(f"Device {device_id} is not paired/active")
    if not (script or "").strip():
        raise DeviceError("script is empty")
    jid = db.insert("device_jobs", device_id=device_id, kind=kind, script=script, timeout=int(timeout),
                     status="queued", source=source, created_at=now())
    return get_job(jid)


def get_job(jid: int) -> dict:
    j = db.one("SELECT * FROM device_jobs WHERE id=?", (jid,))
    if j and j.get("result"):
        j["result"] = json.loads(j["result"])
    return j


def claim_next(device_id: str) -> dict | None:
    """Atomically take the oldest queued job for this device, if any."""
    with db.tx() as c:
        row = c.execute("SELECT id FROM device_jobs WHERE device_id=? AND status='queued' ORDER BY id LIMIT 1", (device_id,)).fetchone()
        if not row:
            return None
        c.execute("UPDATE device_jobs SET status='claimed', claimed_at=? WHERE id=?", (now(), row["id"]))
    return get_job(row["id"])


def complete(jid: int, device_id: str, result: dict | None = None, error: str | None = None) -> dict:
    job = get_job(jid)
    if not job:
        raise DeviceError(f"Job {jid} not found")
    if job["device_id"] != device_id:
        raise DeviceError("That job does not belong to this device")
    res = json.dumps(result, default=str)[:20000] if result is not None else None
    db.update("device_jobs", jid, status=("failed" if error else "done"), result=res, error=(error or "")[:4000] or None, finished_at=now())
    from core.events import bus
    bus.publish("device.job", {"id": jid, "device_id": device_id, "status": "failed" if error else "done"})
    return get_job(jid)


def progress(jid: int, device_id: str, stdout: str, stderr: str) -> dict:
    """A companion's incremental progress ping for a still-running job – updates the job's live output and
    broadcasts it, but never changes its status. Ignored once the job is no longer 'claimed' (finished,
    cancelled, or a late/duplicate ping arriving after completion)."""
    job = get_job(jid)
    if not job or job["device_id"] != device_id:
        raise DeviceError(f"Job {jid} not found for this device")
    if job["status"] != "claimed":
        return {"ok": False}
    db.update("device_jobs", jid, result=json.dumps({"stdout": stdout, "stderr": stderr, "partial": True}, default=str)[:20000])
    from core.events import bus
    bus.publish("device.job", {"id": jid, "device_id": device_id, "status": "running",
                               "stdout": stdout[-4000:], "stderr": stderr[-4000:]})
    return {"ok": True}


def cancel_queued(device_id: str | None = None, source: str | None = None) -> list[dict]:
    """Cancel every still-queued (not yet claimed) job matching the given filters – used when Mobile Command
    Automation is turned off, to stop automatic jobs that haven't started running yet."""
    where, params = ["status='queued'"], []
    if device_id:
        where.append("device_id=?"); params.append(device_id)
    if source:
        where.append("source=?"); params.append(source)
    rows = db.query(f"SELECT id FROM device_jobs WHERE {' AND '.join(where)}", tuple(params))
    out = []
    for r in rows:
        try:
            out.append(cancel_job(r["id"]))
        except DeviceError:
            pass
    return out


def cancel_job(jid: int) -> dict:
    """Stop a job before it starts. A job already 'claimed' (running on the device) can't be force-killed
    remotely in this version – there is no persistent live channel back to a mid-run script, only the
    queued-job poll. Reported honestly rather than claiming a stop that didn't happen."""
    job = get_job(jid)
    if not job:
        raise DeviceError(f"Job {jid} not found")
    if job["status"] != "queued":
        return {"ok": False, "job_id": jid, "status": job["status"],
                "error": "Already running or finished – can't be cancelled remotely in this version." if job["status"] == "claimed" else "Already finished."}
    n = db.execute("UPDATE device_jobs SET status='cancelled', finished_at=? WHERE id=? AND status='queued'", (now(), jid))
    if not n:
        return {"ok": False, "job_id": jid, "error": "Already started running."}
    from core.events import bus
    bus.publish("device.job", {"id": jid, "device_id": job["device_id"], "status": "cancelled"})
    return {"ok": True, "job_id": jid, "status": "cancelled"}


def wait_for_job(jid: int, deadline: float) -> dict:
    """Poll until a dispatched job finishes or the deadline passes (used by the device_run tool, which must
    return a real result synchronously to whoever asked for the run)."""
    while time.time() < deadline:
        job = get_job(jid)
        if job["status"] in ("done", "failed"):
            return job
        time.sleep(JOB_WAIT_POLL)
    return get_job(jid)
