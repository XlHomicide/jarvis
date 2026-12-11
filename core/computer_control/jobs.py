"""Background jobs: long-running commands that outlive a single request – and a JARVIS restart.

Each job runs detached in its own session (its own process group) with its output in a log file. The exit code is
written by the job's own shell to a file, so it is known even if JARVIS restarted while the job ran. A monitor thread
notices finished jobs and notifies the owner's devices. Stopping a job signals only that job's own process group.
"""
from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from pathlib import Path

from core.config import settings
from database.db import db, now

JOBS_DIR = settings.data_dir / "jobs"
POLL_S = 3
_started = threading.Event()


def _schema() -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS bg_jobs (
        id INTEGER PRIMARY KEY, command TEXT NOT NULL, cwd TEXT, pid INTEGER, status TEXT NOT NULL,
        exit_code INTEGER, log TEXT NOT NULL, started_at REAL NOT NULL, ended_at REAL, requested_by TEXT)""")


def _alive(pid: int | None, jid: int) -> bool:
    """The job's shell is still running (verified by the job marker in its environment, not just the pid)."""
    if not pid:
        return False
    try:
        env = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return False
    return f"JARVIS_JOB_ID={jid}".encode() in env.split(b"\0")


def start(command: str, cwd: str | None = None, requested_by: str = "owner") -> dict:
    from core.computer_control.system import gui_env
    _schema()
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(JOBS_DIR, 0o700)
    wd = str(Path(cwd or "~").expanduser())
    jid = db.insert("bg_jobs", command=command, cwd=wd, status="running", log="", started_at=now(), requested_by=requested_by)
    log, rc = JOBS_DIR / f"{jid}.log", JOBS_DIR / f"{jid}.exit"
    db.execute("UPDATE bg_jobs SET log=? WHERE id=?", (str(log), jid))
    wrapper = f"trap 'printf %s \"$?\" > {rc}' EXIT\n{command}"      # records the exit code even if the command calls exit
    with open(log, "ab") as fh:
        proc = subprocess.Popen(["/bin/bash", "-c", wrapper], cwd=wd, stdout=fh, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, start_new_session=True,
                                env={**gui_env(), "JARVIS_JOB_ID": str(jid)})
    db.execute("UPDATE bg_jobs SET pid=? WHERE id=?", (proc.pid, jid))
    ensure_monitor()
    return {"job_id": jid, "pid": proc.pid, "status": "running", "log": str(log),
            "note": "Running in the background; you'll get a notification when it finishes."}


def _tail(path: str, n: int = 60) -> str:
    try:
        lines = Path(path).read_text(errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-n:])


def get(jid: int, lines: int = 60) -> dict:
    _schema()
    j = db.one("SELECT * FROM bg_jobs WHERE id=?", (jid,))
    if not j:
        raise KeyError(f"No background job #{jid}")
    _refresh(j)
    j = db.one("SELECT * FROM bg_jobs WHERE id=?", (jid,))
    return {**j, "succeeded": j["exit_code"] == 0 if j["status"] == "finished" else None,
            "output_tail": _tail(j["log"], max(5, min(lines, 400)))}


def recent(limit: int = 20) -> list[dict]:
    _schema()
    rows = db.query("SELECT * FROM bg_jobs ORDER BY id DESC LIMIT ?", (min(limit, 100),))
    for r in rows:
        _refresh(r)
    return db.query("SELECT id, command, cwd, status, exit_code, started_at, ended_at FROM bg_jobs ORDER BY id DESC LIMIT ?",
                    (min(limit, 100),))


def stop(jid: int) -> dict:
    j = db.one("SELECT * FROM bg_jobs WHERE id=?", (jid,))
    if not j:
        raise KeyError(f"No background job #{jid}")
    if j["status"] != "running" or not _alive(j["pid"], jid):
        return {"stopped": False, "detail": f"job #{jid} is not running ({j['status']})"}
    os.killpg(j["pid"], signal.SIGTERM)                 # its own process group only (start_new_session)
    end = time.time() + 8
    while time.time() < end and _alive(j["pid"], jid):
        time.sleep(0.3)
    still = _alive(j["pid"], jid)
    if not still:
        db.execute("UPDATE bg_jobs SET status='stopped', ended_at=? WHERE id=?", (now(), jid))
    return {"stopped": not still, "job_id": jid, **({"detail": "still running after SIGTERM"} if still else {})}


def stop_all() -> int:
    """Emergency stop: signal every running background job. Returns how many were running."""
    _schema()
    n = 0
    for j in db.query("SELECT * FROM bg_jobs WHERE status='running'"):
        if _alive(j["pid"], j["id"]):
            try:
                stop(j["id"])
                n += 1
            except Exception:
                pass
    return n


def _refresh(j: dict) -> None:
    if j["status"] != "running" or _alive(j["pid"], j["id"]):
        return
    rcf = JOBS_DIR / f"{j['id']}.exit"
    try:
        code = int(rcf.read_text().strip())
    except (OSError, ValueError):
        code = None                                       # killed before it could record an exit code
    with db.tx() as c:
        changed = c.execute("UPDATE bg_jobs SET status='finished', exit_code=?, ended_at=? WHERE id=? AND status='running'",
                            (code, now(), j["id"])).rowcount
    if changed:
        from backend.services import notifications
        ok = code == 0
        notifications.notify(f"Job #{j['id']} {'finished' if ok else 'failed'}",
                             f"{j['command'][:80]} – exit code {code if code is not None else 'unknown (killed)'}",
                             category="system", level="info" if ok else "error")


def _loop() -> None:
    while True:
        try:
            _schema()
            for j in db.query("SELECT * FROM bg_jobs WHERE status='running'"):
                _refresh(j)
        except Exception:
            pass
        time.sleep(POLL_S)


def ensure_monitor() -> None:
    if not _started.is_set():
        _started.set()
        threading.Thread(target=_loop, name="bg-jobs", daemon=True).start()
