"""Controlled self-update / self-upgrade pipeline.

Never overwrites running files blindly. Every update:
  1. checks the remote for new commits (git fetch)
  2. stages the new version in a separate git worktree
  3. installs dependencies + runs the test suite *in the staging tree*
  4. backs up the database and records the current commit (rollback point)
  5. fast-forwards the live tree, runs DB migrations, restarts the service
  6. on any failure: restores the backup and the previous commit

Self-upgrades (code improvements proposed by the developer agent via OpenAI) are
saved as git branches ``upgrade/<timestamp>`` with a patch + test report. They are
only merged through the same validated pipeline after owner approval.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from core.config import ROOT_DIR, VERSION, settings
from core.events import bus
from database.db import db, now

STAGING = settings.data_dir / "staging"
VERIFY_MARKER = settings.data_dir / "pending_verification.json"
CHANNELS = {
    "stable": "Latest release tag (v*) – recommended",
    "beta": "origin/beta branch – pre-release testing",
    "development": "origin/main – newest code, least tested",
}
POLICIES = {
    "notify": "Check for updates and notify the owner (default).",
    "download": "Check and pre-fetch updates; owner applies them.",
    "auto": "Apply validated stable updates automatically (only in autonomy mode 3; staged tests + rollback still apply).",
}


def channel() -> str:
    from backend.services import kv
    c = kv.get("update_channel", "stable")
    return c if c in CHANNELS else "stable"


def policy() -> str:
    from backend.services import kv
    p = kv.get("update_policy", "notify")
    return p if p in POLICIES else "notify"


def git(*args: str, cwd: Path = ROOT_DIR, timeout: int = 120) -> tuple[int, str]:
    try:
        p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)


class Updater:
    def __init__(self) -> None:
        self._last_status: dict = {}

    def current(self) -> dict:
        rc, commit = git("rev-parse", "--short", "HEAD")
        rc2, branch = git("rev-parse", "--abbrev-ref", "HEAD")
        rc3, dirty = git("status", "--porcelain")
        return {"version": VERSION, "commit": commit if rc == 0 else None, "branch": branch if rc2 == 0 else None,
                "dirty": bool(dirty.strip()) if rc3 == 0 else None}

    def channel_target(self, ch: str | None = None) -> str | None:
        """Git ref that represents the newest version on a channel (after fetch)."""
        ch = ch or channel()
        if ch == "stable":
            rc, tags = git("tag", "-l", "v*", "--sort=-v:refname")
            return tags.splitlines()[0].strip() if rc == 0 and tags.strip() else None
        ref = "origin/beta" if ch == "beta" else "origin/main"
        rc, _ = git("rev-parse", "--verify", "--quiet", ref)
        return ref if rc == 0 else None

    def status(self, refresh: bool = True, channel: str | None = None) -> dict:
        if not refresh and self._last_status and not channel:
            return self._last_status
        cur = self.current()
        ch = channel or globals()["channel"]()
        out = {**cur, "channel": ch, "policy": policy(), "channels": CHANNELS, "policies": POLICIES, "target": None,
               "remote": None, "behind": 0, "ahead": 0, "available": False, "checked_at": time.time()}
        rc, remote = git("remote", "get-url", "origin")
        if rc != 0:
            out["error"] = "No git remote 'origin' configured"
        else:
            out["remote"] = remote
            rc, msg = git("fetch", "--quiet", "--tags", "origin", timeout=60)
            if rc != 0:
                out["error"] = f"git fetch failed: {msg[-300:]}"
            else:
                target = self.channel_target(ch)
                out["target"] = target
                if not target:
                    out["error"] = f"No {ch} version published yet ({CHANNELS[ch]})"
                else:
                    rc, counts = git("rev-list", "--left-right", "--count", f"HEAD...{target}")
                    if rc == 0:
                        ahead, behind = (int(x) for x in counts.split())
                        out.update(ahead=ahead, behind=behind, available=behind > 0)
                        if behind:
                            rc, log = git("log", "--oneline", f"HEAD..{target}", "-n", "20")
                            out["changes"] = log.splitlines()
        out["pending_upgrades"] = self.list_upgrades()
        self._last_status = out
        bus.publish("updates.status", out)
        return out

    def check_dependencies(self) -> dict:
        pip = [str(ROOT_DIR / ".venv/bin/python"), "-m", "pip"]   # not bin/pip: shebangs break if the folder moves
        p = subprocess.run([*pip, "list", "--outdated", "--format=json"], capture_output=True, text=True, timeout=180)
        try:
            outdated = json.loads(p.stdout or "[]")
        except ValueError:
            outdated = []
        chk = subprocess.run([*pip, "check"], capture_output=True, text=True, timeout=120)
        return {"outdated": outdated, "consistent": chk.returncode == 0, "pip_check": chk.stdout.strip()[-1500:]}

    # ------------------------------------------------------------ pipeline
    def _log(self, uid: int, lines: list[str], line: str) -> None:
        lines.append(f"[{time.strftime('%H:%M:%S')}] {line}")
        db.update("updates", uid, log="\n".join(lines))
        bus.publish("updates.progress", {"id": uid, "line": line})

    def run_tests(self, tree: Path) -> tuple[bool, str]:
        py = ROOT_DIR / ".venv/bin/python"
        env_dir = settings.data_dir / "test-data"
        shutil.rmtree(env_dir, ignore_errors=True)
        p = subprocess.run([str(py), "-m", "pytest", "-q", "-x", "tests"], cwd=tree, capture_output=True, text=True,
                           timeout=900, env={**__import__("os").environ, "JARVIS_DATA_DIR": str(env_dir),
                                             "JARVIS_CONFIG_DIR": str(env_dir / "config"), "PYTHONPATH": str(tree)})
        return p.returncode == 0, (p.stdout + p.stderr)[-6000:]

    def apply(self, ref: str | None = None, kind: str = "update") -> dict:
        """Validate and apply an update (default: origin/<branch>) or an upgrade branch."""
        cur = self.current()
        if cur["dirty"]:
            raise RuntimeError("Working tree has uncommitted changes; commit or stash them before updating.")
        target = ref or self.channel_target() or f"origin/{cur['branch']}"
        uid = db.insert("updates", from_version=f"{VERSION} ({cur['commit']})", to_version=target, kind=kind,
                        status="running", log="", created_at=now())
        lines: list[str] = []
        prev = cur["commit"]
        backup = None
        try:
            self._log(uid, lines, f"Staging {target} in a separate worktree")
            shutil.rmtree(STAGING, ignore_errors=True)
            git("worktree", "prune")
            rc, msg = git("worktree", "add", "--detach", str(STAGING), target, timeout=300)
            if rc:
                raise RuntimeError(f"worktree failed: {msg}")
            self._log(uid, lines, "Installing dependencies")
            p = subprocess.run([str(ROOT_DIR / ".venv/bin/python"), "-m", "pip", "install", "-q", "-r", str(STAGING / "requirements.txt")],
                               capture_output=True, text=True, timeout=1200)
            if p.returncode:
                raise RuntimeError(f"dependency install failed: {p.stderr[-1500:]}")
            self._log(uid, lines, "Running test suite on staged version")
            ok, report = self.run_tests(STAGING)
            self._log(uid, lines, report.splitlines()[-1] if report else "no test output")
            if not ok:
                raise RuntimeError("Tests failed on the staged version – update aborted, nothing changed.")
            backup = db.backup()
            db.update("updates", uid, backup_path=str(backup))
            self._log(uid, lines, f"Database backed up to {backup.name}; rollback point {prev}")
            rc, msg = git("merge", "--ff-only", target) if kind == "update" else \
                git("-c", "user.name=JARVIS", "-c", "user.email=jarvis@localhost", "merge", "--no-edit", target)
            if rc:
                raise RuntimeError(f"merge failed: {msg}")
            from database.db import db as live_db
            v = live_db.migrate()
            self._log(uid, lines, f"Applied. Schema version {v}. Restarting service; health will be verified after restart.")
            db.update("updates", uid, status="applied")
            VERIFY_MARKER.write_text(json.dumps({"update_id": uid, "prev": prev, "backup": str(backup), "starts": 0,
                                                 "created": time.time()}))
            self._schedule_restart()
            return {"ok": True, "id": uid, "log": lines}
        except Exception as exc:
            self._log(uid, lines, f"FAILED: {exc}")
            rc, head = git("rev-parse", "--short", "HEAD")
            if prev and head != prev:
                git("reset", "--hard", prev)
                self._log(uid, lines, f"Rolled code back to {prev}")
                if backup:
                    db.restore(backup)
                    self._log(uid, lines, "Database restored from backup")
            db.update("updates", uid, status="failed")
            return {"ok": False, "id": uid, "error": str(exc), "log": lines}
        finally:
            git("worktree", "remove", "--force", str(STAGING))

    def rollback(self, update_id: int) -> dict:
        u = db.one("SELECT * FROM updates WHERE id=?", (update_id,))
        if not u or u["status"] != "applied":
            raise ValueError("Only applied updates can be rolled back")
        prev = u["from_version"].split("(")[-1].rstrip(")")
        rc, msg = git("reset", "--hard", prev)
        if rc:
            raise RuntimeError(msg)
        if u["backup_path"] and Path(u["backup_path"]).exists():
            db.restore(Path(u["backup_path"]))
        db.update("updates", update_id, status="rolled_back")
        self._schedule_restart()
        return {"rolled_back_to": prev}

    def _schedule_restart(self) -> None:
        import os
        cmd = os.environ.get("JARVIS_RESTART_CMD", "systemctl --user restart jarvis-core.service")
        subprocess.Popen(["bash", "-c", f"sleep 2; {cmd}"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

    # ------------------------------------------------------------ post-restart verification
    def verify_after_restart(self) -> dict | None:
        """Called by the core at startup. If an update was just applied, verify health or roll back."""
        if not VERIFY_MARKER.exists():
            return None
        m = json.loads(VERIFY_MARKER.read_text())
        problems = []
        if not db.integrity_ok():
            problems.append("database integrity check failed")
        from core.orchestration.registry import registry
        core_agents = {"system", "files", "research", "developer", "personal", "market", "evolution"}
        if missing := core_agents - set(registry.agents):
            problems.append(f"agents missing: {sorted(missing)}")
        if len(registry.tools) < 60:
            problems.append(f"only {len(registry.tools)} tools registered")
        VERIFY_MARKER.unlink(missing_ok=True)
        uid = m.get("update_id")
        if problems:
            self._auto_rollback(m, "; ".join(problems))
            return {"verified": False, "problems": problems, "rolled_back_to": m.get("prev")}
        if uid:
            db.update("updates", uid, status="verified")
        bus.publish("updates.verified", {"id": uid})
        try:
            from evolution import history
            history.record("upgrade", f"Update #{uid} verified healthy after restart", ref=f"update:{uid}", outcome="verified")
        except Exception:
            pass
        return {"verified": True, "update_id": uid}

    def _auto_rollback(self, m: dict, reason: str) -> None:
        git("reset", "--hard", m["prev"])
        if m.get("backup") and Path(m["backup"]).exists():
            db.restore(Path(m["backup"]))
        if m.get("update_id"):
            db.update("updates", m["update_id"], status="rolled_back_auto")
        from backend.services.notifications import notify
        notify("Update rolled back", f"Post-restart health check failed ({reason}). Restored {m['prev']}.", level="critical",
               category="updates")
        self._schedule_restart()

    def history(self) -> list[dict]:
        return db.query("SELECT * FROM updates ORDER BY id DESC LIMIT 50")

    # ------------------------------------------------------------ self-upgrade drafts
    def propose_upgrade(self, goal: str, files: list[str]) -> dict:
        """Ask OpenAI for a unified diff implementing ``goal`` in ``files``; validate it on a branch."""
        from core.intelligence.engine import complete
        if self.current()["dirty"]:
            raise RuntimeError("Commit local changes before drafting an upgrade.")
        sources = []
        for f in files[:6]:
            p = (ROOT_DIR / f).resolve()
            if ROOT_DIR not in p.parents or not p.is_file():
                raise ValueError(f"{f} is not a file inside the JARVIS repository")
            sources.append(f"--- FILE: {f}\n{p.read_text()[:30000]}")
        diff = complete(
            f"Goal: {goal}\n\nProduce ONLY a unified diff (git apply compatible, paths a/<file> b/<file>) that "
            f"implements the goal with minimal, safe changes. No commentary.\n\n" + "\n\n".join(sources),
            purpose="self-upgrade", system="You are a meticulous senior Python engineer.", max_tokens=6000)
        diff = diff.strip().removeprefix("```diff").removeprefix("```").removesuffix("```").strip() + "\n"
        name = f"upgrade/{time.strftime('%Y%m%d-%H%M%S')}"
        drafts = settings.data_dir / "upgrade-drafts"
        drafts.mkdir(exist_ok=True)
        patch = drafts / f"{name.split('/')[1]}.patch"
        patch.write_text(diff)
        shutil.rmtree(STAGING, ignore_errors=True)
        git("worktree", "prune")
        rc, msg = git("worktree", "add", "-b", name, str(STAGING), "HEAD")
        if rc:
            raise RuntimeError(msg)
        try:
            rc, msg = git("apply", "--whitespace=fix", str(patch), cwd=STAGING)
            if rc:
                git("branch", "-D", name)
                return {"ok": False, "error": f"Patch did not apply: {msg[:500]}", "patch": str(patch)}
            ok, report = self.run_tests(STAGING)
            git("add", "-A", cwd=STAGING)
            git("-c", "user.name=JARVIS", "-c", "user.email=jarvis@localhost", "commit", "-m",
                f"Self-upgrade draft: {goal[:60]}", cwd=STAGING)
            (drafts / f"{name.split('/')[1]}.json").write_text(json.dumps(
                {"branch": name, "goal": goal, "files": files, "tests_passed": ok, "report": report[-3000:]}))
            return {"ok": True, "branch": name, "tests_passed": ok, "patch": str(patch), "report": report[-2000:],
                    "next": "Review the diff, then approve apply_upgrade to merge through the validated pipeline."}
        finally:
            git("worktree", "remove", "--force", str(STAGING))

    def list_upgrades(self) -> list[dict]:
        drafts = settings.data_dir / "upgrade-drafts"
        out = []
        for f in sorted(drafts.glob("*.json")) if drafts.exists() else []:
            try:
                d = json.loads(f.read_text())
                rc, _ = git("rev-parse", "--verify", d["branch"])
                if rc == 0:
                    out.append({k: d[k] for k in ("branch", "goal", "tests_passed")})
            except (ValueError, KeyError):
                continue
        return out


updater = Updater()
