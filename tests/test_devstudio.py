"""Developer Studio: saves never overwrite changes made elsewhere, every save is undoable, JARVIS's own code needs
approval, git works on a real repository, pushing always needs approval, only detected tasks can be run."""
import json
import subprocess
from pathlib import Path

import pytest

import agents  # noqa: F401
from core import devstudio as ds
from core.computer_control import files
from core.config import ROOT_DIR
from core.orchestration.registry import registry
from security.auth import Principal

DESK = Principal(username="owner", client="desktop")


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "proj"
    r.mkdir()
    g = lambda *a: subprocess.run(["git", *a], cwd=r, check=True, capture_output=True)
    g("init", "-q", "-b", "main"); g("config", "user.email", "t@example.com"); g("config", "user.name", "T")
    (r / "app.py").write_text("print('hi')\n")
    (r / "package.json").write_text(json.dumps({"scripts": {"build": "echo built", "test": "echo ok"}}))
    (r / "tests").mkdir()
    g("add", "."); g("commit", "-qm", "init")
    return r


def test_read_and_conflict_safe_save(repo):
    f = repo / "app.py"
    r = ds.read_text(str(f))
    assert r["content"] == "print('hi')\n" and len(r["hash"]) == 64
    f.write_text("changed elsewhere\n")                              # another editor / Claude Code session
    with pytest.raises(FileExistsError, match="changed outside"):
        ds.write_text(str(f), "mine\n", r["hash"])
    assert f.read_text() == "changed elsewhere\n"
    with pytest.raises(FileExistsError):                             # no hash = never blind-overwrite
        ds.write_text(str(f), "mine\n")
    cur = ds.read_text(str(f))
    w = ds.write_text(str(f), "mine\n", cur["hash"])
    assert f.read_text() == "mine\n" and w["hash"] != cur["hash"]
    files.undo(w["op_id"])                                           # undo restores the previous version
    assert f.read_text() == "changed elsewhere\n"


def test_create_and_undo_new_file(repo):
    p = repo / "src" / "new.py"
    w = ds.write_text(str(p), "x = 1\n", create=True)
    assert p.read_text() == "x = 1\n"
    with pytest.raises(FileExistsError):
        ds.write_text(str(p), "again", create=True)
    files.undo(w["op_id"])
    assert not p.exists()


def test_binary_and_huge_files_refused(tmp_path):
    b = tmp_path / "x.bin"; b.write_bytes(b"\0\1\2" * 10)
    with pytest.raises(ValueError, match="binary"):
        ds.read_text(str(b))
    big = tmp_path / "big.txt"; big.write_bytes(b"a" * (ds.MAX_EDIT_BYTES + 1))
    with pytest.raises(ValueError, match="too large"):
        ds.read_text(str(big))


def test_git_status_stage_commit_branch(repo):
    (repo / "app.py").write_text("print('changed')\n")
    (repo / "new.txt").write_text("n\n")
    s = ds.git_status(str(repo))
    states = {c["path"]: c["state"] for c in s["changes"]}
    assert s["branch"] == "main" and states == {"app.py": "modified", "new.txt": "untracked"}
    assert "+print('changed')" in ds.git_diff(str(repo), "app.py")["diff"]
    assert "+n" in ds.git_diff(str(repo), "new.txt")["diff"]
    ds.git_stage(str(repo), ["app.py", "new.txt"])
    assert all(c["staged"] for c in ds.git_status(str(repo))["changes"])
    ds.git_stage(str(repo), ["new.txt"], unstage=True)
    c = ds.git_commit(str(repo), "change app")
    assert c["commit"] and ds.git_status(str(repo))["log"][0]["subject"] == "change app"
    with pytest.raises(ValueError):
        ds.git_commit(str(repo), "  ")
    ds.git_checkout(str(repo), "feature/x", create=True)
    assert ds.git_status(str(repo))["branch"] == "feature/x"
    for bad in ("--force", "a..b", "x;rm"):
        with pytest.raises(ValueError):
            ds.git_checkout(str(repo), bad)
    with pytest.raises(ValueError, match="outside"):
        ds.git_stage(str(repo), ["../../etc/passwd"])


def test_tasks_detected_and_only_those_run(repo, monkeypatch):
    ids = [t["id"] for t in ds.tasks(str(repo))]
    assert {"npm:build", "npm:test", "py:app.py", "pytest"} <= set(ids) or {"npm:build", "npm:test", "pytest"} <= set(ids)
    started = []
    from core.computer_control import jobs
    monkeypatch.setattr(jobs, "start", lambda cmd, cwd=None, requested_by="owner": started.append((cmd, cwd)) or {"job_id": 1})
    r = ds.run_task(str(repo), "npm:build")
    assert started == [("npm run build", str(repo))] and r["task"] == "npm run build"
    with pytest.raises(ValueError):
        ds.run_task(str(repo), "rm -rf /")


def test_risk_rules():
    w = registry.tools["write_code_file"]
    assert w.risk({"path": "~/proj/a.py"})[0] == "moderate"
    own = str(ROOT_DIR / "core" / "devstudio.py")
    assert w.risk({"path": own})[0] == "dangerous" and w.local_approval_only({"path": own})     # JARVIS's own code
    assert w.risk({"path": "/etc/hosts"})[0] == "dangerous"
    assert registry.tools["git_push"].risk == "dangerous"
    assert registry.tools["git_commit"].risk({"path": str(ROOT_DIR)})[0] == "dangerous"
    for n in ("dev_projects", "read_code_file", "git_overview", "git_diff", "project_tasks"):
        assert registry.tools[n].risk == "safe"


def test_ai_cannot_write_jarvis_code_without_approval():
    r = registry.execute("write_code_file", {"path": str(ROOT_DIR / "README_x.md"), "content": "x", "create": True}, DESK)
    assert r.get("pending_approval") and not (ROOT_DIR / "README_x.md").exists()
    from database.db import db
    db.execute("UPDATE approvals SET status='denied' WHERE id=?", (r["approval_id"],))


def test_projects_and_endpoints(repo):
    ds.remember_project(str(repo))
    assert any(p["path"] == str(repo) and p["git"] for p in ds.projects())
    from fastapi.testclient import TestClient
    from backend.api.app import app
    from core.config import settings
    h = {"Authorization": f"Bearer {settings.desktop_token}"}
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        assert c.post("/api/dev/recent", json={"path": str(repo)}, headers=h).json()[0] == str(repo)
        assert c.post("/api/dev/recent", json={"path": "/nonexistent-x"}, headers=h).status_code == 400


def test_missing_repo_lists_real_projects(repo):
    ds.remember_project(str(repo))
    r = registry.execute("git_status", {"path": "~/definitely-not-a-project-xyz"}, DESK)
    assert not r["ok"] and str(repo) in r["error"]
    with pytest.raises(FileNotFoundError, match="projects are"):
        ds.git_status("~/definitely-not-a-project-xyz")
