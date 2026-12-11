"""General-purpose download manager: fetch a URL with real, live progress – not a simulated animation.

Every download is tracked in the ``downloads`` table (filename, size, bytes so far, speed, ETA, status) and its
progress is published on the event bus (``download.progress``) as it happens, so every connected client (desktop,
web, iPhone) sees the same live numbers. Supports pause/resume via HTTP Range requests (falls back to a clean
restart when the server does not support them), cancel, retry, and optional SHA-256 verification.
"""
from __future__ import annotations

import hashlib
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import httpx

from core.events import bus
from database.db import db, now

CHUNK = 1 << 16                 # 64 KiB per read
PUBLISH_EVERY_S = 0.4           # live progress throttled to this interval (never a simulated ramp – real bytes only)
ACTIVE_STATUSES = ("queued", "downloading")

_cancel_flags: dict[int, threading.Event] = {}
_pause_flags: dict[int, threading.Event] = {}
_flags_lock = threading.Lock()


class Cancelled(Exception):
    pass


class Paused(Exception):
    pass


def _schema() -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS downloads (
        id INTEGER PRIMARY KEY, url TEXT NOT NULL, filename TEXT NOT NULL, dest TEXT NOT NULL,
        status TEXT NOT NULL, total_bytes INTEGER, downloaded_bytes INTEGER DEFAULT 0, speed_bps REAL,
        eta_s REAL, error TEXT, sha256_expected TEXT, sha256_actual TEXT, verified INTEGER,
        requested_by TEXT, started_at REAL NOT NULL, updated_at REAL, finished_at REAL)""")


def _flag(store: dict[int, threading.Event], did: int) -> threading.Event:
    with _flags_lock:
        return store.setdefault(did, threading.Event())


def _filename_from(url: str, override: str | None) -> str:
    if override:
        return override
    name = unquote(Path(urlparse(url).path).name)
    return name or "download"


def _dest_dir(dest_dir: str | None) -> Path:
    if dest_dir:
        d = Path(dest_dir).expanduser()
    else:
        from backend.services import kv
        d = Path(kv.get("downloads_dir", "~/Downloads")).expanduser()
    d.mkdir(parents=True, exist_ok=True)
    return d


def _unique(dest_dir: Path, name: str) -> Path:
    p = dest_dir / name
    if not p.exists():
        return p
    stem, suffix = p.stem, p.suffix
    i = 1
    while (dest_dir / f"{stem} ({i}){suffix}").exists():
        i += 1
    return dest_dir / f"{stem} ({i}){suffix}"


def _human(n: float | None) -> str:
    if n is None:
        return "?"
    u = ["B", "KB", "MB", "GB", "TB"]
    i, f = 0, float(n)
    while f >= 1024 and i < len(u) - 1:
        f /= 1024
        i += 1
    return f"{f:.1f} {u[i]}"


def start(url: str, filename: str | None = None, dest_dir: str | None = None, sha256: str | None = None,
          requested_by: str = "owner") -> dict:
    """Queue a download and start it in the background; returns at once with its id."""
    _schema()
    url = (url or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("Only http:// and https:// URLs can be downloaded.")
    ddir = _dest_dir(dest_dir)
    dest = _unique(ddir, _filename_from(url, filename))
    did = db.insert("downloads", url=url, filename=dest.name, dest=str(dest), status="queued",
                     downloaded_bytes=0, sha256_expected=(sha256 or None), requested_by=requested_by, started_at=now())
    _flag(_cancel_flags, did).clear()
    _flag(_pause_flags, did).clear()
    threading.Thread(target=_run, args=(did,), name=f"download-{did}", daemon=True).start()
    return {"download_id": did, "filename": dest.name, "dest": str(dest), "status": "queued"}


def _publish(did: int) -> dict | None:
    row = db.one("SELECT * FROM downloads WHERE id=?", (did,))
    if row:
        bus.publish("download.progress", row)
    return row


def _run(did: int, resume_existing: bool = False) -> None:
    row = db.one("SELECT * FROM downloads WHERE id=?", (did,))
    if not row:
        return
    url, dest = row["url"], Path(row["dest"])
    part = dest.with_suffix(dest.suffix + ".part")
    done = part.stat().st_size if resume_existing and part.exists() else 0
    cancel, pause = _flag(_cancel_flags, did), _flag(_pause_flags, did)
    db.execute("UPDATE downloads SET status='downloading', error=NULL, updated_at=? WHERE id=?", (now(), did))
    _publish(did)
    last_pub, bytes_since = time.time(), 0
    try:
        headers = {"Range": f"bytes={done}-"} if done else {}
        with httpx.stream("GET", url, headers=headers, follow_redirects=True,
                           timeout=httpx.Timeout(30, read=120)) as r:
            if done and r.status_code != 206:
                done = 0  # server ignored the Range request (no resume support): start over cleanly
            r.raise_for_status()
            clen = r.headers.get("content-length")
            total = (done + int(clen)) if clen else None
            if total:
                db.execute("UPDATE downloads SET total_bytes=? WHERE id=?", (total, did))
            h = hashlib.sha256()
            if done and part.exists():
                with open(part, "rb") as existing:        # re-hash bytes already on disk from a previous run
                    for chunk in iter(lambda: existing.read(CHUNK), b""):
                        h.update(chunk)
            with open(part, "ab" if done else "wb") as fh:
                for chunk in r.iter_bytes(CHUNK):
                    if cancel.is_set():
                        raise Cancelled()
                    if pause.is_set():
                        raise Paused()
                    fh.write(chunk)
                    h.update(chunk)
                    done += len(chunk)
                    bytes_since += len(chunk)
                    t1 = time.time()
                    if t1 - last_pub >= PUBLISH_EVERY_S:
                        dt = max(0.001, t1 - last_pub)
                        speed = bytes_since / dt
                        eta = ((total - done) / speed) if (total and speed > 0) else None
                        db.execute("UPDATE downloads SET downloaded_bytes=?, speed_bps=?, eta_s=?, updated_at=? "
                                  "WHERE id=?", (done, speed, eta, now(), did))
                        _publish(did)
                        last_pub, bytes_since = t1, 0
        digest = h.hexdigest()
        expected = row["sha256_expected"]
        verified = (digest.lower() == str(expected).lower()) if expected else None
        if expected and not verified:
            part.unlink(missing_ok=True)
            db.execute("UPDATE downloads SET status='failed', error=?, sha256_actual=?, updated_at=? WHERE id=?",
                      (f"Checksum mismatch: expected {expected[:16]}…, got {digest[:16]}… – file removed.",
                       digest, now(), did))
            _publish(did)
            return
        part.replace(dest)
        db.execute("UPDATE downloads SET status='completed', downloaded_bytes=?, total_bytes=?, sha256_actual=?, "
                  "verified=?, speed_bps=NULL, eta_s=NULL, finished_at=?, updated_at=? WHERE id=?",
                  (done, done, digest, verified, now(), now(), did))
        _publish(did)
        from backend.services import notifications
        notifications.notify("Download complete", f"{dest.name} ({_human(done)})", category="system")
    except Paused:
        db.execute("UPDATE downloads SET status='paused', downloaded_bytes=?, speed_bps=NULL, eta_s=NULL, updated_at=? "
                   "WHERE id=?", (part.stat().st_size if part.exists() else 0, now(), did))
        _publish(did)
    except Cancelled:
        part.unlink(missing_ok=True)
        db.execute("UPDATE downloads SET status='cancelled', updated_at=? WHERE id=?", (now(), did))
        _publish(did)
    except (httpx.TransportError, httpx.HTTPStatusError) as exc:
        reason = f"{type(exc).__name__}: {exc}"
        db.execute("UPDATE downloads SET status='failed', error=?, updated_at=? WHERE id=?", (reason, now(), did))
        _publish(did)
        from backend.services import notifications
        notifications.notify("Download failed", f"{dest.name}: {reason}", category="system", level="error")
    except Exception as exc:  # a broken download must report its real error, never vanish silently
        db.execute("UPDATE downloads SET status='failed', error=?, updated_at=? WHERE id=?",
                  (f"{type(exc).__name__}: {exc}", now(), did))
        _publish(did)


def pause(did: int) -> dict:
    row = get(did)
    if row["status"] != "downloading":
        return {"paused": False, "detail": f"Download #{did} is {row['status']}, not downloading."}
    _flag(_pause_flags, did).set()
    return {"paused": True}


def resume(did: int) -> dict:
    row = get(did)
    if row["status"] not in ("paused", "failed", "cancelled"):
        return {"resumed": False, "detail": f"Download #{did} is {row['status']}; nothing to resume."}
    _flag(_pause_flags, did).clear()
    _flag(_cancel_flags, did).clear()
    db.execute("UPDATE downloads SET status='queued', error=NULL, updated_at=? WHERE id=?", (now(), did))
    _publish(did)
    threading.Thread(target=_run, args=(did, True), name=f"download-{did}-resume", daemon=True).start()
    return {"resumed": True}


def cancel(did: int) -> dict:
    row = get(did)
    if row["status"] not in ACTIVE_STATUSES + ("paused",):
        return {"cancelled": False, "detail": f"Download #{did} is already {row['status']}."}
    _flag(_cancel_flags, did).set()
    if row["status"] in ("queued", "paused"):
        # not an active stream right now (nothing to interrupt) – finish the cancellation here
        Path(row["dest"]).with_suffix(Path(row["dest"]).suffix + ".part").unlink(missing_ok=True)
        db.execute("UPDATE downloads SET status='cancelled', updated_at=? WHERE id=?", (now(), did))
        _publish(did)
    return {"cancelled": True}


def retry(did: int) -> dict:
    row = get(did)
    if row["status"] != "failed":
        return {"retried": False, "detail": f"Download #{did} is {row['status']}, not failed."}
    return {"retried": True, **resume(did)}


def cancel_all() -> int:
    """Emergency stop: cancel every download currently queued or in progress. Returns how many were stopped."""
    _schema()
    n = 0
    for row in db.query("SELECT id FROM downloads WHERE status IN ('downloading','queued')"):
        try:
            cancel(row["id"])
            n += 1
        except Exception:
            pass
    return n


def get(did: int) -> dict:
    _schema()
    row = db.one("SELECT * FROM downloads WHERE id=?", (did,))
    if not row:
        raise KeyError(f"No download #{did}")
    return row


def recent(limit: int = 50) -> list[dict]:
    _schema()
    return db.query("SELECT * FROM downloads ORDER BY id DESC LIMIT ?", (min(max(limit, 1), 200),))
