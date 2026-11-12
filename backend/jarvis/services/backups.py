"""JARVIS data backups: create, validate, rotate, restore.

A backup is a ``.tar.gz`` containing a consistent SQLite snapshot (online
backup API), ``settings.json``, user plugin configs and a ``manifest.json``
with SHA-256 checksums. The secret store (API keys, owner token, TLS keys)
is deliberately excluded.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import os
import shutil
import sqlite3
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any

from jarvis import __version__
from jarvis.core.config import SettingsManager
from jarvis.core.db import Database
from jarvis.core.paths import Paths

log = logging.getLogger("jarvis.backups")


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class BackupService:
    def __init__(self, paths: Paths, db: Database, settings: SettingsManager):
        self.paths = paths
        self.db = db
        self.settings = settings
        self._task: asyncio.Task | None = None

    @property
    def directory(self) -> Path:
        d = self.settings.current.backup.directory
        return Path(os.path.expanduser(d)) if d else self.paths.backups

    def list(self) -> list[dict[str, Any]]:
        out = []
        d = self.directory
        if not d.exists():
            return out
        for f in sorted(d.glob("jarvis-*.tar.gz"), key=lambda p: p.stat().st_mtime, reverse=True):
            meta: dict[str, Any] = {"name": f.name, "path": str(f), "size": f.stat().st_size, "created": f.stat().st_mtime,
                                    "kind": "manual" if "-manual" in f.name else ("pre-restore" if "-prerestore" in f.name else
                                                                                  ("pre-update" if "-preupdate" in f.name else "auto"))}
            out.append(meta)
        return out

    def create(self, label: str = "manual", include_logs: bool | None = None) -> dict[str, Any]:
        include_logs = self.settings.current.backup.include_logs if include_logs is None else include_logs
        d = self.directory
        d.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        safe_label = "".join(c for c in label if c.isalnum() or c in "-_")[:30] or "manual"
        target = d / f"jarvis-{stamp}-{safe_label}.tar.gz"
        with tempfile.TemporaryDirectory(dir=self.paths.tmp) as tmp:
            tmpd = Path(tmp)
            files: list[tuple[Path, str]] = []
            db_copy = tmpd / "jarvis.db"
            self.db.backup_to(db_copy)
            files.append((db_copy, "jarvis.db"))
            if self.paths.settings.exists():
                files.append((self.paths.settings, "settings.json"))
            if self.paths.user_plugins.exists():
                for f in self.paths.user_plugins.rglob("*"):
                    if f.is_file() and f.stat().st_size < 5_000_000 and "__pycache__" not in f.parts:
                        files.append((f, f"plugins/{f.relative_to(self.paths.user_plugins)}"))
            if include_logs and self.paths.logs.exists():
                for f in self.paths.logs.glob("*.log"):
                    files.append((f, f"logs/{f.name}"))
            manifest = {"format": "jarvis-backup-v1", "version": __version__, "created": time.time(), "label": label,
                        "schema_version": self.db.schema_version(),
                        "files": {arc: {"sha256": _sha(src), "size": src.stat().st_size} for src, arc in files},
                        "excludes": ["secrets/ (API keys, owner token, TLS keys)"]}
            with tarfile.open(target, "w:gz", compresslevel=6) as tar:
                for src, arc in files:
                    tar.add(src, arcname=arc)
                data = json.dumps(manifest, indent=2).encode()
                info = tarfile.TarInfo("manifest.json")
                info.size = len(data)
                info.mtime = int(time.time())
                tar.addfile(info, io.BytesIO(data))
        validation = self.validate(str(target))
        self.rotate()
        return {"path": str(target), "size": target.stat().st_size, "files": len(files), "valid": validation["valid"],
                "validation": validation}

    def validate(self, path: str) -> dict[str, Any]:
        p = self._resolve_backup(path)
        problems: list[str] = []
        try:
            with tarfile.open(p, "r:gz") as tar:
                names = tar.getnames()
                if "manifest.json" not in names:
                    return {"valid": False, "problems": ["manifest.json missing"]}
                manifest = json.loads(tar.extractfile("manifest.json").read())  # type: ignore[union-attr]
                for arc, info in manifest.get("files", {}).items():
                    if arc not in names:
                        problems.append(f"missing {arc}")
                        continue
                    member = tar.getmember(arc)
                    if member.issym() or member.islnk() or ".." in arc or arc.startswith("/"):
                        problems.append(f"unsafe member {arc}")
                        continue
                    h = hashlib.sha256()
                    fh = tar.extractfile(member)
                    if fh is None:
                        problems.append(f"unreadable {arc}")
                        continue
                    for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                        h.update(chunk)
                    if h.hexdigest() != info["sha256"]:
                        problems.append(f"checksum mismatch: {arc}")
                if "jarvis.db" in names and not problems:
                    with tempfile.TemporaryDirectory(dir=self.paths.tmp) as tmp:
                        tar.extract("jarvis.db", tmp, filter="data")
                        conn = sqlite3.connect(os.path.join(tmp, "jarvis.db"))
                        try:
                            res = conn.execute("PRAGMA integrity_check").fetchone()[0]
                        finally:
                            conn.close()
                        if res != "ok":
                            problems.append(f"database integrity: {res}")
        except (tarfile.TarError, OSError, ValueError) as exc:
            return {"valid": False, "problems": [f"unreadable archive: {exc}"]}
        return {"valid": not problems, "problems": problems, "manifest": {k: manifest.get(k) for k in ("version", "created", "label", "schema_version")}}

    def _resolve_backup(self, path: str) -> Path:
        p = Path(path)
        if not p.is_absolute():
            p = self.directory / path
        p = p.resolve()
        if not p.exists():
            raise FileNotFoundError(str(p))
        return p

    def restore(self, path: str) -> dict[str, Any]:
        """Restore database + settings from a backup. Caller must restart JARVIS afterwards."""
        p = self._resolve_backup(path)
        v = self.validate(str(p))
        if not v["valid"]:
            raise ValueError("backup failed validation: " + "; ".join(v["problems"]))
        pre = self.create(label="prerestore")
        with tempfile.TemporaryDirectory(dir=self.paths.tmp) as tmp:
            with tarfile.open(p, "r:gz") as tar:
                tar.extractall(tmp, filter="data")
            src_db = Path(tmp) / "jarvis.db"
            if src_db.exists():
                src = sqlite3.connect(str(src_db))
                try:
                    with self.db._lock:  # noqa: SLF001 - intentional low-level restore
                        src.backup(self.db.conn)
                finally:
                    src.close()
                self.db.migrate()
            s = Path(tmp) / "settings.json"
            if s.exists():
                shutil.copy2(s, self.paths.settings)
            pl = Path(tmp) / "plugins"
            if pl.exists():
                shutil.copytree(pl, self.paths.user_plugins, dirs_exist_ok=True)
        return {"restored_from": str(p), "pre_restore_backup": pre["path"], "integrity": self.db.integrity_check(),
                "restart_required": True}

    def delete(self, path: str) -> bool:
        p = self._resolve_backup(path)
        if p.parent != self.directory.resolve():
            raise PermissionError("can only delete backups inside the backup directory")
        p.unlink()
        return True

    def rotate(self) -> int:
        cfg = self.settings.current.backup
        removed = 0
        groups: dict[str, list[dict[str, Any]]] = {}
        for b in self.list():
            groups.setdefault(b["kind"], []).append(b)
        limits = {"auto": cfg.keep, "manual": cfg.keep_manual, "pre-restore": 3, "pre-update": 5}
        for kind, items in groups.items():
            for b in items[limits.get(kind, cfg.keep):]:
                try:
                    os.unlink(b["path"])
                    removed += 1
                except OSError:
                    pass
        return removed

    def last_backup_time(self) -> float | None:
        items = [b for b in self.list() if b["kind"] in ("auto", "manual")]
        return items[0]["created"] if items else None

    def start_scheduler(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="backup-scheduler")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None

    async def _loop(self) -> None:
        await asyncio.sleep(60)
        while True:
            cfg = self.settings.current.backup
            try:
                last = self.last_backup_time() or 0
                if cfg.enabled and time.time() - last >= cfg.interval_hours * 3600:
                    res = await asyncio.to_thread(self.create, "auto")
                    log.info("scheduled backup created", extra={"path": res["path"], "valid": res["valid"]})
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("scheduled backup failed")
            await asyncio.sleep(1800)
