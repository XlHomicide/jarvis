"""DEVELOPER AGENT – code analysis, tests, git, debugging, self-upgrade drafts."""
from __future__ import annotations

import ast
import subprocess
from pathlib import Path

from core.computer_control.files import resolve
from core.config import ROOT_DIR
from core.orchestration.registry import registry

D = "developer"


def _p(required=(), **props):
    return {"type": "object", "properties": props, "required": list(required)}


@registry.tool(D, "git_status", "Git status, branch and recent commits of a repository.",
               _p(path={"type": "string", "description": "Repo path (default: JARVIS itself). Unsure of the path? Call dev_projects first."}))
def git_status(a):
    repo = resolve(a["path"]) if a.get("path") else ROOT_DIR
    if not repo.exists():
        from core import devstudio
        raise devstudio._missing(repo)
    def g(*args):
        p = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, timeout=30)
        return (p.stdout or p.stderr).strip()
    return {"repo": str(repo), "branch": g("rev-parse", "--abbrev-ref", "HEAD"), "status": g("status", "--short")[:3000],
            "log": g("log", "--oneline", "-n", "10"), "remotes": g("remote", "-v")}


@registry.tool(D, "analyse_code",
               "Static analysis of Python files in a project: syntax errors, compile check, TODO/FIXME, long functions.",
               _p(path={"type": "string"}))
def analyse_code(a):
    root = resolve(a["path"]) if a.get("path") else ROOT_DIR
    issues, files_checked = [], 0
    for f in root.rglob("*.py"):
        if any(part in (".venv", "venv", "node_modules", "__pycache__", ".git") for part in f.parts):
            continue
        files_checked += 1
        src = f.read_text(errors="replace")
        rel = str(f.relative_to(root))
        try:
            tree = ast.parse(src)
        except SyntaxError as exc:
            issues.append({"file": rel, "line": exc.lineno, "kind": "syntax-error", "msg": exc.msg})
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                length = (node.end_lineno or node.lineno) - node.lineno
                if length > 120:
                    issues.append({"file": rel, "line": node.lineno, "kind": "long-function", "msg": f"{node.name} is {length} lines"})
            if isinstance(node, ast.ExceptHandler) and node.type is None:
                issues.append({"file": rel, "line": node.lineno, "kind": "bare-except", "msg": "bare except"})
        for i, line in enumerate(src.splitlines(), 1):
            if "TODO" in line or "FIXME" in line:
                issues.append({"file": rel, "line": i, "kind": "todo", "msg": line.strip()[:120]})
        if files_checked > 400:
            break
    return {"root": str(root), "files_checked": files_checked, "issues": issues[:200], "issue_count": len(issues)}


@registry.tool(D, "run_tests", "Run a project's test suite (pytest or npm test) and return the result.",
               _p(path={"type": "string"}), risk="moderate")
def run_tests(a):
    root = resolve(a["path"]) if a.get("path") else ROOT_DIR
    if (root / "package.json").exists() and not (root / "tests").exists():
        cmd = ["npm", "test", "--silent"]
    else:
        py = ROOT_DIR / ".venv/bin/python" if root == ROOT_DIR else Path("python3")
        cmd = [str(py), "-m", "pytest", "-q"]
    p = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=900)
    return {"command": " ".join(cmd), "exit_code": p.returncode, "passed": p.returncode == 0,
            "output": (p.stdout + p.stderr)[-6000:]}


@registry.tool(D, "explain_error", "Explain an error message / traceback and suggest fixes.",
               _p(["error"], error={"type": "string"}, context={"type": "string"}))
def explain_error(a):
    from core.intelligence.engine import complete
    return complete(f"Explain this error concisely, identify the likely root cause and give concrete fix steps.\n\n"
                    f"Context: {a.get('context', '')}\n\nError:\n{a['error'][:8000]}", purpose="debug",
                    system="You are an expert Linux and software debugging assistant.")


@registry.tool(D, "check_for_updates", "Check whether a new version of JARVIS is available.")
def check_for_updates(a):
    from updater.manager import updater
    return updater.status()


@registry.tool(D, "propose_self_upgrade",
               "Draft an improvement to JARVIS's own code: OpenAI writes a patch for the given files, it is applied on a "
               "separate git branch and the test suite runs. Nothing goes live without approval.",
               _p(["goal", "files"], goal={"type": "string"}, files={"type": "array", "items": {"type": "string"}}),
               risk="moderate")
def propose_self_upgrade(a):
    from updater.manager import updater
    return updater.propose_upgrade(a["goal"], a["files"])


@registry.tool(D, "apply_update",
               "Apply a JARVIS update (default: latest from GitHub) or an upgrade branch through the validated pipeline "
               "(staging, tests, backup, migrate, restart, automatic rollback on failure).",
               _p(branch={"type": "string"}), risk="dangerous", local_approval_only=True)
def apply_update(a):
    from updater.manager import updater
    return updater.apply(a.get("branch"), kind="upgrade" if a.get("branch") else "update")


# ------------------------------------------------------------------ Developer Studio (stage 5)
from agents.file_agent import _scoped  # noqa: E402
from core import devstudio as ds  # noqa: E402
from core.computer_control import files as _files  # noqa: E402


def _in_jarvis(a, *keys) -> bool:
    for k in keys:
        if a.get(k):
            p = _files.resolve(a[k])
            if p == ROOT_DIR or ROOT_DIR in p.parents:
                return True
    return False


def _write_risk(*keys, base="moderate"):
    """Inside home: ``base``. JARVIS's own code: privileged (self-changes go through the tested evolution pipeline, or
    the owner approves them here). Outside home: privileged."""
    scoped = _scoped(base, *keys)

    def risk(a):
        if _in_jarvis(a, *keys):
            return "dangerous", "Changes JARVIS's own code – needs your approval at the computer."
        return scoped["risk"](a)
    return {"risk": risk, "local_approval_only": lambda a: _in_jarvis(a, *keys) or scoped["local_approval_only"](a)}


@registry.tool(D, "dev_projects", "The owner's code projects with their real paths (git repositories under home and recently opened "
               "folders). Call this before guessing a project's path.")
def dev_projects(a):
    return ds.projects()


@registry.tool(D, "read_code_file", "Read a source/text file (content plus a hash needed to save changes safely).",
               _p(["path"], path={"type": "string"}))
def read_code_file(a):
    return ds.read_text(a["path"])


@registry.tool(D, "write_code_file", "Save a text/source file. To change an existing file pass expected_hash from read_code_file "
               "(the save is refused if the file changed meanwhile); create=true makes a new file. The previous version is "
               "kept and the save can be undone from file history.",
               _p(["path", "content"], path={"type": "string"}, content={"type": "string"}, expected_hash={"type": "string"},
                  create={"type": "boolean"}), **_write_risk("path"))
def write_code_file(a):
    return ds.write_text(a["path"], a["content"], a.get("expected_hash"), bool(a.get("create")))


@registry.tool(D, "git_overview", "Git status of a repository: branch, upstream, changed files (staged/unstaged/untracked), recent commits, branches.",
               _p(["path"], path={"type": "string"}))
def git_overview(a):
    return ds.git_status(a["path"])


@registry.tool(D, "git_diff", "The diff of a repository or one file (staged=true for what will be committed).",
               _p(["path"], path={"type": "string"}, file={"type": "string"}, staged={"type": "boolean"}))
def git_diff(a):
    return ds.git_diff(a["path"], a.get("file"), bool(a.get("staged")))


@registry.tool(D, "git_stage", "Stage (or unstage=true) files for the next commit.",
               _p(["path", "files"], path={"type": "string"}, files={"type": "array", "items": {"type": "string"}}, unstage={"type": "boolean"}),
               **_write_risk("path"))
def git_stage(a):
    return ds.git_stage(a["path"], a["files"], bool(a.get("unstage")))


@registry.tool(D, "git_commit", "Commit the staged changes with a message (local only – nothing is pushed).",
               _p(["path", "message"], path={"type": "string"}, message={"type": "string"}), **_write_risk("path"))
def git_commit(a):
    return ds.git_commit(a["path"], a["message"])


@registry.tool(D, "git_switch_branch", "Switch to a branch, or create it (create=true). Git refuses if uncommitted work would be lost.",
               _p(["path", "branch"], path={"type": "string"}, branch={"type": "string"}, create={"type": "boolean"}), **_write_risk("path"))
def git_switch_branch(a):
    return ds.git_checkout(a["path"], a["branch"], bool(a.get("create")))


@registry.tool(D, "git_pull", "Pull the current branch from its upstream (fast-forward only).",
               _p(["path"], path={"type": "string"}), **_write_risk("path"))
def git_pull(a):
    return ds.git_sync(a["path"], "pull")


@registry.tool(D, "git_push", "Push the current branch to its remote. Publishes code, so it always needs the owner's approval.",
               _p(["path"], path={"type": "string"}), risk="dangerous")
def git_push(a):
    return ds.git_sync(a["path"], "push")


@registry.tool(D, "project_tasks", "Run tasks detected in a project (npm scripts, pytest, make targets, main.py, dotnet, cargo, go).",
               _p(["path"], path={"type": "string"}))
def project_tasks(a):
    return ds.tasks(a["path"])


@registry.tool(D, "run_project_task", "Start one of the project's detected tasks (by id from project_tasks) as a background job; "
               "follow it with job_status.", _p(["path", "task_id"], path={"type": "string"}, task_id={"type": "string"}),
               **_scoped("moderate", "path"))
def run_project_task(a):
    return ds.run_task(a["path"], a["task_id"])


@registry.tool(D, "open_in_developer_studio", "Open a project (and optionally a file in it) in Developer Studio on the owner's screen.",
               _p(["path"], path={"type": "string", "description": "project folder"}, file={"type": "string"}))
def open_in_developer_studio(a, ctx):
    from urllib.parse import quote
    from core.events import bus
    p = _files.resolve(a["path"])
    proj = p if p.is_dir() else p.parent
    f = a.get("file") or (str(p) if p.is_file() else None)
    ds.remember_project(str(proj))
    route = f"devstudio?project={quote(str(proj))}" + (f"&file={quote(str(_files.resolve(f)))}" if f else "")
    kind = "desktop" if ctx.principal.client == "desktop" else "remote"
    bus.publish("ui.command", {"client": kind, "action": "open", "app": "devstudio", "route": route})
    return {"opened": str(proj), "file": f}
