"""Digital Forensics Centre – read-only examination of files, with evidence organisation and chain-of-custody.

Every operation here READS the target and never modifies it (hashing, file identification, metadata, printable
strings, signature scanning, directory integrity baselines). Originals are preserved by construction; there is no code
path that writes to, moves or deletes an examined file. Targets are restricted to paths inside the owner's home
directory, resolved with symlinks followed, so nothing outside it can be read.

Wraps tools already installed on the box (exiftool, binwalk, `file`) with graceful fallbacks, plus pure-Python hashing
and strings. Evidence is organised into cases; each evidence item records the path, size and SHA-256 at collection
time (a simple chain of custody), and a Markdown report can be exported. Heavy disk-image forensics is intentionally
out of scope on this box."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from database.db import db, now

CHUNK = 1 << 20
STRINGS_CAP = 4000
PROC_TIMEOUT = 120


class ForensicsError(Exception):
    """A bad request or a refused forensic operation."""


# ----------------------------------------------------------------------------- path safety (read-only, home only)
def _home() -> Path:
    return Path.home().resolve()


def _safe_path(p: str, *, must_be_file: bool = True) -> Path:
    if not (p or "").strip():
        raise ForensicsError("A file path is required.")
    path = Path(os.path.expanduser(p.strip())).resolve()
    home = _home()
    if path != home and home not in path.parents:
        raise ForensicsError("For safety, forensic tools only read files inside your home directory.")
    if not path.exists():
        raise ForensicsError(f"No such path: {path}")
    if must_be_file and not path.is_file():
        raise ForensicsError(f"Not a file: {path}")
    return path


def _run(argv: list[str]) -> tuple[int, str]:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=PROC_TIMEOUT, check=False)
    except FileNotFoundError:
        raise ForensicsError(f"{argv[0]} is not installed.")
    except subprocess.TimeoutExpired:
        return 124, "[timed out]"
    return p.returncode, (p.stdout or "") + (("\n" + p.stderr) if p.stderr else "")


# ----------------------------------------------------------------------------- read-only examinations
def hashes(path: str) -> dict:
    f = _safe_path(path)
    md5, sha1, sha256 = hashlib.md5(), hashlib.sha1(), hashlib.sha256()
    size = 0
    with f.open("rb") as fh:
        while chunk := fh.read(CHUNK):
            size += len(chunk)
            md5.update(chunk); sha1.update(chunk); sha256.update(chunk)
    return {"path": str(f), "size": size, "md5": md5.hexdigest(), "sha1": sha1.hexdigest(),
            "sha256": sha256.hexdigest()}


def identify(path: str) -> dict:
    f = _safe_path(path)
    out = {"path": str(f), "size": f.stat().st_size}
    if shutil.which("file"):
        _, desc = _run(["file", "-b", str(f)])
        _, mime = _run(["file", "-b", "--mime-type", str(f)])
        out["type"] = desc.strip()
        out["mime"] = mime.strip()
    else:
        out["type"] = f.suffix or "unknown"
        out["mime"] = "application/octet-stream"
    return out


def metadata(path: str) -> dict:
    f = _safe_path(path)
    if shutil.which("exiftool"):
        rc, raw = _run(["exiftool", "-s", "-G", str(f)])
        if rc == 0:
            meta = {}
            for ln in raw.splitlines():
                if ":" in ln:
                    k, v = ln.split(":", 1)
                    meta[k.strip()] = v.strip()
            return {"path": str(f), "tool": "exiftool", "metadata": meta}
    st = f.stat()
    return {"path": str(f), "tool": "stat", "metadata": {
        "Size": st.st_size, "Modified": time.ctime(st.st_mtime), "Accessed": time.ctime(st.st_atime),
        "Changed": time.ctime(st.st_ctime), "Mode": oct(st.st_mode)}}


def strings(path: str, min_len: int = 4, limit: int = STRINGS_CAP) -> dict:
    f = _safe_path(path)
    min_len = max(2, min(int(min_len or 4), 20))
    limit = max(1, min(int(limit or STRINGS_CAP), STRINGS_CAP))
    pat = re.compile(rb"[\x20-\x7e]{%d,}" % min_len)
    found: list[str] = []
    with f.open("rb") as fh:
        data = fh.read(16 << 20)                     # cap at 16 MB read for strings
    for m in pat.finditer(data):
        found.append(m.group().decode("ascii", "replace"))
        if len(found) >= limit:
            break
    return {"path": str(f), "count": len(found), "truncated": len(found) >= limit, "strings": found}


def scan(path: str) -> dict:
    """binwalk signature scan – read-only (no extraction, so evidence is never altered)."""
    f = _safe_path(path)
    if not shutil.which("binwalk"):
        raise ForensicsError("binwalk is not installed.")
    rc, out = _run(["binwalk", str(f)])             # NOTE: no -e / --dd, read-only on purpose
    return {"path": str(f), "status": "ok" if rc == 0 else "error", "signatures": out[:20000]}


# ----------------------------------------------------------------------------- directory integrity monitoring
def baseline(root: str) -> dict:
    d = _safe_path(root, must_be_file=False)
    if not d.is_dir():
        raise ForensicsError("Integrity baselines are taken over a directory.")
    manifest = {}
    count = 0
    for p in sorted(d.rglob("*")):
        if p.is_file() and not p.is_symlink():
            try:
                sha = hashlib.sha256(p.read_bytes()).hexdigest() if p.stat().st_size < (64 << 20) else "(too large)"
            except OSError:
                continue
            manifest[str(p.relative_to(d))] = sha
            count += 1
            if count >= 20000:
                break
    import json
    bid = db.insert("forensics_baselines", root=str(d), manifest=json.dumps(manifest), file_count=count,
                    created_at=now())
    return {"baseline_id": bid, "root": str(d), "file_count": count}


def verify(root: str) -> dict:
    d = _safe_path(root, must_be_file=False)
    row = db.one("SELECT * FROM forensics_baselines WHERE root=? ORDER BY id DESC LIMIT 1", (str(d),))
    if not row:
        raise ForensicsError("No integrity baseline recorded for this directory yet. Take one first.")
    import json
    old = json.loads(row["manifest"])
    changed, removed = [], []
    current = {}
    for p in d.rglob("*"):
        if p.is_file() and not p.is_symlink():
            try:
                current[str(p.relative_to(d))] = hashlib.sha256(p.read_bytes()).hexdigest() \
                    if p.stat().st_size < (64 << 20) else "(too large)"
            except OSError:
                continue
    for rel, sha in old.items():
        if rel not in current:
            removed.append(rel)
        elif current[rel] != sha:
            changed.append(rel)
    added = [rel for rel in current if rel not in old]
    return {"root": str(d), "baseline_id": row["id"], "baseline_at": row["created_at"],
            "changed": changed[:500], "added": added[:500], "removed": removed[:500],
            "unchanged": len(old) - len(changed) - len(removed),
            "intact": not (changed or added or removed)}


# ----------------------------------------------------------------------------- cases, evidence, report
def create_case(name: str, principal, notes: str = "") -> dict:
    name = (name or "").strip()[:200]
    if not name:
        raise ForensicsError("A case name is required.")
    cid = db.insert("forensics_cases", name=name, notes=(notes or "").strip()[:2000], status="open",
                    requested_by=getattr(principal, "username", "system"), created_at=now(), updated_at=now())
    return case(cid)


def list_cases(limit: int = 50) -> list[dict]:
    rows = db.query("SELECT * FROM forensics_cases ORDER BY id DESC LIMIT ?", (limit,))
    for r in rows:
        r["evidence_count"] = (db.one("SELECT COUNT(*) c FROM forensics_evidence WHERE case_id=?",
                                      (r["id"],)) or {}).get("c", 0)
    return rows


def case(cid: int) -> dict:
    c = db.one("SELECT * FROM forensics_cases WHERE id=?", (cid,))
    if not c:
        raise ForensicsError(f"No such forensic case #{cid}.")
    c["evidence"] = db.query("SELECT * FROM forensics_evidence WHERE case_id=? ORDER BY id DESC", (cid,))
    return c


def add_evidence(cid: int, path: str, principal, note: str = "") -> dict:
    if not db.one("SELECT id FROM forensics_cases WHERE id=?", (cid,)):
        raise ForensicsError(f"No such forensic case #{cid}.")
    hv = hashes(path)                                # also validates the path (read-only)
    ident = identify(path)
    db.insert("forensics_evidence", case_id=cid, path=hv["path"], size=hv["size"], sha256=hv["sha256"],
              md5=hv["md5"], file_type=ident.get("type", ""), note=(note or "").strip()[:1000],
              requested_by=getattr(principal, "username", "system"), collected_at=now())
    db.update("forensics_cases", cid, updated_at=now())
    return case(cid)


def report(cid: int) -> str:
    c = case(cid)
    ts = lambda t: time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(t)) if t else "—"
    lines = [f"# Forensic case — {c['name']}", "", f"*Status:* {c['status']}  ",
             f"*Opened:* {ts(c['created_at'])}  ·  *Examiner:* {c['requested_by']}", ""]
    if c["notes"]:
        lines += ["## Notes", "", c["notes"], ""]
    lines += ["## Evidence (chain of custody)", "",
              "> All items were examined read-only; originals were not modified.", ""]
    if not c["evidence"]:
        lines += ["_No evidence collected yet._", ""]
    for e in c["evidence"]:
        lines += [f"### {Path(e['path']).name}",
                  f"- Path: `{e['path']}`",
                  f"- Type: {e['file_type'] or '—'}",
                  f"- Size: {e['size']} bytes",
                  f"- SHA-256: `{e['sha256']}`",
                  f"- MD5: `{e['md5']}`",
                  f"- Collected: {ts(e['collected_at'])} by {e['requested_by']}"]
        if e["note"]:
            lines.append(f"- Note: {e['note']}")
        lines.append("")
    return "\n".join(lines)


def tools_status() -> dict:
    return {"file": bool(shutil.which("file")), "exiftool": bool(shutil.which("exiftool")),
            "binwalk": bool(shutil.which("binwalk"))}


__all__ = ["ForensicsError", "hashes", "identify", "metadata", "strings", "scan", "baseline", "verify",
           "create_case", "list_cases", "case", "add_evidence", "report", "tools_status", "db"]
