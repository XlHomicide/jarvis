"""AI Development Centre – surface and coordinate JARVIS's existing development capability, plus project analysis.

Most of what the brief's AI Development section asks for already exists in JARVIS and is NOT duplicated here:
  * inspect projects / understand architecture / identify bugs / propose fixes / write code / run tests / review
    changes / git automation – the Developer agent (agents/developer_agent.py) and Developer Studio;
  * multi-agent orchestration – the orchestrator's delegate/coordinate tools (evolution agent) and Serious Mode;
  * repository analysis – the GitHub Repository Manager (core/github_repos.py);
  * local model integration – the Ollama module; MCP servers – the module manager;
  * implementation reports / history – Serious Mode build missions and the evolution development history.

This module adds one genuinely new, read-only capability – a whole-project analysis (languages, size, tests, git
state) – and an overview that aggregates the above so the Centre has a real backend. It writes nothing and runs no
build; actions happen through the existing approval-gated developer tools."""
from __future__ import annotations

import os
import subprocess
from collections import Counter
from pathlib import Path

CODE_EXT = {".py", ".js", ".ts", ".jsx", ".tsx", ".go", ".rs", ".java", ".kt", ".rb", ".php", ".c", ".h", ".cpp",
            ".cs", ".swift", ".sh", ".lua", ".sql", ".css", ".html", ".vue", ".scala"}
MANIFESTS = {"requirements.txt", "pyproject.toml", "setup.py", "Pipfile", "package.json", "go.mod", "Cargo.toml",
             "Gemfile", "pom.xml", "composer.json", "build.gradle", "Dockerfile", "docker-compose.yml"}
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", "dist", "build", ".next",
             "target", ".pytest_cache", "site-packages"}
MAX_FILES = 40000


class DevError(Exception):
    """A bad request or a refused development operation."""


def _safe_dir(path: str) -> Path:
    if not (path or "").strip():
        raise DevError("A project path is required.")
    p = Path(os.path.expanduser(path.strip())).resolve()
    home = Path.home().resolve()
    if p != home and home not in p.parents:
        raise DevError("Project analysis is limited to directories inside your home.")
    if not p.is_dir():
        raise DevError(f"Not a directory: {p}")
    return p


def _git(p: Path, *args: str) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(p), *args], capture_output=True, text=True, timeout=20, check=False)
        return r.stdout.strip() if r.returncode == 0 else None
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None


def analyze_project(path: str) -> dict:
    """Read-only analysis of a project: languages, file/line counts, manifests, test presence and git state."""
    root = _safe_dir(path)
    by_ext: Counter = Counter()
    loc = 0
    total_files = 0
    total_bytes = 0
    manifests: list[str] = []
    has_tests = False
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            total_files += 1
            if total_files > MAX_FILES:
                break
            fp = Path(dirpath) / fn
            if fn in MANIFESTS and str(fp.parent.relative_to(root)).count("/") < 2:
                manifests.append(fn)
            low = fn.lower()
            if "test" in low or "spec" in low or "tests" in Path(dirpath).name.lower():
                has_tests = True
            ext = fp.suffix.lower()
            try:
                sz = fp.stat().st_size
            except OSError:
                continue
            total_bytes += sz
            if ext in CODE_EXT:
                by_ext[ext] += 1
                if sz < (2 << 20):
                    try:
                        with fp.open("rb") as fh:
                            loc += sum(1 for _ in fh)
                    except OSError:
                        pass
    languages = [{"ext": e, "files": c} for e, c in by_ext.most_common(15)]
    is_git = _git(root, "rev-parse", "--is-inside-work-tree") == "true"
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD") if is_git else None
    rev = _git(root, "rev-parse", "--short", "HEAD") if is_git else None
    dirty = _git(root, "status", "--porcelain") if is_git else None
    return {
        "path": str(root), "name": root.name, "total_files": min(total_files, MAX_FILES),
        "size_mb": round(total_bytes / 1048576, 1), "lines_of_code": loc,
        "languages": languages, "manifests": sorted(set(manifests)), "has_tests": has_tests,
        "git": {"is_repo": is_git, "branch": branch, "rev": rev,
                "dirty_files": len([l for l in dirty.splitlines() if l]) if dirty else 0} if is_git
        else {"is_repo": False},
        "note": "Read-only analysis. Use the Developer tools (analyse_code, run_tests, git_*) to act on the project.",
    }


def capability_overview() -> dict:
    """Aggregate JARVIS's existing development capability so the Centre reflects the real backend."""
    from core.orchestration.registry import registry
    dev_tools = sorted(t.name for t in registry.tools.values() if t.agent == "developer")
    orch_tools = sorted(t.name for t in registry.tools.values()
                        if t.agent == "evolution" and ("delegate" in t.name or "coordinate" in t.name or "agent" in t.name))

    local_models = {"module": "ollama", "status": "unknown"}
    try:
        from modules.manager import manager
        if "ollama" in manager.modules:
            h = manager.health("ollama")
            local_models = {"module": "ollama", "status": h.get("status"), "installed": h.get("installed"),
                            "operational": h.get("operational")}
    except Exception:
        pass

    missions = []
    try:
        from core import serious_builds
        missions = serious_builds.listing()[:8] if hasattr(serious_builds, "listing") else []
    except Exception:
        missions = []

    return {
        "developer_tools": dev_tools, "developer_tool_count": len(dev_tools),
        "orchestration_tools": orch_tools,
        "repo_manager": "GitHub Repository Manager (gh_search/gh_assess/gh_compare)",
        "local_models": local_models,
        "recent_build_missions": missions,
        "studio": "Developer Studio (code editor, project files, git, run tasks, AI help)",
        "note": "These are live capabilities. The Centre surfaces them; it does not duplicate them.",
    }


__all__ = ["DevError", "analyze_project", "capability_overview"]
