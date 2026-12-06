"""DEVELOPER STUDIO – projects, code files, git and run tasks for the owner's own code.

* Projects: git repositories found under the home folder (shallow scan) plus folders the owner opened before.
* Files: text files are read with a content hash; saving checks that hash, so a file changed elsewhere (another editor,
  another Claude Code session, git) is never silently overwritten. Every save keeps the previous version and is
  recorded in the file history, so it can be undone like any other file operation.
* Git: status, diffs, log and branches are read-only; staging/committing/switching branches change only the local
  repository; pushing publishes code and therefore always needs approval.
* Run tasks: detected from the project (package.json scripts, pytest, Makefile targets, main.py / app.py) and started
  as JARVIS background jobs, so output can be followed and a job can be stopped.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from backend.services import kv
from core.computer_control import files
from core.config import settings

MAX_EDIT_BYTES = 2 * 1024 * 1024
SKIP_DIRS = {"node_modules", ".venv", "venv", "__pycache__", ".cache", ".local", ".npm", ".cargo", ".rustup", "go", "snap",
             ".git", "dist", "build", "bin", "obj", ".mozilla", ".config"}


def _backup_dir() -> Path:
    d = settings.data_dir / "dev_backups"
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    return d


# ------------------------------------------------------------------ projects
def _git(repo: Path, *args: str, timeout: int = 30) -> tuple[int, str, str]:
    try:
        p = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat"})
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", f"git {args[0]} timed out"
    except FileNotFoundError:
        return 127, "", "git is not installed"


def projects(max_seconds: float = 8) -> list[dict]:
    home, found, deadline = Path.home(), {}, time.time() + max_seconds

    def walk(d: Path, depth: int):
        if depth > 3 or time.time() > deadline:
            return
        try:
            entries = list(d.iterdir())
        except OSError:
            return
        if any(e.name == ".git" for e in entries):
            found[str(d)] = None
            return
        for e in entries:
            if e.is_dir() and not e.is_symlink() and not e.name.startswith(".") and e.name not in SKIP_DIRS:
                walk(e, depth + 1)
    walk(home, 0)
    for p in kv.get("dev_recent_projects", []) or []:
        if Path(p).is_dir():
            found.setdefault(p, None)
    out = []
    recent = kv.get("dev_recent_projects", []) or []
    for p in found:
        rc, br, _ = _git(Path(p), "rev-parse", "--abbrev-ref", "HEAD", timeout=10)
        out.append({"path": p, "name": Path(p).name, "git": rc == 0, "branch": br.strip() if rc == 0 else None,
                    "recent": recent.index(p) if p in recent else 999})
    return sorted(out, key=lambda x: (x["recent"], x["name"].lower()))


def remember_project(path: str) -> list[str]:
    p = str(files.resolve(path))
    if not Path(p).is_dir():
        raise NotADirectoryError(p)
    recent = [x for x in (kv.get("dev_recent_projects", []) or []) if x != p]
    kv.set("dev_recent_projects", [p] + recent[:14])
    return [p] + recent[:14]


# ------------------------------------------------------------------ files
def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_text(path: str) -> dict:
    p = files.resolve(path)
    if not p.is_file():
        raise FileNotFoundError(str(p))
    size = p.stat().st_size
    if size > MAX_EDIT_BYTES:
        raise ValueError(f"{p.name} is {files.human(size)} – too large to edit here (limit {files.human(MAX_EDIT_BYTES)}).")
    data = p.read_bytes()
    if b"\0" in data[:8192]:
        raise ValueError(f"{p.name} is a binary file.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    return {"path": str(p), "name": p.name, "content": text, "hash": _hash(data), "size": size, "modified": p.stat().st_mtime,
            "writable": os.access(p, os.W_OK), "newline": "\r\n" if "\r\n" in text else "\n"}


def write_text(path: str, content: str, expected_hash: str | None = None, create: bool = False) -> dict:
    """Save a text file. ``expected_hash`` is the hash the editor loaded; if the file changed since, nothing is written."""
    p = files.resolve(path)
    data = content.encode("utf-8")
    if len(data) > MAX_EDIT_BYTES:
        raise ValueError("File too large to save from the editor.")
    if p.exists():
        if p.is_dir():
            raise IsADirectoryError(str(p))
        current = p.read_bytes()
        if expected_hash is not None and _hash(current) != expected_hash:
            raise FileExistsError(f"{p.name} was changed outside the editor since you opened it – reload it (or save under "
                                  "another name) so nothing is overwritten.")
        if expected_hash is None and not create:
            raise FileExistsError(f"{p.name} already exists – open it first, so changes made elsewhere are never overwritten.")
        if create:
            raise FileExistsError(f"{p.name} already exists.")
        backup = _backup_dir() / f"{int(time.time() * 1000)}-{p.name}"
        shutil.copy2(p, backup)
        tmp = p.with_name(f".{p.name}.jarvis-tmp")
        tmp.write_bytes(data)
        shutil.copymode(p, tmp)
        os.replace(tmp, p)
        oid = files._record("edit", p, p, backup, len(data))
    else:
        if not create:
            raise FileNotFoundError(f"{p} does not exist (use 'new file' to create it).")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        oid = files._record("create", None, p, None, len(data))
    return {"saved": str(p), "hash": _hash(data), "size": len(data), "op_id": oid}


# ------------------------------------------------------------------ git
def _missing(p: Path) -> FileNotFoundError:
    known = ", ".join(f"{x['name']} ({x['path']})" for x in projects(4))
    return FileNotFoundError(f"{p} does not exist. The owner's projects are: {known}")


def _repo(path: str) -> Path:
    p = files.resolve(path)
    if not p.exists():
        raise _missing(p)
    rc, top, err = _git(p if p.is_dir() else p.parent, "rev-parse", "--show-toplevel", timeout=10)
    if rc != 0:
        raise ValueError(f"{p} is not inside a git repository")
    return Path(top.strip())


def git_status(path: str) -> dict:
    repo = _repo(path)
    rc, out, err = _git(repo, "status", "--porcelain=v1", "--branch", "-uall")
    if rc != 0:
        raise RuntimeError(err.strip())
    lines = out.splitlines()
    head = lines[0][3:] if lines and lines[0].startswith("## ") else ""
    m = re.match(r"([^.\s]+)(?:\.\.\.(\S+))?(?: \[(.*)\])?", head)
    changes = []
    for l in lines[1:]:
        x, y, name = l[0], l[1], l[3:]
        if " -> " in name:
            name = name.split(" -> ", 1)[1]
        changes.append({"path": name.strip('"'), "staged": x not in (" ", "?"), "index": x, "worktree": y,
                        "state": "untracked" if x == "?" else "conflict" if "U" in (x + y) or x + y in ("AA", "DD")
                        else {"M": "modified", "A": "added", "D": "deleted", "R": "renamed", "C": "copied"}.get(x if x != " " else y, "changed")})
    _, log, _ = _git(repo, "log", "--pretty=format:%h\x1f%an\x1f%ar\x1f%s", "-n", "15")
    _, br, _ = _git(repo, "branch", "--format=%(refname:short)")
    return {"repo": str(repo), "branch": m.group(1) if m else head, "upstream": m.group(2) if m else None,
            "ahead_behind": m.group(3) if m else None, "changes": changes,
            "log": [dict(zip(("hash", "author", "when", "subject"), x.split("\x1f"))) for x in log.splitlines() if x],
            "branches": [b for b in br.splitlines() if b]}


def git_diff(path: str, file: str | None = None, staged: bool = False) -> dict:
    repo = _repo(path)
    args = ["diff", "--no-color", "--no-ext-diff"] + (["--cached"] if staged else [])
    if file:
        args += ["--", file]
    rc, out, err = _git(repo, *args)
    if not out and file and not staged:                       # untracked file: show it as an addition
        f = repo / file
        if f.is_file() and f.stat().st_size < 200_000:
            try:
                out = "".join(f"+{l}\n" for l in f.read_text().splitlines())
            except UnicodeDecodeError:
                out = "(binary file)"
    return {"repo": str(repo), "file": file, "staged": staged, "diff": out[-200_000:]}


def _safe_paths(repo: Path, paths: list[str]) -> list[str]:
    out = []
    for p in paths:
        full = (repo / p).resolve()
        if not (full == repo or repo in full.parents) or p.startswith("-"):
            raise ValueError(f"'{p}' is outside the repository")
        out.append(str(full.relative_to(repo)))
    return out


def git_stage(path: str, paths: list[str], unstage: bool = False) -> dict:
    repo = _repo(path)
    rel = _safe_paths(repo, paths)
    args = (["restore", "--staged", "--"] if unstage else ["add", "--"]) + rel
    rc, out, err = _git(repo, *args)
    if rc != 0:
        raise RuntimeError(err.strip())
    return {"repo": str(repo), "unstaged" if unstage else "staged": rel}


def git_commit(path: str, message: str) -> dict:
    repo = _repo(path)
    message = (message or "").strip()
    if not message:
        raise ValueError("A commit message is required")
    rc, out, err = _git(repo, "commit", "-m", message)
    if rc != 0:
        raise RuntimeError((err or out).strip()[:2000])
    _, h, _ = _git(repo, "rev-parse", "--short", "HEAD")
    return {"repo": str(repo), "commit": h.strip(), "output": out.strip()[-1500:]}


def git_checkout(path: str, branch: str, create: bool = False) -> dict:
    repo = _repo(path)
    if not re.fullmatch(r"[\w./-]{1,100}", branch) or branch.startswith("-") or ".." in branch:
        raise ValueError("Invalid branch name")
    rc, out, err = _git(repo, "switch", *(["-c"] if create else []), branch)
    if rc != 0:
        raise RuntimeError((err or out).strip()[:2000])
    return {"repo": str(repo), "branch": branch, "created": create}


def git_sync(path: str, action: str) -> dict:
    """pull (fast-forward only, never creates merge commits silently) or push the current branch to its upstream."""
    repo = _repo(path)
    args = ["pull", "--ff-only"] if action == "pull" else ["push"]
    rc, out, err = _git(repo, *args, timeout=180)
    if rc != 0:
        raise RuntimeError((err or out).strip()[:2000])
    return {"repo": str(repo), "action": action, "output": (out + err).strip()[-2000:]}


# ------------------------------------------------------------------ run tasks
def tasks(path: str) -> list[dict]:
    root = files.resolve(path)
    out = []
    pkg = root / "package.json"
    if pkg.is_file():
        try:
            for name in (json.loads(pkg.read_text()).get("scripts") or {}):
                out.append({"id": f"npm:{name}", "label": f"npm run {name}", "command": f"npm run {name}"})
        except (ValueError, OSError):
            pass
    venv = next((v for v in (".venv", "venv") if (root / v / "bin/python").exists()), None)
    py = f"{venv}/bin/python" if venv else "python3"
    if (root / "tests").is_dir() or (root / "pytest.ini").exists() or (root / "pyproject.toml").exists() and "pytest" in (root / "pyproject.toml").read_text(errors="ignore"):
        out.append({"id": "pytest", "label": "Run tests (pytest)", "command": f"{py} -m pytest -q"})
    mk = root / "Makefile"
    if mk.is_file():
        for t in re.findall(r"^([A-Za-z0-9_.-]+):(?!=)", mk.read_text(errors="ignore"), re.M)[:20]:
            if not t.startswith("."):
                out.append({"id": f"make:{t}", "label": f"make {t}", "command": f"make {t}"})
    for entry in ("main.py", "app.py", "manage.py"):
        if (root / entry).is_file():
            out.append({"id": f"py:{entry}", "label": f"python {entry}", "command": f"{py} {entry}"})
    if list(root.glob("*.csproj")) or list(root.glob("*.sln")):
        out += [{"id": "dotnet:build", "label": "dotnet build", "command": "dotnet build"}]
    if (root / "Cargo.toml").is_file():
        out += [{"id": "cargo:build", "label": "cargo build", "command": "cargo build"}, {"id": "cargo:test", "label": "cargo test", "command": "cargo test"}]
    if (root / "go.mod").is_file():
        out += [{"id": "go:test", "label": "go test ./...", "command": "go test ./..."}]
    return out


def run_task(path: str, task_id: str) -> dict:
    """Start one of the project's detected tasks (never an arbitrary command) as a background job."""
    from core.computer_control import jobs
    root = files.resolve(path)
    t = next((x for x in tasks(str(root)) if x["id"] == task_id), None)
    if not t:
        raise ValueError(f"No task '{task_id}' in {root.name}")
    return {**jobs.start(t["command"], str(root), requested_by="devstudio"), "task": t["label"]}
