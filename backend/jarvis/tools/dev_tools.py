"""Developer-mode tools: projects, code reading/editing, analysis, tests, git, backups."""

from __future__ import annotations

import asyncio
import os
import shlex
import tarfile
import time
from pathlib import Path
from typing import Any

from jarvis.ai.tools import RiskAssessment, ToolContext, ToolResult, tool
from jarvis.security.command_policy import Risk
from jarvis.services.files import human
from jarvis.services.projects import SKIP_DIRS, find_venv, unified_diff


def _project(ctx: ToolContext, ident: str) -> dict[str, Any]:
    return ctx.app.projects.require(ident)


def _resolve_in_project(ctx: ToolContext, path: str, project: str | None) -> Path:
    if project:
        root = Path(_project(ctx, project)["path"])
        p = Path(os.path.expanduser(path))
        return (p if p.is_absolute() else root / p).resolve()
    return Path(os.path.expanduser(path)).resolve()


@tool("list_projects", "Registered projects with paths and types.", "dev")
async def list_projects(ctx: ToolContext) -> ToolResult:
    rows = ctx.app.projects.list()
    return ToolResult(True, f"{len(rows)} project(s): " + ", ".join(r["name"] for r in rows),
                      [{k: r.get(k) for k in ("name", "path", "kind", "description", "exists", "indexed_at", "meta")} for r in rows])


@tool("discover_projects", "Scan folders for code projects (Python, Node, Discord bots) that could be registered.", "dev", timeout=180)
async def discover_projects(ctx: ToolContext, roots: list[str] | None = None) -> ToolResult:
    s = ctx.app.settings.current.system
    rows = await ctx.app.projects.discover(roots or s.project_scan_roots, s.project_scan_depth)
    return ToolResult(True, f"{len(rows)} project(s) found", rows)


@tool("register_project", "Register a project directory under a name so JARVIS can inspect, index and manage it.", "dev",
      Risk.LOW, mutates=True)
async def register_project(ctx: ToolContext, name: str, path: str, description: str = "") -> ToolResult:
    try:
        p = ctx.app.projects.register(name, path, description)
    except FileNotFoundError as exc:
        return ToolResult.fail(str(exc))
    ctx.app.refresh_protected_projects()
    try:
        ctx.app.memory.add(f"Project {name} is located at {p['path']} ({p['kind']}).", kind="location", project=name,
                           source="system", importance=4)
    except Exception:
        pass
    idx = await ctx.app.projects.index(p["id"])
    return ToolResult(True, f"Registered {name} at {p['path']} ({p['kind']}); indexed {idx['files']} files", {"project": p, "index": idx},
                      verified=True)


@tool("project_overview", "Understand a whole project: structure tree, size, languages, largest files, README, git state. "
      "Indexes the project first if needed.", "dev", timeout=180)
async def project_overview(ctx: ToolContext, project: str) -> ToolResult:
    try:
        p = _project(ctx, project)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    if not p.get("indexed_at") or time.time() - (p.get("indexed_at") or 0) > 3600:
        await ctx.app.projects.index(p["id"])
    ov = ctx.app.projects.overview(p["id"])
    ov["git"] = await ctx.app.projects.git_status(p["path"])
    return ToolResult(True, f"{p['name']}: {ov['file_count']} files, {ov['total_lines']} lines", ov)


@tool("index_project", "Re-index a project's files, symbols and imports.", "dev", Risk.LOW, mutates=False, timeout=300)
async def index_project(ctx: ToolContext, project: str) -> ToolResult:
    try:
        r = await ctx.app.projects.index(project)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    return ToolResult(True, f"indexed {r['files']} files ({r['lines']} lines)", r)


@tool("search_code", "Search a project's source for text or a regex (ripgrep when available).", "dev", timeout=90)
async def search_code(ctx: ToolContext, project: str, pattern: str, regex: bool = False, glob: str = "",
                      case_sensitive: bool = False) -> ToolResult:
    try:
        p = _project(ctx, project)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    r = await ctx.app.projects.search_code(p["path"], pattern, glob, regex, case_sensitive)
    return ToolResult(True, f"{r['count']} match(es)", r)


@tool("find_symbol", "Find where functions/classes matching a name are defined in an indexed project.", "dev")
async def find_symbol(ctx: ToolContext, project: str, name: str) -> ToolResult:
    try:
        rows = ctx.app.projects.find_symbol(project, name)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    return ToolResult(True, f"{len(rows)} file(s)", rows)


def _edit_risk(ctx: ToolContext, args: dict[str, Any]) -> RiskAssessment:
    try:
        p = _resolve_in_project(ctx, args.get("path", ""), args.get("project"))
    except KeyError as exc:
        return RiskAssessment(Risk.MEDIUM, [str(exc)])
    c = ctx.app.path_policy.check_write(str(p))
    risk = max(c.risk, Risk.MEDIUM)
    from jarvis.core.paths import INSTALL_ROOT

    if ctx.app.path_policy.is_within(p, INSTALL_ROOT / "backend" / "jarvis"):
        risk = Risk.HIGH
        c.reasons.append("modifies JARVIS' own runtime (use propose_patch for self-improvement)")
    preview = ""
    if "old_text" in args and p.exists():
        preview = f"\n--- replace ---\n{str(args.get('old_text'))[:400]}\n--- with ---\n{str(args.get('new_text'))[:400]}"
    elif "content" in args:
        preview = f"\n({len(args.get('content') or '')} characters)"
    return RiskAssessment(risk, c.reasons, f"edit {p}{preview}")


async def _post_edit_check(path: Path) -> dict[str, Any]:
    if path.suffix == ".py":
        try:
            compile(path.read_text("utf-8"), str(path), "exec")
            return {"syntax_ok": True}
        except SyntaxError as exc:
            return {"syntax_ok": False, "syntax_error": f"line {exc.lineno}: {exc.msg}"}
    if path.suffix == ".json":
        import json

        try:
            json.loads(path.read_text("utf-8"))
            return {"syntax_ok": True}
        except ValueError as exc:
            return {"syntax_ok": False, "syntax_error": str(exc)}
    return {}


@tool("edit_file", "Replace an exact snippet of text in a file (backs the file up first, shows a diff, checks syntax after). "
      "old_text must match exactly once unless replace_all.", "dev", Risk.MEDIUM, risk_fn=_edit_risk)
async def edit_file(ctx: ToolContext, path: str, old_text: str, new_text: str, project: str | None = None,
                    replace_all: bool = False) -> ToolResult:
    try:
        p = _resolve_in_project(ctx, path, project)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    if not p.is_file():
        return ToolResult.fail(f"{p} is not a file")
    async with ctx.app.locks.hold([str(p)], owner=ctx.task_id or ctx.request_id or ctx.agent):
        text = p.read_text("utf-8")
        count = text.count(old_text)
        if count == 0:
            return ToolResult.fail("old_text was not found in the file (it must match exactly, including indentation).")
        if count > 1 and not replace_all:
            return ToolResult.fail(f"old_text occurs {count} times; include more context or set replace_all=true.")
        new = text.replace(old_text, new_text) if replace_all else text.replace(old_text, new_text, 1)
        backup = ctx.app.projects.backup_file(p, reason="edit_file", task_id=ctx.task_id)
        p.write_text(new, "utf-8")
    check = await _post_edit_check(p)
    diff = unified_diff(text, new, p.name)
    ok = check.get("syntax_ok", True)
    return ToolResult(ok, f"edited {p.name} ({count if replace_all else 1} replacement(s))" + ("" if ok else " — SYNTAX ERROR introduced"),
                      {"path": str(p), "diff": diff[:6000], "backup": backup, **check},
                      error="" if ok else f"edit introduced a syntax error ({check.get('syntax_error')}); restore with restore_file_backup",
                      verified=ok)


@tool("write_file", "Create or overwrite a file with the given content (existing files are backed up first).", "dev", Risk.MEDIUM,
      risk_fn=_edit_risk)
async def write_file(ctx: ToolContext, path: str, content: str, project: str | None = None, overwrite: bool = False) -> ToolResult:
    try:
        p = _resolve_in_project(ctx, path, project)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    if p.exists() and not overwrite:
        return ToolResult.fail(f"{p} already exists; set overwrite=true to replace it.")
    async with ctx.app.locks.hold([str(p)], owner=ctx.task_id or ctx.request_id or ctx.agent):
        old = p.read_text("utf-8", errors="replace") if p.exists() else ""
        backup = ctx.app.projects.backup_file(p, reason="write_file", task_id=ctx.task_id) if p.exists() else None
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, "utf-8")
    check = await _post_edit_check(p)
    ok = check.get("syntax_ok", True)
    return ToolResult(ok, f"wrote {p} ({len(content)} chars)", {"path": str(p), "backup": backup,
                                                                "diff": unified_diff(old, content, p.name)[:6000], **check},
                      error="" if ok else f"file has a syntax error: {check.get('syntax_error')}", verified=ok)


@tool("syntax_check", "Check Python/JSON/TOML/YAML (and JS when listed) files of a project for syntax errors.", "dev", timeout=180)
async def syntax_check(ctx: ToolContext, project: str, files: list[str] | None = None) -> ToolResult:
    try:
        p = _project(ctx, project)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    r = await ctx.app.projects.syntax_check(p["path"], files)
    return ToolResult(True, f"{r['checked']} files checked, {len(r['errors'])} error(s)", r, verified=True)


@tool("static_analysis", "Lint a project (ruff/pyflakes if installed, otherwise built-in AST checks).", "dev", timeout=200)
async def static_analysis(ctx: ToolContext, project: str, files: list[str] | None = None) -> ToolResult:
    try:
        p = _project(ctx, project)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    r = await ctx.app.projects.static_analysis(p["path"], files)
    return ToolResult(True, f"{r['tool']}: {r['count']} issue(s)", r)


@tool("dependency_report", "Compare a Python project's imports with its requirements and its virtualenv (missing/unused/not installed).",
      "dev", timeout=120)
async def dependency_report(ctx: ToolContext, project: str) -> ToolResult:
    try:
        p = _project(ctx, project)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    r = await ctx.app.projects.dependency_report(p["path"])
    missing = r.get("not_installed_in_venv") or []
    return ToolResult(True, f"{len(r['imported_but_not_declared'])} undeclared, {len(missing)} not installed in venv", r)


@tool("find_duplicate_code", "Find duplicate Discord commands, functions defined in several files and identical function bodies.",
      "dev", timeout=180)
async def find_duplicate_code(ctx: ToolContext, project: str) -> ToolResult:
    try:
        p = _project(ctx, project)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    r = await ctx.app.projects.find_duplicates(p["path"])
    return ToolResult(True, f"{len(r['duplicate_discord_commands'])} duplicate Discord command(s) out of {r['discord_command_count']}", r)


def _tests_risk(ctx: ToolContext, args: dict[str, Any]) -> RiskAssessment:
    return RiskAssessment(Risk.MEDIUM, ["runs the project's test suite (executes project code)"], f"run tests for {args.get('project')}")


@tool("run_tests", "Run a project's automated tests (pytest / npm test auto-detected, or a custom command) and report real results.",
      "dev", Risk.MEDIUM, risk_fn=_tests_risk, timeout=1900)
async def run_tests(ctx: ToolContext, project: str, command: str | None = None, timeout_s: int = 900) -> ToolResult:
    try:
        p = _project(ctx, project)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    cmd = command or ctx.app.projects.detect_test_command(p["path"])
    if not cmd:
        return ToolResult.fail("No test suite detected for this project (no tests/ dir, pytest config or npm test script).")
    a = ctx.app.command_policy.analyze(cmd)
    if a.risk >= Risk.HIGH:
        return ToolResult.fail("Refusing: the test command itself is high-risk (" + "; ".join(a.reasons) + ")")
    res = await ctx.app.terminal.run(cmd, cwd=p["path"], timeout=min(timeout_s, 1800), task_id=ctx.task_id, agent=ctx.agent)
    out = (res.stdout + "\n" + res.stderr).strip()
    import re

    summary_line = next((line for line in reversed(out.splitlines()) if re.search(r"\b(passed|failed|error|tests?)\b", line, re.I)), "")
    ok = res.exit_code == 0
    if res.exit_code == 5 and "pytest" in cmd:
        return ToolResult(False, "pytest collected no tests", {"command": cmd, "output": out[-4000:]}, error="no tests were collected",
                          verified=False)
    return ToolResult(ok, summary_line.strip() or f"exit code {res.exit_code}",
                      {"command": cmd, "exit_code": res.exit_code, "duration": round(res.duration, 1),
                       "output_tail": out[-6000:], "timed_out": res.timed_out},
                      error="" if ok else "tests failed", verified=ok)


@tool("git_status", "Git branch, uncommitted changes and recent commits for a project.", "dev")
async def git_status(ctx: ToolContext, project: str) -> ToolResult:
    try:
        p = _project(ctx, project)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    return ToolResult(True, data=await ctx.app.projects.git_status(p["path"]))


@tool("git_diff", "Show uncommitted changes (optionally for one path) in a project.", "dev")
async def git_diff(ctx: ToolContext, project: str, path: str = "", staged: bool = False) -> ToolResult:
    try:
        p = _project(ctx, project)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    args = ["diff"] + (["--cached"] if staged else []) + (["--", path] if path else [])
    rc, out, err = await ctx.app.projects.git(p["path"], *args)
    return ToolResult(rc == 0, f"{len(out.splitlines())} diff lines", out[-12000:], error=err[:300] if rc else "")


@tool("git_log", "Recent commit history for a project.", "dev")
async def git_log(ctx: ToolContext, project: str, limit: int = 20, path: str = "") -> ToolResult:
    try:
        p = _project(ctx, project)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    args = ["log", f"-n{min(limit, 200)}", "--pretty=format:%h %ad %an: %s", "--date=short"] + (["--", path] if path else [])
    rc, out, err = await ctx.app.projects.git(p["path"], *args)
    return ToolResult(rc == 0, data=out.splitlines(), error=err[:300] if rc else "")


@tool("git_checkpoint", "Create a recoverable git checkpoint of a project's working tree without changing it (before risky edits).",
      "dev", Risk.LOW, mutates=False)
async def git_checkpoint(ctx: ToolContext, project: str, label: str = "jarvis") -> ToolResult:
    try:
        p = _project(ctx, project)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    r = await ctx.app.projects.git_checkpoint(p["path"], label)
    return ToolResult(bool(r.get("ok")), f"checkpoint {r.get('ref')}" if r.get("ok") else "", r, error=r.get("error", ""), verified=r.get("ok"))


@tool("git_commit", "Stage and commit changes in a project.", "dev", Risk.MEDIUM,
      summary=lambda a: f"git commit in {a.get('project')}: {a.get('message')}")
async def git_commit(ctx: ToolContext, project: str, message: str, paths: list[str] | None = None) -> ToolResult:
    try:
        p = _project(ctx, project)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    rc, out, err = await ctx.app.projects.git(p["path"], "add", "--", *(paths or ["-A"])) if paths else \
        await ctx.app.projects.git(p["path"], "add", "-A")
    if rc != 0:
        return ToolResult.fail(err.strip()[:400])
    rc, out, err = await ctx.app.projects.git(p["path"], "commit", "-m", message)
    if rc != 0:
        return ToolResult.fail((err or out).strip()[:400])
    rc, sha, _ = await ctx.app.projects.git(p["path"], "rev-parse", "--short", "HEAD")
    return ToolResult(True, f"committed {sha.strip()}", {"commit": sha.strip(), "output": out[-1000:]}, verified=True)


@tool("generate_changelog", "Generate a Markdown changelog from a project's git history.", "dev")
async def generate_changelog(ctx: ToolContext, project: str, since: str = "", limit: int = 50) -> ToolResult:
    try:
        p = _project(ctx, project)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    r = await ctx.app.projects.changelog(p["path"], since, limit)
    return ToolResult(bool(r.get("ok")), f"{r.get('commits', 0)} commits", r, error=r.get("error", ""))


@tool("compare_versions", "Compare two directories (e.g. two versions of a project): files only in one side and files that differ.",
      "dev", timeout=120)
async def compare_versions(ctx: ToolContext, path_a: str, path_b: str, show_diff_for: str = "") -> ToolResult:
    import filecmp

    a, b = Path(os.path.expanduser(path_a)), Path(os.path.expanduser(path_b))
    if not a.is_dir() or not b.is_dir():
        return ToolResult.fail("both paths must be directories")

    def run() -> dict[str, Any]:
        only_a, only_b, differ = [], [], []

        def walk(dc: filecmp.dircmp, prefix: str) -> None:
            only_a.extend(f"{prefix}{x}" for x in dc.left_only if x not in SKIP_DIRS)
            only_b.extend(f"{prefix}{x}" for x in dc.right_only if x not in SKIP_DIRS)
            differ.extend(f"{prefix}{x}" for x in dc.diff_files)
            for name, sub in dc.subdirs.items():
                if name not in SKIP_DIRS and len(differ) < 2000:
                    walk(sub, f"{prefix}{name}/")

        walk(filecmp.dircmp(a, b, ignore=list(SKIP_DIRS)), "")
        return {"only_in_a": only_a[:300], "only_in_b": only_b[:300], "different": differ[:300]}

    r = await asyncio.to_thread(run)
    if show_diff_for:
        fa, fb = a / show_diff_for, b / show_diff_for
        if fa.exists() and fb.exists():
            r["diff"] = unified_diff(fa.read_text(errors="replace"), fb.read_text(errors="replace"), show_diff_for)[:8000]
    return ToolResult(True, f"{len(r['different'])} differing, {len(r['only_in_a'])} only in A, {len(r['only_in_b'])} only in B", r)


@tool("list_file_backups", "List automatic file backups JARVIS made before edits (optionally for one file).", "dev")
async def list_file_backups(ctx: ToolContext, path: str = "") -> ToolResult:
    p = str(Path(os.path.expanduser(path)).resolve()) if path else ""
    return ToolResult(True, data=ctx.app.projects.list_file_backups(p))


@tool("restore_file_backup", "Restore a file from one of JARVIS' automatic backups (the current version is backed up first).", "dev",
      Risk.MEDIUM, summary=lambda a: f"restore file backup #{a.get('backup_id')}")
async def restore_file_backup(ctx: ToolContext, backup_id: int) -> ToolResult:
    try:
        r = ctx.app.projects.restore_file_backup(backup_id)
    except (KeyError, FileNotFoundError) as exc:
        return ToolResult.fail(str(exc))
    return ToolResult(r["verified"], f"restored {r['restored']}", r, verified=r["verified"])


@tool("backup_project", "Create a compressed backup of a project (excluding venvs, node_modules, caches).", "dev", Risk.LOW,
      mutates=True, timeout=600)
async def backup_project(ctx: ToolContext, project: str) -> ToolResult:
    try:
        p = _project(ctx, project)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    root = Path(p["path"])
    dest_dir = ctx.app.paths.backups / "projects" / p["name"]
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{p['name']}-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"

    def run() -> int:
        def filt(ti: tarfile.TarInfo) -> tarfile.TarInfo | None:
            parts = set(Path(ti.name).parts)
            if parts & (SKIP_DIRS - {".git"}) or ti.name.endswith((".pyc", ".log")):
                return None
            return ti

        with tarfile.open(dest, "w:gz") as tar:
            tar.add(root, arcname=root.name, filter=filt)
        return dest.stat().st_size

    size = await asyncio.to_thread(run)
    backups = sorted(dest_dir.glob("*.tar.gz"), key=lambda x: x.stat().st_mtime, reverse=True)
    for old in backups[5:]:
        old.unlink(missing_ok=True)
    return ToolResult(True, f"backup {dest.name} ({human(size)})", {"path": str(dest), "size": size, "kept": min(len(backups), 5)},
                      verified=dest.exists())


@tool("create_project_venv", "Create a Python virtual environment (.venv) for a project and install its requirements.txt.", "dev",
      Risk.MEDIUM, timeout=1200, summary=lambda a: f"create .venv for {a.get('project')} and install requirements")
async def create_project_venv(ctx: ToolContext, project: str, install_requirements: bool = True) -> ToolResult:
    try:
        p = _project(ctx, project)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    root = Path(p["path"])
    if find_venv(root):
        return ToolResult(True, f"venv already exists at {find_venv(root)}", verified=True)
    cmd = "python3 -m venv .venv"
    if install_requirements and (root / "requirements.txt").exists():
        cmd += " && .venv/bin/python -m pip install -q -r requirements.txt"
    res = await ctx.app.terminal.run(cmd, cwd=str(root), timeout=1100, task_id=ctx.task_id, agent=ctx.agent)
    ok = res.exit_code == 0 and (root / ".venv" / "bin" / "python").exists()
    return ToolResult(ok, "venv created" if ok else "", res.to_dict(4000), error="" if ok else "venv creation failed", verified=ok)


@tool("install_dependency", "Install a Python package into a project's virtualenv (never into system Python).", "dev", Risk.MEDIUM,
      timeout=900, summary=lambda a: f"pip install {a.get('package')} into {a.get('project')}'s venv")
async def install_dependency(ctx: ToolContext, project: str, package: str) -> ToolResult:
    import re

    try:
        p = _project(ctx, project)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    if not re.fullmatch(r"[A-Za-z0-9_.\-\[\],=<>!~ ]{1,120}", package):
        return ToolResult.fail("invalid package specification")
    venv = find_venv(Path(p["path"]))
    if not venv:
        return ToolResult.fail("This project has no virtualenv. Kali blocks system-wide pip installs (PEP 668); "
                               "create one with create_project_venv first.")
    cmd = f"{shlex.quote(str(venv / 'bin' / 'python'))} -m pip install {' '.join(shlex.quote(x) for x in package.split())}"
    res = await ctx.app.terminal.run(cmd, cwd=p["path"], timeout=850, task_id=ctx.task_id, agent=ctx.agent)
    ok = res.exit_code == 0
    mod = re.split(r"[<>=!~\[ ]", package, 1)[0]
    verify = None
    if ok:
        r2 = await ctx.app.terminal.run(f"{shlex.quote(str(venv / 'bin' / 'python'))} -m pip show {shlex.quote(mod)}",
                                        cwd=p["path"], timeout=60, track_cwd=False)
        verify = r2.exit_code == 0
    return ToolResult(ok and bool(verify), f"installed {package}" if ok else "", res.to_dict(4000),
                      error="" if ok else "pip install failed", verified=verify)
