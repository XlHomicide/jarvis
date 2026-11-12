"""Controlled self-update and self-improvement.

Patches (unified diffs) are *proposed* first and stored with a preview.
Applying one requires approval (HIGH risk for the core runtime), and goes:

    validate paths -> pre-update data backup -> git checkpoint + file copies
    -> git apply --check -> git apply -> syntax check -> regression tests
    -> keep (restart required) or automatic rollback

Every applied update is recoverable via ``rollback`` (also from the CLI:
``jarvis rollback``). Patches touching ``.env``, secrets, databases or the
data directory are refused.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from jarvis import __version__
from jarvis.core.config import SettingsManager
from jarvis.core.db import Database
from jarvis.core.paths import INSTALL_ROOT, Paths
from jarvis.services.terminal import run_exec

log = logging.getLogger("jarvis.updater")

FORBIDDEN_PATTERNS = re.compile(r"(^|/)(\.env(\..*)?|.*\.db|.*\.sqlite3?|secrets/.*|.*\.key|.*\.pem|owner\.token)$")
CRITICAL_PREFIXES = ("backend/jarvis/core/", "backend/jarvis/security/", "backend/jarvis/app.py",
                     "backend/jarvis/app_context.py", "backend/jarvis/ai/tools.py", "backend/jarvis/__main__.py",
                     "requirements.txt", "scripts/")


def _diff_files(diff: str) -> list[str]:
    files = []
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[4:].strip().split("\t")[0]
            if path == "/dev/null":
                continue
            files.append(path[2:] if path.startswith(("a/", "b/")) else path)
        elif line.startswith("--- "):
            path = line[4:].strip().split("\t")[0]
            if path != "/dev/null":
                p = path[2:] if path.startswith(("a/", "b/")) else path
                if p not in files:
                    files.append(p)
    return list(dict.fromkeys(files))


def invalidate_bytecode(root: Path, files: list[str]) -> None:
    """Remove cached .pyc for changed files: same-size edits within one second would otherwise run stale bytecode."""
    for f in files:
        p = root / f
        if p.suffix != ".py":
            continue
        cache = p.parent / "__pycache__"
        for pyc in cache.glob(f"{p.stem}.*.pyc"):
            try:
                pyc.unlink()
            except OSError:
                pass


class Updater:
    def __init__(self, db: Database, settings: SettingsManager, paths: Paths, root: Path = INSTALL_ROOT):
        self.db = db
        self.settings = settings
        self.paths = paths
        self.root = root
        self.backup_service = None  # injected

    async def git(self, *args: str, timeout: float = 60) -> tuple[int | None, str, str]:
        return await run_exec(["git", "-C", str(self.root), *args], timeout=timeout,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat"})

    async def version_info(self) -> dict[str, Any]:
        info: dict[str, Any] = {"version": __version__, "root": str(self.root), "python": sys.version.split()[0],
                                "git": (self.root / ".git").exists()}
        if info["git"]:
            rc, out, _ = await self.git("describe", "--always", "--dirty", "--tags")
            info["describe"] = out.strip()
            rc, out, _ = await self.git("rev-parse", "--abbrev-ref", "HEAD")
            info["branch"] = out.strip()
            rc, out, _ = await self.git("log", "-n", "1", "--pretty=format:%h %ad %s", "--date=short")
            info["last_commit"] = out.strip()
            rc, out, _ = await self.git("status", "--porcelain")
            info["local_changes"] = len([x for x in out.splitlines() if x.strip()])
        return info

    async def check_updates(self) -> dict[str, Any]:
        if not (self.root / ".git").exists():
            return {"ok": False, "error": "JARVIS is not installed from a git checkout; update checking unavailable."}
        cfg = self.settings.current.updates
        remote = cfg.remote or "origin"
        rc, out, err = await self.git("remote")
        if remote not in out.split():
            return {"ok": False, "error": f"git remote '{remote}' is not configured."}
        rc, branch, _ = await self.git("rev-parse", "--abbrev-ref", "HEAD")
        branch = cfg.branch or branch.strip()
        rc, out, err = await self.git("fetch", remote, branch, timeout=90)
        if rc != 0:
            return {"ok": False, "error": f"git fetch failed: {err.strip()[:300]}"}
        rc, counts, _ = await self.git("rev-list", "--left-right", "--count", f"HEAD...{remote}/{branch}")
        ahead, behind = (int(x) for x in counts.split()) if rc == 0 and len(counts.split()) == 2 else (0, 0)
        rc, log_out, _ = await self.git("log", "--pretty=format:%h %ad %s", "--date=short", f"HEAD..{remote}/{branch}")
        return {"ok": True, "remote": remote, "branch": branch, "behind": behind, "ahead": ahead,
                "incoming": log_out.splitlines()[:50], "update_available": behind > 0}

    # ------------------------------------------------------------ proposals
    def propose(self, title: str, description: str, diff: str, author: str = "self_improvement") -> dict[str, Any]:
        files = _diff_files(diff)
        if not files:
            raise ValueError("the patch does not modify any files (expected a unified diff)")
        for f in files:
            if FORBIDDEN_PATTERNS.search(f) or f.startswith(("..", "/")) or "/../" in f:
                raise PermissionError(f"patch touches a protected file: {f}")
        critical = any(f.startswith(CRITICAL_PREFIXES) for f in files)
        uid = uuid.uuid4().hex[:10]
        self.db.execute("INSERT INTO updates(id, title, description, diff, files, status, critical, author, created_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?)",
                        (uid, title[:200], description[:5000], diff, json.dumps(files), "proposed", 1 if critical else 0,
                         author, time.time()))
        return self.get(uid)  # type: ignore[return-value]

    def get(self, uid: str) -> dict[str, Any] | None:
        row = self.db.query_one("SELECT * FROM updates WHERE id=?", (uid,))
        if row:
            row["files"] = json.loads(row["files"] or "[]")
            if row.get("checkpoint"):
                try:
                    row["checkpoint"] = json.loads(row["checkpoint"])
                except ValueError:
                    pass
        return row

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.db.query("SELECT id, title, description, files, status, critical, author, created_at, applied_at, "
                             "rolled_back_at FROM updates ORDER BY created_at DESC LIMIT ?", (limit,))
        for r in rows:
            r["files"] = json.loads(r["files"] or "[]")
        return rows

    def reject(self, uid: str) -> bool:
        return self.db.execute("UPDATE updates SET status='rejected' WHERE id=? AND status='proposed'", (uid,)).rowcount > 0

    # ------------------------------------------------------------- apply
    async def apply(self, uid: str, run_tests: bool | None = None) -> dict[str, Any]:
        upd = self.get(uid)
        if not upd:
            raise KeyError(f"update {uid} not found")
        if upd["status"] not in ("proposed", "failed", "rolled_back"):
            raise ValueError(f"update is {upd['status']}; only proposed updates can be applied")
        run_tests = self.settings.current.updates.run_tests_before_apply if run_tests is None else run_tests
        files = upd["files"]
        steps: list[dict[str, Any]] = []
        # 1. data backup
        if self.backup_service is not None:
            try:
                b = self.backup_service.create(label="preupdate")
                steps.append({"step": "data_backup", "ok": b["valid"], "path": b["path"]})
            except Exception as exc:
                steps.append({"step": "data_backup", "ok": False, "error": str(exc)})
        # 2. checkpoint: copy affected files
        ck_dir = self.paths.backups / "updates" / uid
        ck_dir.mkdir(parents=True, exist_ok=True)
        saved = {}
        for f in files:
            src = self.root / f
            if src.exists():
                dest = ck_dir / f
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
                saved[f] = "existed"
            else:
                saved[f] = "new"
        checkpoint: dict[str, Any] = {"dir": str(ck_dir), "files": saved}
        if (self.root / ".git").exists():
            rc, sha, _ = await self.git("stash", "create", f"jarvis pre-update {uid}")
            sha = sha.strip()
            if not sha:
                rc, sha, _ = await self.git("rev-parse", "HEAD")
                sha = sha.strip()
            if sha:
                await self.git("update-ref", f"refs/jarvis/updates/{uid}", sha)
                checkpoint["git"] = sha
        steps.append({"step": "checkpoint", "ok": True, "files": len(saved)})
        patch_file = ck_dir / "change.patch"
        patch_file.write_text(upd["diff"] if upd["diff"].endswith("\n") else upd["diff"] + "\n")
        # 3. apply
        rc, out, err = await run_exec(["git", "apply", "--check", "--recount", "--whitespace=nowarn", str(patch_file)],
                                      timeout=30, cwd=str(self.root))
        if rc != 0:
            steps.append({"step": "apply_check", "ok": False, "error": err.strip()[:1000]})
            self._finish(uid, "failed", checkpoint, json.dumps(steps))
            return {"ok": False, "status": "failed", "steps": steps, "error": "patch does not apply cleanly"}
        rc, out, err = await run_exec(["git", "apply", "--recount", "--whitespace=nowarn", str(patch_file)], timeout=30, cwd=str(self.root))
        if rc != 0:
            steps.append({"step": "apply", "ok": False, "error": err.strip()[:1000]})
            await self._restore(checkpoint)
            self._finish(uid, "failed", checkpoint, json.dumps(steps))
            return {"ok": False, "status": "failed", "steps": steps}
        invalidate_bytecode(self.root, files)
        steps.append({"step": "apply", "ok": True})
        # 4. syntax check on changed python files
        bad = []
        for f in files:
            p = self.root / f
            if p.suffix == ".py" and p.exists():
                try:
                    compile(p.read_text("utf-8"), str(p), "exec")
                except SyntaxError as exc:
                    bad.append(f"{f}:{exc.lineno}: {exc.msg}")
        if bad:
            steps.append({"step": "syntax", "ok": False, "errors": bad})
            await self._restore(checkpoint)
            self._finish(uid, "failed", checkpoint, json.dumps(steps))
            return {"ok": False, "status": "rolled_back", "steps": steps, "error": "syntax errors — changes rolled back"}
        steps.append({"step": "syntax", "ok": True})
        # 5. regression tests
        if run_tests:
            test = await self.run_tests()
            steps.append({"step": "tests", "ok": test["ok"], "summary": test["summary"], "exit_code": test["exit_code"]})
            if not test["ok"]:
                await self._restore(checkpoint)
                self._finish(uid, "failed", checkpoint, json.dumps(steps) + "\n\n" + test["output"][-20000:])
                return {"ok": False, "status": "rolled_back", "steps": steps,
                        "error": "regression tests failed — changes rolled back automatically", "test_output": test["output"][-4000:]}
        self._finish(uid, "applied", checkpoint, json.dumps(steps), applied=True)
        return {"ok": True, "status": "applied", "steps": steps, "restart_required": True,
                "summary": "Update applied and verified. Restart JARVIS to load it."}

    async def run_tests(self, extra_args: list[str] | None = None) -> dict[str, Any]:
        cmd = self.settings.current.updates.test_command
        if cmd:
            argv = ["/bin/bash", "-c", cmd]
        else:
            argv = [sys.executable, "-m", "pytest", "-q", "-x", "--no-header", "-p", "no:cacheprovider", "-m",
                    "not slow and not desktop and not e2e", "backend/tests"] + (extra_args or [])
        env = {**os.environ, "PYTHONPATH": str(self.root / "backend")}
        rc, out, err = await run_exec(argv, timeout=900, cwd=str(self.root), env=env)
        text = (out + "\n" + err).strip()
        summary = next((line for line in reversed(text.splitlines()) if re.search(r"(passed|failed|error)", line)), text[-200:])
        return {"ok": rc == 0, "exit_code": rc, "summary": summary.strip(), "output": text}

    async def _restore(self, checkpoint: dict[str, Any]) -> None:
        ck_dir = Path(checkpoint["dir"])
        invalidate_bytecode(self.root, list(checkpoint["files"]))
        for f, state in checkpoint["files"].items():
            target = self.root / f
            if state == "existed":
                src = ck_dir / f
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, target)
            elif target.exists():
                target.unlink()
        invalidate_bytecode(self.root, list(checkpoint["files"]))

    def _finish(self, uid: str, status: str, checkpoint: dict[str, Any], output: str, applied: bool = False) -> None:
        self.db.execute("UPDATE updates SET status=?, checkpoint=?, test_output=?, applied_at=? WHERE id=?",
                        (status, json.dumps(checkpoint), output[-50000:], time.time() if applied else None, uid))

    async def rollback(self, uid: str | None = None) -> dict[str, Any]:
        if uid is None:
            row = self.db.query_one("SELECT id FROM updates WHERE status='applied' ORDER BY applied_at DESC LIMIT 1")
            if not row:
                return {"ok": False, "error": "no applied update to roll back"}
            uid = row["id"]
        upd = self.get(uid)
        if not upd or upd["status"] != "applied":
            return {"ok": False, "error": f"update {uid} is not in 'applied' state"}
        ck = upd.get("checkpoint") or {}
        if not ck.get("dir") or not Path(ck["dir"]).exists():
            return {"ok": False, "error": "checkpoint files are missing; use the git ref refs/jarvis/updates/" + uid}
        await self._restore(ck)
        self.db.execute("UPDATE updates SET status='rolled_back', rolled_back_at=? WHERE id=?", (time.time(), uid))
        return {"ok": True, "rolled_back": uid, "files": list(ck["files"].keys()), "restart_required": True}

    async def self_review(self) -> dict[str, Any]:
        """Deterministic part of the self-review: static checks + test run over JARVIS' own code."""
        from jarvis.services.projects import ProjectService

        ps = ProjectService(self.db, self.paths.file_backups)
        root = str(self.root / "backend")
        syntax = await ps.syntax_check(root)
        static = await ps.static_analysis(root)
        dups = await ps.find_duplicates(root)
        tests = await self.run_tests()
        todo = await ps.search_code(root, r"TODO|FIXME|XXX|NotImplementedError", regex=True, max_results=50)
        return {"syntax": syntax, "static_analysis": {"tool": static.get("tool"), "count": static.get("count"),
                                                      "issues": static.get("issues", [])[:60]},
                "duplicates": {"functions_defined_in_multiple_files": list(dups["functions_defined_in_multiple_files"].keys())[:30],
                               "identical_function_bodies": dups["identical_function_bodies"][:10]},
                "tests": {"ok": tests["ok"], "summary": tests["summary"]}, "todos": todo.get("matches", [])[:30],
                "version": await self.version_info()}
