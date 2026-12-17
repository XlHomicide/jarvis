"""Cross-device project inspection: a read-only directory/git/dependency scan run on a paired device
through the existing universal command-execution path (core.devices.dispatch / agents.device_agent.device_run),
never a second remote-execution mechanism.

Safety:
  * the owner must explicitly authorise a directory per device first (``authorize``); the generated scan
    script refuses anything outside the authorised list, and skips the same sensitive directories
    ``core.serious_builds.HIDE`` already hides from build missions, recomputed on the *device's own* home
    directory at scan time (the device may not be this machine).
  * the script only reads: it lists files, runs read-only git commands, flags dependency manifests and large/
    duplicate files, and greps for secret-*looking* patterns without ever including the matched text, matching
    the same rule evolution/security_audit.py applies to this machine's own code.
"""
from __future__ import annotations

import json

from core import devices
from core.serious_builds import HIDE
from database.db import db, now

MAX_FILES = 4000
MAX_FILE_BYTES_FOR_GREP = 2_000_000


def authorize(device_id: str, path: str) -> dict:
    path = path.rstrip("/") or "/"
    db.execute("INSERT OR IGNORE INTO device_authorized_paths(device_id, path, created_at) VALUES(?,?,?)",
              (device_id, path, now()))
    return {"device_id": device_id, "authorized": list_authorized(device_id)}


def revoke(device_id: str, path: str) -> dict:
    db.execute("DELETE FROM device_authorized_paths WHERE device_id=? AND path=?", (device_id, path.rstrip("/") or "/"))
    return {"device_id": device_id, "authorized": list_authorized(device_id)}


def list_authorized(device_id: str) -> list[str]:
    return [r["path"] for r in db.query("SELECT path FROM device_authorized_paths WHERE device_id=? ORDER BY path", (device_id,))]


def _is_authorized(device_id: str, path: str) -> bool:
    path = path.rstrip("/") or "/"
    return any(path == a or path.startswith(a + "/") for a in list_authorized(device_id))


# The scan script is self-contained: it runs on the device (today: this laptop pairs to itself; a real second
# device gets the same script unchanged) with no JARVIS imports, stdlib only.
_SCRIPT = r"""
import hashlib, json, os, subprocess
from pathlib import Path

ROOT = {root!r}
HIDE = {hide!r}
MAX_FILES = {max_files}
MAX_GREP_BYTES = {max_grep}
SECRET_PATTERNS = [
    ("OpenAI-style key", r"sk-[A-Za-z0-9_\-]{{8,}}"),
    ("Anthropic key", r"sk-ant-[A-Za-z0-9_\-]{{8,}}"),
    ("Google API key", r"AIza[0-9A-Za-z_\-]{{20,}}"),
    ("generic bearer token", r"(?i:bearer)\s+[A-Za-z0-9._\-]{{12,}}"),
    ("private key block", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]
import re
PATTERNS = [(name, re.compile(pat)) for name, pat in SECRET_PATTERNS]
MANIFESTS = {{"requirements.txt", "package.json", "Pipfile", "pyproject.toml", "go.mod", "Gemfile", "composer.json"}}

root = Path(ROOT).resolve()
home = Path.home().resolve()
hide_abs = {{str((home / h).resolve()) for h in HIDE}}
# HIDE entries also hide a directory of that name wherever it appears in the scanned tree, not only under
# the device's home – a project can bundle its own .ssh/.aws/.gnupg-named folder anywhere in its tree.
hide_names = {{h.split(os.sep, 1)[0] for h in HIDE}}

def hidden(p: Path) -> bool:
    sp = str(p.resolve())
    return p.name in hide_names or any(sp == h or sp.startswith(h + os.sep) for h in hide_abs)

out = {{"root": str(root), "exists": root.is_dir(), "files_scanned": 0, "truncated": False, "git": None,
       "manifests": [], "large_files": [], "duplicate_candidates": [], "secret_findings": [], "errors": []}}

if not root.is_dir():
    print(json.dumps(out)); raise SystemExit(0)

if (root / ".git").is_dir():
    try:
        status = subprocess.run(["git", "status", "--porcelain"], cwd=root, capture_output=True, text=True, timeout=20).stdout
        log1 = subprocess.run(["git", "log", "-1", "--oneline"], cwd=root, capture_output=True, text=True, timeout=20).stdout.strip()
        out["git"] = {{"dirty_files": len(status.splitlines()), "last_commit": log1 or None}}
    except Exception as exc:
        out["errors"].append(f"git: {{exc}}")

by_size: dict[tuple, list] = {{}}
count = 0
for dirpath, dirnames, filenames in os.walk(root):
    dp = Path(dirpath)
    if hidden(dp):
        dirnames[:] = []
        continue
    dirnames[:] = [d for d in dirnames if not hidden(dp / d) and d not in (".git", "node_modules", "__pycache__", ".venv", "venv")]
    for fn in filenames:
        if count >= MAX_FILES:
            out["truncated"] = True
            break
        fp = dp / fn
        count += 1
        if fn in MANIFESTS:
            out["manifests"].append(str(fp.relative_to(root)))
        try:
            size = fp.stat().st_size
        except OSError:
            continue
        if size > 50_000_000:
            out["large_files"].append({{"path": str(fp.relative_to(root)), "mb": round(size / 2**20)}})
        by_size.setdefault(size, []).append(fp)
        if size and size <= MAX_GREP_BYTES and fp.suffix in (".py", ".js", ".ts", ".env", ".json", ".yml", ".yaml", ".txt", ".cfg", ".ini", ".sh"):
            try:
                text = fp.read_text(errors="ignore")
            except OSError:
                text = ""
            for name, pat in PATTERNS:
                if pat.search(text):
                    out["secret_findings"].append({{"path": str(fp.relative_to(root)), "pattern": name}})
    if out["truncated"]:
        break
out["files_scanned"] = count
for size, paths in by_size.items():
    if size > 0 and len(paths) > 1:
        out["duplicate_candidates"].append({{"size": size, "count": len(paths), "examples": [str(p.relative_to(root)) for p in paths[:5]]}})
out["duplicate_candidates"] = out["duplicate_candidates"][:20]
out["secret_findings"] = out["secret_findings"][:50]
print(json.dumps(out))
"""


def build_scan_script(path: str) -> str:
    return _SCRIPT.format(root=path, hide=HIDE, max_files=MAX_FILES, max_grep=MAX_FILE_BYTES_FOR_GREP)


def inspect(device_id: str, path: str, timeout: int = 120) -> dict:
    if not devices.is_active(device_id):
        raise devices.DeviceError(f"Device {device_id} is not paired/active")
    if not _is_authorized(device_id, path):
        raise PermissionError(f"{path} is not an authorised directory for this device. Authorise it first "
                              f"(authorised: {list_authorized(device_id) or 'none yet'}).")
    job = devices.dispatch(device_id, "python", build_scan_script(path), timeout)
    import time
    finished = devices.wait_for_job(job["id"], time.time() + timeout + 10)
    if finished["status"] not in ("done", "failed"):
        return {"ok": False, "error": "device did not report back in time"}
    if finished["status"] == "failed":
        return {"ok": False, "error": finished.get("error")}
    result = finished.get("result") or {}
    stdout = (result.get("stdout") if isinstance(result, dict) else None) or ""
    try:
        return {"ok": True, **json.loads(stdout.strip().splitlines()[-1])}
    except (ValueError, IndexError):
        return {"ok": False, "error": "scan script produced no parsable report", "raw": str(result)[:2000]}
