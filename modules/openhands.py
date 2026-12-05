"""OpenHands – autonomous software-development agent (OpenHands Software Agent SDK).

Install (no sudo): ``openhands-sdk`` + ``openhands-tools`` in their own virtualenv. Each task runs in a worker
process inside a bubblewrap sandbox:
  * the project is a git *worktree* on a new branch – the live tree is never edited;
  * the whole filesystem is read-only except that worktree and the agent's scratch home;
  * JARVIS secrets (~/.config/jarvis-core), ~/.ssh and ~/.gnupg are hidden; /tmp is private;
  * no-new-privileges is set, so sudo/pkexec cannot escalate (privileged operations are impossible inside);
  * the OpenAI key is removed from the environment before the agent's terminal starts.
Results come back as a branch + diff. For JARVIS's own code the change then goes through the Evolution
pipeline (full validation, then deploy_upgrade with approval, backup and rollback). For other repositories,
merging the branch needs approval.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from core.config import ROOT_DIR
from modules.base import (MODULES_DIR, WORKERS, Field, Module, ModuleError, ensure_venv, module_python, pkg_version,
                          run_logged)
from modules.manager import manager

HOME = MODULES_DIR / "openhands"
WORK = HOME / "work"
AGENT_HOME = HOME / "agent-home"


def git(*args, cwd) -> tuple[int, str]:
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=300)
    return p.returncode, (p.stdout + p.stderr).strip()


class OpenHands(Module):
    id = "openhands"
    name = "OpenHands"
    description = "Software-development agent: inspects repositories, writes and modifies code, investigates errors and runs tests – sandboxed, on a separate branch."
    homepage = "https://openhands.dev/"
    kind = "python-library"
    deep_check_ttl = 1800   # the check starts the real tool in its sandbox: at most every 30 min unless asked
    agent = "software_dev"
    update_source = ("pypi", "openhands-sdk")
    requirements = "openhands-sdk + openhands-tools (own venv, ~600 MB), bubblewrap (present). Uses the OpenAI key."
    fields = [
        Field("model", "Model (OpenAI)", default="gpt-4.1"),
        Field("max_iterations", "Max agent steps", default=40, kind="number"),
        Field("timeout", "Timeout (seconds)", default=1800, kind="number"),
    ]

    def check_installed(self):
        v = pkg_version(module_python(self.id), "openhands-sdk")
        if not v:
            return False, "OpenHands SDK not installed"
        if not shutil.which("bwrap"):
            return False, "bubblewrap (bwrap) missing – required for the sandbox"
        return True, f"openhands-sdk {v}, openhands-tools {pkg_version(module_python(self.id), 'openhands-tools')}"

    def version(self):
        return pkg_version(module_python(self.id), "openhands-sdk")

    def check_configured(self):
        from core import config
        return (True, "OpenAI key set") if config.get("openai_api_key") else (False, "OpenAI API key missing")

    def check_connection(self):
        p = subprocess.run(self._sandbox(WORKERS) + [str(module_python(self.id)), "-I", str(WORKERS / "openhands_worker.py"), "--check"],
                           capture_output=True, text=True, timeout=120)
        line = next((ln for ln in reversed(p.stdout.splitlines()) if ln.startswith("{")), None)
        if p.returncode or not line:
            raise ModuleError("sandboxed worker failed: " + (p.stderr or p.stdout)[-400:])
        j = json.loads(line)
        return True, f"OpenHands SDK {j['sdk']} loads inside the sandbox"

    # ------------------------------------------------------------- sandbox
    def _sandbox(self, workspace: Path) -> list[str]:
        home = Path.home()
        AGENT_HOME.mkdir(parents=True, exist_ok=True)
        argv = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
                "--unshare-pid", "--unshare-ipc", "--die-with-parent", "--new-session"]
        for hidden in (home / ".config/jarvis-core", home / ".ssh", home / ".gnupg", home / ".local/share/jarvis-core"):
            if hidden.exists():
                argv += ["--tmpfs", str(hidden)]
        argv += ["--bind", str(AGENT_HOME), str(AGENT_HOME), "--bind", str(workspace), str(workspace),
                 "--ro-bind", str(module_python(self.id).parent.parent), str(module_python(self.id).parent.parent),
                 "--setenv", "HOME", str(AGENT_HOME), "--chdir", str(workspace)]
        return argv

    # ------------------------------------------------------------- tasks
    def run_task(self, repo: str, task: str, max_iterations: int | None = None) -> dict:
        from core import config
        from core.computer_control.files import resolve
        repo_path = resolve(repo)
        rc, top = git("rev-parse", "--show-toplevel", cwd=repo_path)
        if rc:
            raise ModuleError(f"{repo_path} is not a git repository")
        repo_path = Path(top)
        is_jarvis = repo_path.resolve() == ROOT_DIR.resolve()
        title = re.sub(r"\s+", " ", task)[:80]
        if is_jarvis:
            from evolution import development as dev
            tid = dev._task("openhands", f"OpenHands: {title}", task, target="core")
            tree, branch = dev.create_worktree(tid, "oh-" + title)
            dev.log_task(tid, f"OpenHands working in {tree} on {branch}", "running", branch=branch, workspace=str(tree))
        else:
            tid = None
            tag = time.strftime("%Y%m%d-%H%M%S")
            branch = f"openhands/{tag}-{re.sub(r'[^a-z0-9]+', '-', title.lower())[:30].strip('-')}"
            tree = WORK / f"{repo_path.name}-{tag}"
            WORK.mkdir(parents=True, exist_ok=True)
            rc, out = git("worktree", "add", "-b", branch, str(tree), "HEAD", cwd=repo_path)
            if rc:
                raise ModuleError(f"could not create worktree: {out}")
        venv_hint = (f"\n\nEnvironment notes: you are working on a separate git branch in {tree}. Python for this project: "
                     f"{repo_path / '.venv/bin/python'} (if it exists). Do not use sudo (not available). Run the project's tests "
                     "before finishing and report what you changed and the test results.")
        job = {"workspace": str(tree), "task": task + venv_hint, "model": self.cfg("model"),
               "max_iterations": int(max_iterations or self.cfg("max_iterations"))}
        sandbox = self._sandbox(tree)
        if (repo_path / ".venv").exists():
            sandbox[sandbox.index("--setenv"):sandbox.index("--setenv")] = ["--ro-bind", str(repo_path / ".venv"), str(repo_path / ".venv")]
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8", "OPENAI_API_KEY": config.get("openai_api_key") or "",
               "LITELLM_LOG": "ERROR", "OPENHANDS_SUPPRESS_BANNER": "1"}
        try:
            p = subprocess.run(sandbox + [str(module_python(self.id)), "-I", str(WORKERS / "openhands_worker.py")],
                               input=json.dumps(job), capture_output=True, text=True, env=env, timeout=int(self.cfg("timeout")))
            line = next((ln for ln in reversed(p.stdout.splitlines()) if ln.startswith("{")), None)
            report = json.loads(line) if line else {"ok": False, "error": "no report: " + self.redact(p.stderr[-800:])}
        except subprocess.TimeoutExpired:
            report = {"ok": False, "error": f"timed out after {self.cfg('timeout')}s"}
        # stage the agent's work, never bytecode/caches it generated while running tests
        git("add", "-A", "--", ".", ":(exclude,glob)**/__pycache__/**", ":(exclude,glob)**/*.pyc",
            ":(exclude,glob)**/.pytest_cache/**", cwd=tree)
        rc, stat = git("diff", "--cached", "--stat", cwd=tree)
        rc, names = git("diff", "--cached", "--name-only", cwd=tree)
        changed = [n for n in names.splitlines() if n]
        rc, diff = git("diff", "--cached", cwd=tree)
        res = {"ok": bool(report.get("ok")), "repo": str(repo_path), "branch": branch, "workspace": str(tree),
               "agent_status": report.get("status"), "agent_summary": report.get("final"), "steps": report.get("steps", [])[-25:],
               "n_steps": report.get("n_steps"), "seconds": report.get("seconds"), "error": report.get("error"),
               "changed": changed, "diffstat": stat, "diff": diff[-12000:]}
        if changed:
            git("-c", "user.name=JARVIS (OpenHands)", "-c", "user.email=jarvis@localhost", "commit", "-q", "-m",
                f"OpenHands: {title}\n\n{(report.get('final') or '')[:1500]}", cwd=tree)
        if is_jarvis:
            res["task_id"] = tid
            self._validate_jarvis(tid, tree, changed, res)
        else:
            res["next"] = "Review the diff. Merge with openhands_merge (approval required)." if changed else "No changes were made."
        return res

    def _validate_jarvis(self, tid, tree, changed, res):
        from evolution import development as dev, testing
        if not res["ok"] or not changed:
            dev.log_task(tid, f"OpenHands finished without usable changes: {res.get('error') or 'no changes'}", "failed",
                         result=json.dumps({k: res[k] for k in ("ok", "error", "changed")}))
            res["next"] = "No deployable change."
            return
        result = testing.validate_tree(tree, f"task-{tid}", changed)
        res["validation"] = {"passed": result["passed"], "run_id": result["run_id"], "failed": result["failed"]}
        if result["passed"]:
            dev.log_task(tid, f"Validation passed (run #{result['run_id']})", "ready", result=json.dumps({"ok": True, "changed": changed}))
            res["next"] = f"Validated. Deploy with deploy_upgrade task_id={tid} (approval, staged tests, backup and automatic rollback)."
        else:
            dev.log_task(tid, f"Validation failed: {'; '.join(result['failed'])[:300]}", "failed")
            res["next"] = "Validation failed – the change will not be deployed. Ask OpenHands to fix the failures, or discard."

    def merge(self, repo: str, branch: str) -> dict:
        from core.computer_control.files import resolve
        repo_path = resolve(repo)
        if repo_path.resolve() == ROOT_DIR.resolve():
            raise ModuleError("JARVIS's own code is deployed through the Evolution pipeline (deploy_upgrade), not merged directly")
        if not branch.startswith("openhands/"):
            raise ModuleError("Only OpenHands branches can be merged with this tool")
        rc, dirty = git("status", "--porcelain", cwd=repo_path)
        if dirty:
            raise ModuleError("Repository has uncommitted changes – commit or stash them first")
        rc, out = git("merge", "--no-ff", "-m", f"Merge {branch} (OpenHands via JARVIS)", branch, cwd=repo_path)
        if rc:
            git("merge", "--abort", cwd=repo_path)
            raise ModuleError(f"merge failed and was aborted: {out[-500:]}")
        return {"merged": branch, "into": str(repo_path), "output": out[-500:]}

    # ------------------------------------------------------------- lifecycle
    def install_plan(self):
        return {"supported": True, "needs_sudo": False, "download_mb": 600,
                "steps": [f"Virtualenv {HOME}/venv", "pip install openhands-sdk openhands-tools",
                          "Tasks run in a bubblewrap sandbox on a separate git branch"]}

    def install(self, progress):
        py = ensure_venv(self.id, progress)
        run_logged([str(py), "-m", "pip", "install", "-q", "openhands-sdk", "openhands-tools"], progress, timeout=3600)
        return {"installed": self.version()}

    def update(self, progress):
        before = self.version()
        run_logged([str(module_python(self.id)), "-m", "pip", "install", "-q", "--upgrade", "openhands-sdk", "openhands-tools"], progress, timeout=3600)
        return {"from": before, "to": self.version()}

    def instructions(self):
        return ("Ask e.g. 'use OpenHands to fix the failing tests in ~/projects/foo'. Work happens on a new branch in a sandbox; "
                "nothing reaches your code until you approve the merge (or, for JARVIS itself, the validated deploy).")

    def selftest(self):
        """Throw-away repo with a real bug; OpenHands must fix it and the test must pass."""
        from core.config import settings
        repo = settings.data_dir / "modules" / "openhands-selftest"
        shutil.rmtree(repo, ignore_errors=True)
        repo.mkdir(parents=True)
        (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n")
        (repo / "test_calc.py").write_text("from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n")
        git("init", "-q", cwd=repo)
        git("-c", "user.name=t", "-c", "user.email=t@l", "add", "-A", cwd=repo)
        git("-c", "user.name=t", "-c", "user.email=t@l", "commit", "-qm", "init", cwd=repo)
        res = self.run_task(str(repo), "The test in test_calc.py fails. Find and fix the bug in calc.py, then run the test with "
                            "`python3 -c \"import test_calc; test_calc.test_add(); print('PASS')\"`.", max_iterations=15)
        fixed = (Path(res["workspace"]) / "calc.py").read_text()
        ok = res["ok"] and "a + b" in fixed and "calc.py" in res["changed"]
        return {"ok": ok, "detail": f"{res['n_steps']} steps, {res['seconds']}s, changed {res['changed']}, error={res.get('error')}"}


mod = manager.register(OpenHands())


def _protected(a):
    from core.computer_control.files import resolve
    try:
        return resolve(a.get("repo", "")).resolve() == ROOT_DIR.resolve()
    except Exception:
        return True


@manager.tool("openhands", "openhands_task", "Delegate a software-development task to the OpenHands coding agent: inspect a git repository, "
              "write/modify code, investigate errors, run tests. Works sandboxed on a new branch; returns steps, summary and diff.",
              {"properties": {"repo": {"type": "string", "description": "Path to a git repository"},
                              "task": {"type": "string"}, "max_iterations": {"type": "integer"}}, "required": ["repo", "task"]},
              risk="moderate")
def openhands_task(a):
    return mod.run_task(a["repo"], a["task"], a.get("max_iterations"))


@manager.tool("openhands", "openhands_merge", "Merge an OpenHands branch into its repository (not for JARVIS itself – use deploy_upgrade).",
              {"properties": {"repo": {"type": "string"}, "branch": {"type": "string"}}, "required": ["repo", "branch"]},
              risk="dangerous", local_approval_only=_protected)
def openhands_merge(a):
    return mod.merge(a["repo"], a["branch"])
