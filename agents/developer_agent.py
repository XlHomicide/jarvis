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
               _p(path={"type": "string", "description": "Repo path (default: JARVIS itself)"}))
def git_status(a):
    repo = resolve(a["path"]) if a.get("path") else ROOT_DIR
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
