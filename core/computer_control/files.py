"""File management: safe operations with a recycle bin, organisation, duplicate /
large / temp file detection, storage analysis and an undoable operation history."""
from __future__ import annotations

import hashlib
import os
import shutil
import time
import zipfile
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree

from backend.services import kv
from core.config import settings
from core.events import bus
from database.db import db, now

CATEGORIES = {
    "Images": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg", ".heic", ".tiff"},
    "Videos": {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".m4v"},
    "Audio": {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".opus"},
    "Documents": {".pdf", ".doc", ".docx", ".odt", ".txt", ".md", ".rtf", ".xls", ".xlsx", ".ods", ".csv",
                  ".ppt", ".pptx", ".odp", ".epub"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".xz", ".bz2", ".tgz", ".zst"},
    "Installers": {".deb", ".rpm", ".appimage", ".run", ".pkg", ".exe", ".msi", ".iso", ".img"},
    "Code": {".py", ".js", ".ts", ".html", ".css", ".json", ".sh", ".c", ".cpp", ".h", ".go", ".rs", ".java",
             ".yml", ".yaml", ".toml", ".sql"},
}
TEMP_PATTERNS = (".part", ".crdownload", ".tmp", ".temp", "~", ".swp", ".bak", ".old", ".log")
TEMP_DIRS = ("__pycache__", ".pytest_cache", ".mypy_cache", ".cache", "node_modules/.cache")
PROTECTED_NAMES = {".git", ".ssh", ".gnupg", ".env", ".config", ".local", "persistence.conf"}


class PathNotAllowed(PermissionError):
    pass


def _roots() -> list[Path]:
    return [Path(r).expanduser().resolve() for r in kv.get("allowed_roots", ["~"])] + [settings.data_dir.resolve()]


def _expand(path: str) -> Path:
    p = Path(os.path.expandvars(str(path))).expanduser()
    if not p.is_absolute():
        p = Path.home() / p
    return p.resolve()


def outside_roots(path: str | None) -> bool:
    """True when ``path`` is outside the owner's everyday folders (home by default): changing it is privileged
    (approved on the desktop or with Face ID)."""
    if not path:
        return False
    p = _expand(path)
    return not any(p == r or r in p.parents for r in _roots())


def resolve(path: str) -> Path:
    """Expand a path. Any path the JARVIS user can reach is allowed – Linux's own permissions still apply (a
    'Permission denied' is reported as such). Changes outside the owner's folders are gated by the file tools'
    risk rules (privileged approval), not refused here."""
    return _expand(path)


def _record(op: str, src: Path | None, dst: Path | None, recycle: Path | None = None, size: int = 0) -> int:
    oid = db.insert("file_ops", op=op, src=str(src) if src else None, dst=str(dst) if dst else None,
                    recycle_path=str(recycle) if recycle else None, size=size, created_at=now())
    bus.publish("files.op", {"id": oid, "op": op, "src": str(src) if src else None, "dst": str(dst) if dst else None})
    return oid


def _unique(dst: Path) -> Path:
    if not dst.exists():
        return dst
    stem, suf, i = dst.stem, dst.suffix, 1
    while (cand := dst.with_name(f"{stem} ({i}){suf}")).exists():
        i += 1
    return cand


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


# ------------------------------------------------------------------ basic ops
def list_dir(path: str = "~", show_hidden: bool = False) -> dict:
    p = resolve(path)
    if not p.is_dir():
        raise NotADirectoryError(str(p))
    items = []
    for e in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        if not show_hidden and e.name.startswith("."):
            continue
        try:
            st = e.stat()
            items.append({"name": e.name, "path": str(e), "dir": e.is_dir(), "size": st.st_size,
                          "modified": st.st_mtime})
        except OSError:
            continue
    return {"path": str(p), "parent": str(p.parent), "items": items[:1000], "count": len(items)}


def create_folder(path: str) -> dict:
    p = resolve(path)
    p.mkdir(parents=True, exist_ok=True)
    _record("mkdir", None, p)
    return {"created": str(p)}


def copy(src: str, dst: str) -> dict:
    s, d = resolve(src), resolve(dst)
    if d.is_dir():
        d = d / s.name
    d = _unique(d)
    if s.is_dir():
        shutil.copytree(s, d)
    else:
        shutil.copy2(s, d)
    _record("copy", s, d)
    return {"copied": str(s), "to": str(d)}


def move(src: str, dst: str) -> dict:
    s, d = resolve(src), resolve(dst)
    if s.name in PROTECTED_NAMES:
        raise PermissionError(f"{s.name} is protected")
    if d.is_dir():
        d = d / s.name
    d = _unique(d)
    d.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(s), str(d))
    _record("move", s, d)
    return {"moved": str(s), "to": str(d)}


def rename(path: str, new_name: str) -> dict:
    if "/" in new_name or new_name in ("", ".", ".."):
        raise ValueError("new_name must be a plain file name")
    s = resolve(path)
    d = _unique(s.with_name(new_name))
    s.rename(d)
    _record("rename", s, d)
    return {"renamed": str(s), "to": str(d)}


def recycle(path: str) -> dict:
    """Reversible delete: move into JARVIS's recycle bin."""
    s = resolve(path)
    if s.name in PROTECTED_NAMES or s == Path.home():
        raise PermissionError(f"{s} is protected")
    size = dir_size(s) if s.is_dir() else s.stat().st_size
    dest = settings.recycle_dir / f"{int(time.time() * 1000)}-{s.name}"
    shutil.move(str(s), str(dest))
    oid = _record("recycle", s, None, dest, size)
    return {"recycled": str(s), "op_id": oid, "size": human(size), "undo": f"undo_file_op {oid}"}


def delete_permanently(path: str) -> dict:
    s = resolve(path)
    if s.name in PROTECTED_NAMES or s == Path.home():
        raise PermissionError(f"{s} is protected")
    size = dir_size(s) if s.is_dir() else s.stat().st_size
    if s.is_dir():
        shutil.rmtree(s)
    else:
        s.unlink()
    _record("delete", s, None, None, size)
    return {"deleted": str(s), "size": human(size)}


def undo(op_id: int) -> dict:
    op = db.one("SELECT * FROM file_ops WHERE id=?", (op_id,))
    if not op:
        raise KeyError("Unknown file operation")
    if op["undone"]:
        raise ValueError("Already undone")
    kind = op["op"]
    if kind == "recycle":
        dst = _unique(Path(op["src"]))
        shutil.move(op["recycle_path"], str(dst))
        result = {"restored": str(dst)}
    elif kind in ("move", "rename"):
        back = _unique(Path(op["src"]))
        shutil.move(op["dst"], str(back))
        result = {"moved_back": str(back)}
    elif kind == "copy":
        p = Path(op["dst"])
        dest = settings.recycle_dir / f"{int(time.time() * 1000)}-{p.name}"
        shutil.move(str(p), str(dest))
        result = {"recycled_copy": str(p)}
    elif kind == "edit":                               # Developer Studio save: put the previous version back
        p = Path(op["dst"])
        if p.exists():
            keep = settings.recycle_dir / f"{int(time.time() * 1000)}-{p.name}"
            shutil.copy2(p, keep)
        shutil.copy2(op["recycle_path"], p)
        result = {"restored_previous_version": str(p)}
    elif kind == "create":
        p = Path(op["dst"])
        dest = settings.recycle_dir / f"{int(time.time() * 1000)}-{p.name}"
        shutil.move(str(p), str(dest))
        result = {"recycled_new_file": str(p)}
    elif kind == "mkdir":
        Path(op["dst"]).rmdir()
        result = {"removed_empty_folder": op["dst"]}
    else:
        raise ValueError(f"Operation '{kind}' cannot be undone")
    db.execute("UPDATE file_ops SET undone=1 WHERE id=?", (op_id,))
    bus.publish("files.op", {"id": op_id, "op": "undo"})
    return result


def history(limit: int = 100) -> list[dict]:
    return db.query("SELECT * FROM file_ops ORDER BY id DESC LIMIT ?", (limit,))


def empty_recycle(older_than_days: int = 30) -> dict:
    cutoff = time.time() - older_than_days * 86400
    freed, n = 0, 0
    for e in settings.recycle_dir.iterdir():
        if e.stat().st_mtime < cutoff:
            freed += dir_size(e) if e.is_dir() else e.stat().st_size
            shutil.rmtree(e) if e.is_dir() else e.unlink()
            n += 1
    return {"removed": n, "freed": human(freed)}


# ------------------------------------------------------------------ search / read
def search(query: str, root: str = "~", limit: int = 100, max_seconds: float = 20) -> list[dict]:
    base = resolve(root)
    q = query.lower()
    out, deadline = [], time.time() + max_seconds
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in ("node_modules", "__pycache__", "venv", ".venv")]
        for name in dirnames + filenames:
            if q in name.lower():
                full = Path(dirpath) / name
                out.append({"path": str(full), "dir": full.is_dir()})
                if len(out) >= limit:
                    return out
        if time.time() > deadline:
            out.append({"note": f"search stopped after {max_seconds}s"})
            break
    return out


def read_document(path: str, max_chars: int = 20000) -> dict:
    p = resolve(path)
    suf = p.suffix.lower()
    if suf == ".pdf":
        if shutil.which("pdftotext"):
            import subprocess
            text = subprocess.run(["pdftotext", "-layout", str(p), "-"], capture_output=True, text=True,
                                  timeout=60).stdout
        else:
            raise RuntimeError("pdftotext (poppler-utils) is not installed")
    elif suf in (".docx", ".odt"):
        with zipfile.ZipFile(p) as z:
            xml = z.read("word/document.xml" if suf == ".docx" else "content.xml")
        text = " ".join(t for t in ElementTree.fromstring(xml).itertext())
    else:
        if p.stat().st_size > 20_000_000:
            raise ValueError("File too large to read")
        text = p.read_text(errors="replace")
    return {"path": str(p), "chars": len(text), "text": text[:max_chars], "truncated": len(text) > max_chars}


# ------------------------------------------------------------------ analysis
def dir_size(p: Path, max_seconds: float = 30) -> int:
    total, deadline = 0, time.time() + max_seconds
    for dirpath, dirnames, filenames in os.walk(p, onerror=lambda e: None):
        for f in filenames:
            try:
                total += os.lstat(os.path.join(dirpath, f)).st_size
            except OSError:
                pass
        if time.time() > deadline:
            break
    return total


def storage_overview() -> dict:
    disks = []
    import psutil
    for part in psutil.disk_partitions(all=False):
        if part.fstype in ("squashfs", "iso9660", "tmpfs", "devtmpfs") or part.mountpoint.startswith("/snap"):
            continue
        try:
            u = psutil.disk_usage(part.mountpoint)
        except OSError:
            continue
        disks.append({"mount": part.mountpoint, "device": part.device, "fstype": part.fstype, "total": u.total,
                      "used": u.used, "free": u.free, "percent": u.percent})
    root = psutil.disk_usage("/")
    if not any(d["mount"] == "/" for d in disks):
        disks.insert(0, {"mount": "/", "device": "overlay", "fstype": "overlay", "total": root.total,
                         "used": root.used, "free": root.free, "percent": root.percent})
    return {"disks": disks}


def analyse(path: str = "~", max_seconds: float = 60) -> dict:
    """Size of each child of ``path`` (time-bounded – slow disks stay responsive)."""
    base = resolve(path)
    deadline = time.time() + max_seconds
    children = []
    for e in base.iterdir():
        if time.time() > deadline:
            break
        try:
            size = dir_size(e, max(1, deadline - time.time())) if e.is_dir() and not e.is_symlink() else e.lstat().st_size
        except OSError:
            continue
        children.append({"name": e.name, "path": str(e), "dir": e.is_dir(), "size": size, "human": human(size)})
    children.sort(key=lambda x: -x["size"])
    return {"path": str(base), "children": children[:60], "complete": time.time() <= deadline}


def _walk_files(base: Path, deadline: float, skip_hidden: bool = True):
    for dirpath, dirnames, filenames in os.walk(base, onerror=lambda e: None):
        dirnames[:] = [d for d in dirnames if not (skip_hidden and d.startswith(".")) and d not in
                       ("node_modules", "venv", ".venv", "__pycache__", "site-packages", ".git")]
        for f in filenames:
            yield Path(dirpath) / f
        if time.time() > deadline:
            return


def large_files(root: str = "~", min_mb: int = 200, limit: int = 50, max_seconds: float = 60) -> list[dict]:
    base, deadline = resolve(root), time.time() + max_seconds
    out = []
    for f in _walk_files(base, deadline, skip_hidden=False):
        try:
            s = f.lstat().st_size
        except OSError:
            continue
        if s >= min_mb * 1024 * 1024:
            out.append({"path": str(f), "size": s, "human": human(s), "modified": f.lstat().st_mtime})
    return sorted(out, key=lambda x: -x["size"])[:limit]


def _hash(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while b := fh.read(chunk):
            h.update(b)
    return h.hexdigest()


def duplicates(root: str = "~/Downloads", min_kb: int = 64, max_seconds: float = 120) -> dict:
    base, deadline = resolve(root), time.time() + max_seconds
    by_size: dict[int, list[Path]] = defaultdict(list)
    for f in _walk_files(base, deadline):
        try:
            if f.is_symlink():
                continue
            s = f.stat().st_size
        except OSError:
            continue
        if s >= min_kb * 1024:
            by_size[s].append(f)
    groups, recoverable = [], 0
    for size, files in by_size.items():
        if len(files) < 2 or time.time() > deadline:
            continue
        by_hash: dict[str, list[Path]] = defaultdict(list)
        for f in files:
            try:
                by_hash[_hash(f)].append(f)
            except OSError:
                pass
        for h, same in by_hash.items():
            if len(same) > 1:
                same.sort(key=lambda p: (len(p.name), p.stat().st_mtime))  # keep shortest/oldest name
                groups.append({"hash": h[:16], "size": size, "human": human(size), "keep": str(same[0]),
                               "duplicates": [str(p) for p in same[1:]]})
                recoverable += size * (len(same) - 1)
    groups.sort(key=lambda g: -g["size"] * len(g["duplicates"]))
    return {"root": str(base), "groups": groups, "recoverable": recoverable, "recoverable_human": human(recoverable),
            "complete": time.time() <= deadline}


def temp_files(root: str = "~", max_seconds: float = 60) -> dict:
    base, deadline = resolve(root), time.time() + max_seconds
    found, total = [], 0
    for dirpath, dirnames, filenames in os.walk(base, onerror=lambda e: None):
        for d in list(dirnames):
            if d in ("__pycache__", ".pytest_cache", ".mypy_cache"):
                p = Path(dirpath) / d
                s = dir_size(p, 5)
                found.append({"path": str(p), "size": s, "kind": "cache-dir"})
                total += s
                dirnames.remove(d)
            elif d.startswith(".") or d in ("node_modules", ".git"):
                dirnames.remove(d)
        for f in filenames:
            if f.endswith((".part", ".crdownload", ".tmp", ".swp")) or f.endswith("~"):
                p = Path(dirpath) / f
                try:
                    s = p.lstat().st_size
                except OSError:
                    continue
                found.append({"path": str(p), "size": s, "kind": "temp-file"})
                total += s
        if time.time() > deadline:
            break
    return {"items": found[:300], "total": total, "total_human": human(total)}


def organise_plan(path: str = "~/Downloads") -> dict:
    """Propose moving loose files into category folders. Nothing is moved here."""
    base = resolve(path)
    moves = []
    for e in base.iterdir():
        if e.is_dir() or e.name.startswith("."):
            continue
        suf = e.suffix.lower()
        cat = next((c for c, exts in CATEGORIES.items() if suf in exts), "Other" if suf else None)
        if cat:
            moves.append({"src": str(e), "dst": str(base / cat / e.name), "category": cat})
    summary = defaultdict(int)
    for m in moves:
        summary[m["category"]] += 1
    return {"path": str(base), "moves": moves, "summary": dict(summary), "count": len(moves)}


def organise_apply(path: str = "~/Downloads") -> dict:
    plan = organise_plan(path)
    done, errors = [], []
    for m in plan["moves"]:
        try:
            done.append(move(m["src"], str(Path(m["dst"]).parent)))
        except Exception as exc:
            errors.append({"src": m["src"], "error": str(exc)})
    return {"moved": len(done), "errors": errors, "summary": plan["summary"],
            "note": "Every move is in the file history and can be undone."}


def cleanup_recommendations(root: str = "~") -> dict:
    dl = kv.get("downloads_dir", "~/Downloads")
    recs = []
    try:
        d = duplicates(dl, max_seconds=60)
        if d["groups"]:
            recs.append({"kind": "duplicates", "title": f"{sum(len(g['duplicates']) for g in d['groups'])} duplicate files in {dl}",
                         "recoverable": d["recoverable"], "human": d["recoverable_human"],
                         "items": [p for g in d["groups"] for p in g["duplicates"]][:200]})
    except Exception as exc:
        recs.append({"kind": "error", "title": f"Duplicate scan failed: {exc}"})
    t = temp_files(root, max_seconds=40)
    if t["items"]:
        recs.append({"kind": "temp", "title": f"{len(t['items'])} temporary/cache items", "recoverable": t["total"],
                     "human": t["total_human"], "items": [i["path"] for i in t["items"]][:200]})
    old_cut = time.time() - 90 * 86400
    try:
        old = [{"path": str(e), "size": e.stat().st_size} for e in resolve(dl).iterdir()
               if e.is_file() and e.stat().st_mtime < old_cut]
        if old:
            tot = sum(o["size"] for o in old)
            recs.append({"kind": "old-downloads", "title": f"{len(old)} downloads older than 90 days", "recoverable": tot,
                         "human": human(tot), "items": [o["path"] for o in old][:200]})
    except OSError:
        pass
    big = large_files(root, min_mb=500, max_seconds=40)
    if big:
        recs.append({"kind": "large", "title": f"{len(big)} files over 500 MB (review manually)",
                     "recoverable": sum(b["size"] for b in big), "human": human(sum(b["size"] for b in big)),
                     "items": [b["path"] for b in big]})
    rb = dir_size(settings.recycle_dir, 10)
    if rb:
        recs.append({"kind": "recycle", "title": "JARVIS recycle bin", "recoverable": rb, "human": human(rb), "items": []})
    return {"recommendations": recs, "note": "Nothing is deleted automatically. Approve items to move them to the recycle bin."}


# ------------------------------------------------------------------ File Commander (stage 4)
import grp  # noqa: E402
import mimetypes  # noqa: E402
import pwd  # noqa: E402
import stat as _stat  # noqa: E402
import tarfile  # noqa: E402

ARCHIVE_EXTS = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")


def places() -> list[dict]:
    """Quick places for the commander: the usual home folders that exist, the system root and mounted drives."""
    home = Path.home()
    out = [{"name": "Home", "path": str(home), "icon": "⌂"}]
    for name, icon in (("Desktop", "▭"), ("Documents", "▤"), ("Downloads", "↓"), ("Pictures", "▣"), ("Music", "♪"), ("Videos", "▶")):
        if (home / name).is_dir():
            out.append({"name": name, "path": str(home / name), "icon": icon})
    out.append({"name": "Computer (/)", "path": "/", "icon": "⌘"})
    for base in (Path("/media") / home.name, Path("/run/media") / home.name, Path("/mnt")):
        try:
            for d in sorted(base.iterdir()):
                if d.is_dir() and os.path.ismount(d):
                    out.append({"name": d.name, "path": str(d), "icon": "⛁", "drive": True})
        except OSError:
            pass
    out.append({"name": "JARVIS recycle bin", "path": str(settings.recycle_dir), "icon": "♻"})
    return out


def info(path: str, max_seconds: float = 10) -> dict:
    p = resolve(path)
    st = p.lstat()
    try:
        owner = pwd.getpwuid(st.st_uid).pw_name
    except KeyError:
        owner = str(st.st_uid)
    try:
        group = grp.getgrgid(st.st_gid).gr_name
    except KeyError:
        group = str(st.st_gid)
    out = {"path": str(p), "name": p.name or str(p), "dir": p.is_dir(), "symlink": p.is_symlink(),
           "target": os.readlink(p) if p.is_symlink() else None, "permissions": _stat.filemode(st.st_mode),
           "octal": oct(st.st_mode & 0o7777), "owner": owner, "group": group, "modified": st.st_mtime,
           "accessed": st.st_atime, "changed": st.st_ctime, "writable": os.access(p, os.W_OK),
           "mime": None if p.is_dir() else (mimetypes.guess_type(p.name)[0] or "application/octet-stream")}
    if p.is_dir():
        deadline, size, files_n, dirs_n, complete = time.time() + max_seconds, 0, 0, 0, True
        for dirpath, dirnames, filenames in os.walk(p):
            dirs_n += len(dirnames)
            for f in filenames:
                files_n += 1
                try:
                    size += os.lstat(os.path.join(dirpath, f)).st_size
                except OSError:
                    pass
            if time.time() > deadline:
                complete = False
                break
        out.update(size=size, files=files_n, folders=dirs_n, complete=complete)
    else:
        out["size"] = st.st_size
    out["human"] = human(out["size"])
    return out


def _archive_kind(p: Path) -> str | None:
    n = p.name.lower()
    if n.endswith(".zip"):
        return "zip"
    return "tar" if n.endswith(ARCHIVE_EXTS) else None


def compress(paths: list[str], dest: str, fmt: str = "zip") -> dict:
    """Pack files/folders into a new archive (never overwrites; undo moves the archive to the recycle bin)."""
    if not paths:
        raise ValueError("Nothing to compress")
    srcs = [resolve(x) for x in paths]
    for s in srcs:
        if not s.exists():
            raise FileNotFoundError(str(s))
    fmt = "tar.gz" if fmt in ("tar.gz", "tgz", "tar") else "zip"
    d = resolve(dest)
    suffix = ".zip" if fmt == "zip" else ".tar.gz"
    if d.is_dir():
        d = d / ((srcs[0].name if len(srcs) == 1 else "Archive") + suffix)
    if d.exists():                                 # "x (1).tar.gz", not "x.tar (1).gz"
        stem = d.name[: -len(suffix)] if d.name.endswith(suffix) else d.stem
        tail = suffix if d.name.endswith(suffix) else d.suffix
        i = 1
        while (cand := d.with_name(f"{stem} ({i}){tail}")).exists():
            i += 1
        d = cand
    if fmt == "zip":
        with zipfile.ZipFile(d, "w", zipfile.ZIP_DEFLATED) as z:
            for s in srcs:
                if s.is_dir():
                    for dirpath, _dirs, fnames in os.walk(s):
                        for f in fnames:
                            full = Path(dirpath) / f
                            if not full.is_symlink():
                                z.write(full, str(full.relative_to(s.parent)))
                else:
                    z.write(s, s.name)
    else:
        with tarfile.open(d, "w:gz") as t:
            for s in srcs:
                t.add(s, arcname=s.name)
    size = d.stat().st_size
    _record("copy", srcs[0], d, size=size)
    return {"archive": str(d), "size": human(size), "items": len(srcs)}


def extract(archive: str, dest: str | None = None) -> dict:
    """Unpack into a NEW folder next to the archive (or inside ``dest``). Members that would land outside that folder
    (absolute paths, '..', links pointing out, devices) are refused, and the unpacked size must fit on the disk."""
    a = resolve(archive)
    kind = _archive_kind(a)
    if not kind or not a.is_file():
        raise ValueError(f"{a.name} is not a supported archive ({', '.join(ARCHIVE_EXTS)})")
    base = resolve(dest) if dest else a.parent
    stem = a.name
    for ext in sorted(ARCHIVE_EXTS, key=len, reverse=True):
        if stem.lower().endswith(ext):
            stem = stem[: -len(ext)]
            break
    out = _unique(base / (stem or "extracted"))
    free = shutil.disk_usage(base).free
    if kind == "zip":
        with zipfile.ZipFile(a) as z:
            infos = z.infolist()
            total = sum(i.file_size for i in infos)
            if total > free * 0.9:
                raise ValueError(f"Unpacked size {human(total)} doesn't fit ({human(free)} free)")
            for i in infos:
                target = (out / i.filename).resolve()
                if not (target == out.resolve() or out.resolve() in target.parents) or i.filename.startswith("/"):
                    raise PermissionError(f"Refused: '{i.filename}' would be written outside the folder")
                if _stat.S_ISLNK(i.external_attr >> 16):
                    raise PermissionError(f"Refused: '{i.filename}' is a symbolic link")
            out.mkdir(parents=True)
            z.extractall(out)
    else:
        with tarfile.open(a) as t:
            members = t.getmembers()
            total = sum(m.size for m in members)
            if total > free * 0.9:
                raise ValueError(f"Unpacked size {human(total)} doesn't fit ({human(free)} free)")
            out.mkdir(parents=True)
            try:
                t.extractall(out, filter="data")       # refuses absolute/'..' paths, outside links and devices
            except tarfile.FilterError as exc:
                shutil.rmtree(out, ignore_errors=True)
                raise PermissionError(f"Refused: {exc}") from exc
    _record("copy", a, out, size=total)
    return {"extracted_to": str(out), "items": len(infos) if kind == "zip" else len(members), "size": human(total)}
