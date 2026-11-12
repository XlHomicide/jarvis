"""File and storage management.

Nothing here ever deletes automatically. Analysis functions produce
*cleanup reports* (path, size, mtime, reason, in-use check, proposed action)
which are stored in the database. Applying a report is a separate, HIGH-risk
tool call that requires explicit approval, moves files to the freedesktop
Trash by default (recoverable) and verifies the resulting free space.
"""

from __future__ import annotations

import asyncio
import fnmatch
import hashlib
import heapq
import json
import logging
import os
import re
import shutil
import stat
import time
import urllib.parse
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

import psutil

from jarvis.core.db import Database
from jarvis.security.path_policy import PathPolicy

log = logging.getLogger("jarvis.files")

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache", ".tox",
             ".cache", ".npm", ".cargo", "site-packages", ".gradle", ".idea", ".vscode-server", "proc", "sys"}
PSEUDO_ROOTS = ("/proc", "/sys", "/dev", "/run", "/snap")
BACKUP_NAME_RE = re.compile(r"(backup|bak|\.old$|_old\b|-old\b|\bold[_\- ]|\bcopy\b|\(\d+\)|~$|\.orig$|archive|"
                            r"\b(19|20)\d{2}[-_.]?\d{2}[-_.]?\d{2}\b|\bprev(ious)?\b|deprecated|\bv\d+(\.\d+)*\b|-main$)",
                            re.I)
ARCHIVE_EXT = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.xz", ".txz", ".tar.bz2", ".7z", ".rar", ".gz", ".xz", ".bz2")
INSTALLER_EXT = (".deb", ".appimage", ".run", ".rpm", ".iso", ".img", ".exe", ".msi", ".dmg")

CATEGORIES = {
    "Images": (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".heic", ".tiff", ".ico"),
    "Videos": (".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".m4v"),
    "Audio": (".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".opus"),
    "Documents": (".pdf", ".doc", ".docx", ".odt", ".txt", ".md", ".rtf", ".xls", ".xlsx", ".ods", ".csv",
                  ".ppt", ".pptx", ".odp", ".epub"),
    "Archives": ARCHIVE_EXT,
    "Installers": INSTALLER_EXT,
    "Code": (".py", ".js", ".ts", ".json", ".yaml", ".yml", ".sh", ".html", ".css", ".java", ".c", ".cpp",
             ".go", ".rs", ".sql", ".ipynb"),
}


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} TB"


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


@dataclass
class CleanupItem:
    path: str
    size: int
    mtime: float
    reason: str
    category: str
    in_use: bool = False
    in_use_reason: str = ""
    proposed_action: str = "review"  # trash | review | keep
    protected: bool = False
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "path": self.path, "size": self.size, "size_human": human(self.size),
                "modified": _iso(self.mtime), "mtime": self.mtime, "reason": self.reason, "category": self.category,
                "in_use": self.in_use, "in_use_reason": self.in_use_reason, "proposed_action": self.proposed_action,
                "protected": self.protected}


class FileService:
    def __init__(self, db: Database, policy: PathPolicy):
        self.db = db
        self.policy = policy

    # ------------------------------------------------------------ basics
    def list_dir(self, path: str, show_hidden: bool = False, limit: int = 500) -> dict[str, Any]:
        p = self.policy.resolve(path)
        chk = self.policy.check_read(str(p))
        if chk.risk.name == "BLOCKED":
            raise PermissionError("; ".join(chk.reasons))
        if not p.is_dir():
            raise NotADirectoryError(str(p))
        entries = []
        with os.scandir(p) as it:
            for e in it:
                if not show_hidden and e.name.startswith("."):
                    continue
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                is_dir = e.is_dir(follow_symlinks=False)
                entries.append({"name": e.name, "path": str(p / e.name), "dir": is_dir, "size": 0 if is_dir else st.st_size,
                                "mtime": st.st_mtime, "symlink": e.is_symlink(), "mode": stat.filemode(st.st_mode)})
        entries.sort(key=lambda x: (not x["dir"], x["name"].lower()))
        return {"path": str(p), "parent": str(p.parent), "entries": entries[:limit], "total": len(entries),
                "truncated": len(entries) > limit}

    def info(self, path: str) -> dict[str, Any]:
        p = self.policy.resolve(path)
        st = p.lstat()
        import grp
        import pwd

        try:
            owner = pwd.getpwuid(st.st_uid).pw_name
        except KeyError:
            owner = str(st.st_uid)
        try:
            group = grp.getgrgid(st.st_gid).gr_name
        except KeyError:
            group = str(st.st_gid)
        return {"path": str(p), "exists": True, "type": "dir" if p.is_dir() else ("symlink" if p.is_symlink() else "file"),
                "size": st.st_size, "mode": stat.filemode(st.st_mode), "octal": oct(st.st_mode & 0o7777),
                "owner": owner, "group": group, "modified": _iso(st.st_mtime), "accessed": _iso(st.st_atime),
                "readable": os.access(p, os.R_OK), "writable": os.access(p, os.W_OK),
                "executable": os.access(p, os.X_OK), "symlink_target": os.readlink(p) if p.is_symlink() else None}

    def read_text(self, path: str, start: int = 1, end: int | None = None, max_bytes: int = 400_000) -> dict[str, Any]:
        p = self.policy.resolve(path)
        if p.is_dir():
            raise IsADirectoryError(str(p))
        size = p.stat().st_size
        with p.open("rb") as fh:
            raw = fh.read(max_bytes)
        if b"\x00" in raw[:4096]:
            return {"path": str(p), "binary": True, "size": size}
        text = raw.decode("utf-8", errors="replace")
        lines = text.splitlines()
        total = len(lines)
        s = max(1, start)
        e = min(total, end) if end else min(total, s + 399)
        numbered = "\n".join(f"{i:>5}  {lines[i - 1]}" for i in range(s, e + 1))
        return {"path": str(p), "size": size, "total_lines": total, "start": s, "end": e, "content": numbered,
                "truncated_file": size > max_bytes}

    # -------------------------------------------------------------- search
    def walk(self, root: Path, max_entries: int = 400_000, follow_mounts: bool = False,
             skip_dirs: set[str] | None = None, include_hidden: bool = True) -> Iterator[tuple[str, os.stat_result, bool]]:
        skip = SKIP_DIRS if skip_dirs is None else skip_dirs
        try:
            root_dev = root.stat().st_dev
        except OSError:
            return
        stack = [str(root)]
        count = 0
        while stack:
            d = stack.pop()
            if d.startswith(PSEUDO_ROOTS) and not str(root).startswith(PSEUDO_ROOTS):
                continue
            try:
                it = os.scandir(d)
            except (PermissionError, FileNotFoundError, NotADirectoryError, OSError):
                continue
            with it:
                for e in it:
                    count += 1
                    if count > max_entries:
                        return
                    if not include_hidden and e.name.startswith("."):
                        continue
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if stat.S_ISLNK(st.st_mode):
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        if e.name in skip:
                            continue
                        if not follow_mounts and st.st_dev != root_dev:
                            continue
                        yield e.path, st, True
                        stack.append(e.path)
                    elif stat.S_ISREG(st.st_mode):
                        yield e.path, st, False

    async def search(self, root: str, pattern: str = "*", contains: str = "", min_size: int = 0,
                     modified_within_days: float | None = None, dirs: bool = False, limit: int = 200) -> dict[str, Any]:
        base = self.policy.resolve(root)

        def run() -> dict[str, Any]:
            out = []
            pat = pattern.lower()
            cutoff = time.time() - modified_within_days * 86400 if modified_within_days else None
            scanned = 0
            for path, st, is_dir in self.walk(base, max_entries=300_000):
                scanned += 1
                if is_dir != dirs:
                    continue
                name = os.path.basename(path).lower()
                if not fnmatch.fnmatch(name, pat) and pat not in ("*", "") and pat not in name:
                    continue
                if not is_dir and st.st_size < min_size:
                    continue
                if cutoff and st.st_mtime < cutoff:
                    continue
                if contains and not is_dir:
                    if st.st_size > 5_000_000:
                        continue
                    try:
                        with open(path, "rb") as fh:
                            if contains.encode() not in fh.read():
                                continue
                    except OSError:
                        continue
                out.append({"path": path, "size": st.st_size, "size_human": human(st.st_size), "modified": _iso(st.st_mtime),
                            "dir": is_dir})
                if len(out) >= limit:
                    break
            return {"root": str(base), "results": out, "scanned": scanned, "limited": len(out) >= limit}

        return await asyncio.to_thread(run)

    # ------------------------------------------------------------- usage
    async def directory_sizes(self, root: str, depth: int = 1, limit: int = 25) -> dict[str, Any]:
        base = self.policy.resolve(root)
        if shutil.which("du"):
            proc = await asyncio.create_subprocess_exec(
                "du", "-x", "-b", f"--max-depth={depth}", str(base), stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL)
            try:
                out, _ = await asyncio.wait_for(proc.communicate(), timeout=180)
            except asyncio.TimeoutError:
                proc.kill()
                out = b""
            rows = []
            for line in out.decode("utf-8", "replace").splitlines():
                parts = line.split("\t", 1)
                if len(parts) == 2 and parts[0].isdigit():
                    rows.append((int(parts[0]), parts[1]))
            if rows:
                total = next((s for s, p in rows if p == str(base)), sum(s for s, _ in rows))
                children = sorted([r for r in rows if r[1] != str(base)], reverse=True)[:limit]
                return {"root": str(base), "total": total, "total_human": human(total),
                        "entries": [{"path": p, "size": s, "size_human": human(s),
                                     "percent": round(s * 100 / total, 1) if total else 0} for s, p in children]}

        def run() -> dict[str, Any]:
            sizes: dict[str, int] = {}
            total = 0
            for path, st, is_dir in self.walk(base, skip_dirs=set()):
                if is_dir:
                    continue
                total += st.st_blocks * 512 if hasattr(st, "st_blocks") else st.st_size
                rel = os.path.relpath(path, base).split(os.sep)
                key = str(base / rel[0]) if len(rel) > 1 else str(base / rel[0])
                sizes[key] = sizes.get(key, 0) + st.st_size
            top = sorted(sizes.items(), key=lambda x: -x[1])[:limit]
            return {"root": str(base), "total": total, "total_human": human(total),
                    "entries": [{"path": p, "size": s, "size_human": human(s),
                                 "percent": round(s * 100 / total, 1) if total else 0} for p, s in top]}

        return await asyncio.to_thread(run)

    async def large_files(self, root: str, min_size_mb: float = 100, limit: int = 30) -> dict[str, Any]:
        base = self.policy.resolve(root)
        min_bytes = int(min_size_mb * 1024 * 1024)

        def run() -> dict[str, Any]:
            heap: list[tuple[int, str, float]] = []
            scanned = 0
            for path, st, is_dir in self.walk(base, skip_dirs={"proc", "sys"}):
                scanned += 1
                if is_dir or st.st_size < min_bytes:
                    continue
                item = (st.st_size, path, st.st_mtime)
                if len(heap) < limit:
                    heapq.heappush(heap, item)
                else:
                    heapq.heappushpop(heap, item)
            rows = sorted(heap, reverse=True)
            return {"root": str(base), "scanned": scanned, "min_size_mb": min_size_mb,
                    "files": [{"path": p, "size": s, "size_human": human(s), "modified": _iso(m)} for s, p, m in rows]}

        return await asyncio.to_thread(run)

    async def duplicates(self, root: str, min_size_mb: float = 1, limit_groups: int = 50) -> dict[str, Any]:
        base = self.policy.resolve(root)
        min_bytes = max(1, int(min_size_mb * 1024 * 1024))

        def run() -> dict[str, Any]:
            by_size: dict[int, list[str]] = {}
            for path, st, is_dir in self.walk(base):
                if not is_dir and st.st_size >= min_bytes:
                    by_size.setdefault(st.st_size, []).append(path)
            groups = []
            for size, paths in by_size.items():
                if len(paths) < 2:
                    continue
                by_head: dict[str, list[str]] = {}
                for p in paths:
                    h = _hash_file(p, head_only=True)
                    if h:
                        by_head.setdefault(h, []).append(p)
                for cands in by_head.values():
                    if len(cands) < 2:
                        continue
                    by_full: dict[str, list[str]] = {}
                    for p in cands:
                        h = _hash_file(p)
                        if h:
                            by_full.setdefault(h, []).append(p)
                    for h, same in by_full.items():
                        if len(same) > 1:
                            same.sort(key=lambda x: os.path.getmtime(x))
                            groups.append({"hash": h[:16], "size": size, "size_human": human(size), "files": same,
                                           "reclaimable": size * (len(same) - 1),
                                           "reclaimable_human": human(size * (len(same) - 1))})
            groups.sort(key=lambda g: -g["reclaimable"])
            total = sum(g["reclaimable"] for g in groups)
            return {"root": str(base), "groups": groups[:limit_groups], "group_count": len(groups),
                    "reclaimable": total, "reclaimable_human": human(total)}

        return await asyncio.to_thread(run)

    # ---------------------------------------------------- project versions
    async def duplicate_project_versions(self, roots: list[str], name_filter: str = "", depth: int = 4) -> dict[str, Any]:
        bases = [self.policy.resolve(r) for r in roots]

        def norm_name(n: str) -> str:
            s = n.lower()
            s = re.sub(r"\.(zip|tar|tgz|gz|xz|7z)$", "", s)
            s = re.sub(r"[\s_\-.]*(v|ver|version)[\s_\-.]*\d+([._]\d+)*", "", s)
            s = re.sub(r"[\s_\-.]*(main|master|old|backup|bak|copy|new|final|latest|orig|dev|test|\(\d+\)|\d{6,8})\b", "", s)
            s = re.sub(r"[\s_\-.]+os$", "", s)  # "JARVIS-OS" groups with "JARVIS"
            s = re.sub(r"[^a-z0-9]+", "", s)
            return s

        def is_project(path: str) -> bool:
            markers = ("requirements.txt", "pyproject.toml", "package.json", "setup.py", "main.py", "bot.py",
                       "app.py", ".git", "Dockerfile", "docker-compose.yml")
            try:
                names = set(os.listdir(path))
            except OSError:
                return False
            return bool(names & set(markers)) or sum(1 for n in names if n.endswith(".py")) >= 2

        def run() -> dict[str, Any]:
            groups: dict[str, list[dict[str, Any]]] = {}
            for base in bases:
                base_depth = str(base).rstrip("/").count("/")
                for path, st, is_dir in self.walk(base, max_entries=250_000, include_hidden=False):
                    if path.count("/") - base_depth > depth:
                        continue
                    name = os.path.basename(path)
                    archive = (not is_dir) and name.lower().endswith(ARCHIVE_EXT)
                    if not is_dir and not archive:
                        continue
                    if is_dir and not is_project(path):
                        continue
                    key = norm_name(name)
                    if len(key) < 3:
                        continue
                    if name_filter and norm_name(name_filter) not in key:
                        continue
                    groups.setdefault(key, []).append({"path": path, "name": name, "archive": archive,
                                                       "mtime": st.st_mtime})
            result = []
            for key, items in groups.items():
                # drop nested matches (a project inside another member of the group)
                paths = sorted(items, key=lambda x: len(x["path"]))
                kept: list[dict[str, Any]] = []
                for it in paths:
                    if any(it["path"].startswith(k["path"] + "/") for k in kept):
                        continue
                    kept.append(it)
                if len(kept) < 2 and not name_filter:
                    continue
                for it in kept:
                    it["size"] = _dir_size(it["path"]) if not it["archive"] else os.path.getsize(it["path"])
                    it["size_human"] = human(it["size"])
                    it["modified"] = _iso(it["mtime"])
                    it["git_last_commit"] = _git_last_commit(it["path"]) if not it["archive"] else None
                    use = self.in_use(it["path"])
                    it["in_use"], it["in_use_reason"] = use
                kept.sort(key=lambda x: -x["mtime"])
                result.append({"name": key, "versions": kept, "total_size": sum(i["size"] for i in kept),
                               "total_human": human(sum(i["size"] for i in kept))})
            result.sort(key=lambda g: -g["total_size"])
            return {"roots": [str(b) for b in bases], "groups": result}

        return await asyncio.to_thread(run)

    def in_use(self, path: str) -> tuple[bool, str]:
        p = os.path.realpath(path)
        for proc in psutil.process_iter(["pid", "name", "cwd", "cmdline"]):
            try:
                cwd = proc.info.get("cwd") or ""
                if cwd == p or cwd.startswith(p + "/"):
                    return True, f"process {proc.info['name']} (pid {proc.pid}) is running inside it"
                cmd = " ".join(proc.info.get("cmdline") or [])
                if p + "/" in cmd or cmd.endswith(p):
                    return True, f"process {proc.info['name']} (pid {proc.pid}) references it"
            except (psutil.Error, OSError):
                continue
        for prot in self.policy.extra_protected:
            sp = str(prot)
            if p == sp or sp.startswith(p + "/") or p.startswith(sp + "/"):
                return True, f"registered active project ({sp})"
        jh = str(self.policy.jarvis_home)
        ir = str(self.policy.install_root)
        if p in (jh, ir) or jh.startswith(p + "/") or ir.startswith(p + "/"):
            return True, "contains the running JARVIS installation or data"
        try:
            if os.path.isdir(p) and time.time() - _newest_mtime(p) < 3 * 86400:
                return True, "modified within the last 3 days"
        except OSError:
            pass
        return False, ""

    # ----------------------------------------------------- cleanup reports
    async def build_cleanup_report(self, roots: list[str], include: list[str] | None = None,
                                   older_than_days: int = 60, min_size_mb: float = 50) -> dict[str, Any]:
        include = include or ["old_backups", "duplicate_versions", "large_old_files", "duplicates", "caches",
                              "downloads_installers", "trash"]
        items: list[CleanupItem] = []
        seen: set[str] = set()

        def add(item: CleanupItem) -> None:
            if item.path in seen:
                return
            seen.add(item.path)
            chk = self.policy.check_write(item.path, deleting=True)
            if chk.protected or chk.risk.name == "BLOCKED":
                item.protected = True
                item.proposed_action = "keep"
                item.in_use_reason = (item.in_use_reason + "; " if item.in_use_reason else "") + "protected: " + ", ".join(chk.reasons[-2:])
            items.append(item)

        cutoff = time.time() - older_than_days * 86400
        min_bytes = int(min_size_mb * 1024 * 1024)
        bases = [self.policy.resolve(r) for r in roots]

        if "duplicate_versions" in include:
            dv = await self.duplicate_project_versions([str(b) for b in bases])
            for g in dv["groups"]:
                newest = g["versions"][0]
                for v in g["versions"][1:]:
                    used, why = v["in_use"], v["in_use_reason"]
                    add(CleanupItem(path=v["path"], size=v["size"], mtime=v["mtime"], category="duplicate_version",
                                    reason=f"older copy of '{g['name']}' (newest: {newest['path']})",
                                    in_use=used, in_use_reason=why, proposed_action="review" if used else "trash"))

        def scan() -> list[CleanupItem]:
            found: list[CleanupItem] = []
            for base in bases:
                for path, st, is_dir in self.walk(base, max_entries=400_000):
                    name = os.path.basename(path)
                    lname = name.lower()
                    if "old_backups" in include and BACKUP_NAME_RE.search(name) and st.st_mtime < cutoff:
                        if is_dir:
                            size = _dir_size(path)
                        else:
                            size = st.st_size
                        if size >= 1024 * 1024:
                            found.append(CleanupItem(path, size, st.st_mtime, f"backup/old-style name, untouched for {int((time.time() - st.st_mtime) / 86400)} days", "old_backup",
                                                     proposed_action="trash"))
                        continue
                    if is_dir and "caches" in include and name in ("__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"):
                        size = _dir_size(path)
                        if size > 5 * 1024 * 1024:
                            found.append(CleanupItem(path, size, st.st_mtime, "regenerable build cache", "cache", proposed_action="trash"))
                        continue
                    if is_dir:
                        continue
                    if "downloads_installers" in include and "/Downloads/" in path and lname.endswith(INSTALLER_EXT + ARCHIVE_EXT) and st.st_mtime < cutoff:
                        found.append(CleanupItem(path, st.st_size, st.st_mtime, "old installer/archive in Downloads", "download",
                                                 proposed_action="trash"))
                        continue
                    if "large_old_files" in include and st.st_size >= min_bytes and st.st_mtime < cutoff:
                        found.append(CleanupItem(path, st.st_size, st.st_mtime,
                                                 f"large file ({human(st.st_size)}) not modified in {int((time.time() - st.st_mtime) / 86400)} days",
                                                 "large_old_file", proposed_action="review"))
            return found

        for it in await asyncio.to_thread(scan):
            if not any(it.path.startswith(x.path + "/") for x in items):
                used, why = self.in_use(it.path) if it.category in ("old_backup",) else (False, "")
                it.in_use, it.in_use_reason = used, why
                if used:
                    it.proposed_action = "review"
                add(it)

        if "duplicates" in include:
            for base in bases:
                dup = await self.duplicates(str(base), min_size_mb=max(5.0, min_size_mb / 5), limit_groups=40)
                for g in dup["groups"]:
                    keep = g["files"][-1]
                    for f in g["files"][:-1]:
                        try:
                            mt = os.path.getmtime(f)
                        except OSError:
                            continue
                        add(CleanupItem(f, g["size"], mt, f"identical copy of {keep}", "duplicate_file",
                                        proposed_action="review"))

        if "trash" in include:
            trash = Path.home() / ".local/share/Trash"
            if trash.exists():
                size = _dir_size(str(trash))
                if size > 10 * 1024 * 1024:
                    add(CleanupItem(str(trash / "files"), size, time.time(), "items already in Trash still occupy disk space",
                                    "trash", proposed_action="review"))

        # drop items nested inside other items
        items.sort(key=lambda i: len(i.path))
        final: list[CleanupItem] = []
        for it in items:
            if any(it.path.startswith(f.path + "/") for f in final):
                continue
            final.append(it)
        final.sort(key=lambda i: -i.size)
        report_id = uuid.uuid4().hex[:10]
        reclaim = sum(i.size for i in final if i.proposed_action == "trash")
        summary = {"items": len(final), "proposed_trash_bytes": reclaim, "proposed_trash_human": human(reclaim),
                   "review_bytes": sum(i.size for i in final if i.proposed_action == "review"),
                   "total_bytes": sum(i.size for i in final)}
        summary["review_human"] = human(summary["review_bytes"])
        self.db.execute("INSERT INTO cleanup_reports(id, created_at, scope, summary, items, status) VALUES(?,?,?,?,?,?)",
                        (report_id, time.time(), json.dumps([str(b) for b in bases]), json.dumps(summary),
                         json.dumps([i.to_dict() for i in final]), "proposed"))
        return {"report_id": report_id, "summary": summary, "items": [i.to_dict() for i in final[:200]],
                "note": "Nothing has been deleted. Review the items and approve the ones to move to Trash."}

    def get_report(self, report_id: str) -> dict[str, Any] | None:
        row = self.db.query_one("SELECT * FROM cleanup_reports WHERE id=?", (report_id,))
        if not row:
            return None
        for k in ("summary", "items", "scope", "result"):
            if row.get(k):
                try:
                    row[k] = json.loads(row[k])
                except ValueError:
                    pass
        return row

    def list_reports(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self.db.query("SELECT id, created_at, scope, summary, status FROM cleanup_reports ORDER BY created_at DESC LIMIT ?", (limit,))
        for r in rows:
            for k in ("summary", "scope"):
                try:
                    r[k] = json.loads(r[k]) if r.get(k) else r.get(k)
                except ValueError:
                    pass
        return rows

    def free_space(self, path: str) -> int:
        p = Path(path)
        while not p.exists() and p != p.parent:
            p = p.parent
        return psutil.disk_usage(str(p)).free

    def apply_cleanup(self, report_id: str, item_ids: list[str], mode: str = "trash",
                      allow_protected: bool = False) -> dict[str, Any]:
        report = self.get_report(report_id)
        if not report:
            raise ValueError(f"cleanup report {report_id} not found")
        items = {i["id"]: i for i in report["items"]}
        chosen = [items[i] for i in item_ids if i in items]
        if not chosen:
            raise ValueError("none of the requested item ids are in that report")
        mounts: dict[str, int] = {}
        for it in chosen:
            m = _mount_of(it["path"])
            if m not in mounts:
                mounts[m] = psutil.disk_usage(m).free
        results = []
        for it in chosen:
            if it.get("protected") and not allow_protected:
                results.append({"id": it["id"], "path": it["path"], "ok": False, "error": "protected item skipped"})
                continue
            try:
                if mode == "delete":
                    self.delete_permanently(it["path"], allow_protected=allow_protected)
                else:
                    self.trash(it["path"], allow_protected=allow_protected)
                results.append({"id": it["id"], "path": it["path"], "ok": not os.path.exists(it["path"])})
            except Exception as exc:
                results.append({"id": it["id"], "path": it["path"], "ok": False, "error": str(exc)})
        after = {m: psutil.disk_usage(m).free for m in mounts}
        freed = {m: after[m] - mounts[m] for m in mounts}
        outcome = {"mode": mode, "results": results, "succeeded": sum(1 for r in results if r["ok"]),
                   "failed": sum(1 for r in results if not r["ok"]),
                   "free_space_change": {m: {"bytes": v, "human": human(v)} for m, v in freed.items()},
                   "note": ("Files were moved to Trash, which is on the same disk, so space is only released once the "
                            "Trash is emptied." if mode == "trash" else "Files were permanently deleted.")}
        self.db.execute("UPDATE cleanup_reports SET status=?, result=? WHERE id=?",
                        ("applied", json.dumps(outcome), report_id))
        return outcome

    # ------------------------------------------------------- mutations
    def _check_mutation(self, path: str, deleting: bool, allow_protected: bool) -> Path:
        chk = self.policy.check_write(path, deleting=deleting)
        if chk.risk.name == "BLOCKED":
            raise PermissionError("; ".join(chk.reasons))
        if chk.protected and not allow_protected:
            raise PermissionError("protected location (" + ", ".join(chk.reasons) + "); explicit approval with allow_protected is required")
        return chk.path

    def trash(self, path: str, allow_protected: bool = False) -> str:
        p = self._check_mutation(path, True, allow_protected)
        if not os.path.lexists(p):
            raise FileNotFoundError(str(p))
        if shutil.which("gio"):
            import subprocess

            r = subprocess.run(["gio", "trash", "--", str(p)], capture_output=True, text=True, timeout=120)
            if r.returncode == 0 and not os.path.lexists(p):
                return "gio"
        home_trash = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "Trash"
        if os.stat(p).st_dev != os.stat(Path.home()).st_dev:
            uid = os.getuid()
            top = Path(_mount_of(str(p)))
            home_trash = top / f".Trash-{uid}"
        files = home_trash / "files"
        info = home_trash / "info"
        files.mkdir(parents=True, exist_ok=True)
        info.mkdir(parents=True, exist_ok=True)
        base = p.name
        dest = files / base
        n = 1
        while dest.exists() or (info / f"{dest.name}.trashinfo").exists():
            dest = files / f"{base}.{n}"
            n += 1
        (info / f"{dest.name}.trashinfo").write_text(
            f"[Trash Info]\nPath={urllib.parse.quote(str(p))}\nDeletionDate={datetime.now().strftime('%Y-%m-%dT%H:%M:%S')}\n")
        shutil.move(str(p), str(dest))
        return "builtin"

    def delete_permanently(self, path: str, allow_protected: bool = False) -> None:
        p = self._check_mutation(path, True, allow_protected)
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p)
        else:
            p.unlink()

    def move(self, src: str, dst: str, overwrite: bool = False) -> dict[str, Any]:
        s = self._check_mutation(src, False, False)
        d = self._check_mutation(dst, False, False)
        if not s.exists():
            raise FileNotFoundError(str(s))
        if d.is_dir():
            d = d / s.name
        if d.exists() and not overwrite:
            raise FileExistsError(f"destination exists: {d}")
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(s), str(d))
        return {"from": str(s), "to": str(d), "verified": d.exists() and not s.exists()}

    def copy(self, src: str, dst: str, overwrite: bool = False) -> dict[str, Any]:
        s = self.policy.resolve(src)
        d = self._check_mutation(dst, False, False)
        if d.is_dir():
            d = d / s.name
        if d.exists() and not overwrite:
            raise FileExistsError(f"destination exists: {d}")
        if s.is_dir():
            shutil.copytree(s, d, dirs_exist_ok=overwrite)
        else:
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(s, d)
        return {"from": str(s), "to": str(d), "verified": d.exists()}

    def mkdir(self, path: str) -> dict[str, Any]:
        p = self._check_mutation(path, False, False)
        p.mkdir(parents=True, exist_ok=True)
        return {"path": str(p), "verified": p.is_dir()}

    def chmod(self, path: str, mode: str) -> dict[str, Any]:
        p = self._check_mutation(path, False, True)
        if not re.fullmatch(r"[0-7]{3,4}", mode):
            raise ValueError("mode must be octal like 644 or 0755")
        os.chmod(p, int(mode, 8))
        return {"path": str(p), "mode": oct(p.stat().st_mode & 0o7777)}

    # ---------------------------------------------------------- organise
    def plan_organize(self, folder: str, older_than_days: int = 0) -> dict[str, Any]:
        base = self.policy.resolve(folder)
        moves = []
        cutoff = time.time() - older_than_days * 86400
        for e in os.scandir(base):
            if not e.is_file(follow_symlinks=False) or e.name.startswith("."):
                continue
            st = e.stat()
            if older_than_days and st.st_mtime > cutoff:
                continue
            lname = e.name.lower()
            if lname.endswith((".part", ".crdownload", ".tmp")):
                continue
            cat = next((c for c, exts in CATEGORIES.items() if lname.endswith(exts)), "Other")
            moves.append({"from": e.path, "to": str(base / cat / e.name), "category": cat, "size": st.st_size})
        by_cat: dict[str, int] = {}
        for m in moves:
            by_cat[m["category"]] = by_cat.get(m["category"], 0) + 1
        return {"folder": str(base), "moves": moves, "by_category": by_cat}

    def apply_organize(self, moves: list[dict[str, str]]) -> dict[str, Any]:
        done, failed = 0, []
        for m in moves:
            try:
                dest = Path(m["to"])
                if dest.exists():
                    stem, suf = dest.stem, dest.suffix
                    i = 1
                    while dest.exists():
                        dest = dest.with_name(f"{stem} ({i}){suf}")
                        i += 1
                self.move(m["from"], str(dest))
                done += 1
            except Exception as exc:
                failed.append({"from": m.get("from"), "error": str(exc)})
        return {"moved": done, "failed": failed}


def _hash_file(path: str, head_only: bool = False) -> str | None:
    h = hashlib.blake2b(digest_size=20)
    try:
        with open(path, "rb") as fh:
            if head_only:
                h.update(fh.read(65536))
            else:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def _dir_size(path: str, max_entries: int = 500_000) -> int:
    total = 0
    count = 0
    stack = [path]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    count += 1
                    if count > max_entries:
                        return total
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        stack.append(e.path)
                    elif stat.S_ISREG(st.st_mode):
                        total += st.st_size
        except OSError:
            continue
    return total


def _newest_mtime(path: str, limit: int = 3000) -> float:
    newest = os.path.getmtime(path)
    count = 0
    for root, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            count += 1
            if count > limit:
                return newest
            try:
                newest = max(newest, os.path.getmtime(os.path.join(root, f)))
            except OSError:
                pass
    return newest


def _git_last_commit(path: str) -> str | None:
    head = Path(path) / ".git" / "logs" / "HEAD"
    try:
        last = head.read_text(errors="replace").strip().splitlines()[-1]
        parts = last.split("\t", 1)[0].split()
        ts = int(parts[-2])
        return _iso(ts)
    except (OSError, IndexError, ValueError):
        return None


def _mount_of(path: str) -> str:
    p = os.path.realpath(path)
    while not os.path.ismount(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return p
