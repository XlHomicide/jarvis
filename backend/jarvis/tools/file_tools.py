"""File and storage tools. Deletion is always HIGH risk and goes to Trash by default."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

from jarvis.ai.tools import RiskAssessment, ToolContext, ToolResult, tool
from jarvis.security.command_policy import Risk
from jarvis.security.secrets import redact
from jarvis.services.files import human


def _read_risk(ctx: ToolContext, args: dict[str, Any]) -> RiskAssessment:
    try:
        c = ctx.app.path_policy.check_read(args.get("path", ""))
    except ValueError as exc:
        return RiskAssessment(Risk.BLOCKED, [str(exc)])
    # sensitive files are readable but redacted -> keep LOW unless blocked
    return RiskAssessment(Risk.BLOCKED if c.risk == Risk.BLOCKED else Risk.LOW, c.reasons, f"read {c.path}")


def _write_risk(key: str = "path", deleting: bool = False):
    def fn(ctx: ToolContext, args: dict[str, Any]) -> RiskAssessment:
        try:
            c = ctx.app.path_policy.check_write(args.get(key, ""), deleting=deleting)
        except ValueError as exc:
            return RiskAssessment(Risk.BLOCKED, [str(exc)])
        risk = c.risk
        if c.protected and deleting:
            risk = Risk.HIGH
        return RiskAssessment(risk, c.reasons + (["PROTECTED"] if c.protected else []), f"{'delete' if deleting else 'modify'} {c.path}")
    return fn


@tool("list_directory", "List a directory's contents with sizes and dates.", "files")
async def list_directory(ctx: ToolContext, path: str = "~", show_hidden: bool = False) -> ToolResult:
    try:
        d = ctx.app.files.list_dir(path, show_hidden=show_hidden)
    except (FileNotFoundError, NotADirectoryError, PermissionError) as exc:
        return ToolResult.fail(str(exc))
    for e in d["entries"]:
        e["size_h"] = human(e["size"]) if not e["dir"] else ""
    return ToolResult(True, f"{d['total']} entries in {d['path']}", d)


@tool("file_info", "Metadata and permissions for a file or directory.", "files")
async def file_info(ctx: ToolContext, path: str) -> ToolResult:
    try:
        return ToolResult(True, data=ctx.app.files.info(path))
    except FileNotFoundError:
        return ToolResult.fail(f"{path} does not exist")


@tool("read_file", "Read a text file (with line numbers). Use start/end lines for large files. Credentials are redacted.", "files",
      Risk.LOW, risk_fn=_read_risk)
async def read_file(ctx: ToolContext, path: str, start: int = 1, end: int | None = None) -> ToolResult:
    try:
        d = ctx.app.files.read_text(path, start, end)
    except (FileNotFoundError, IsADirectoryError, PermissionError) as exc:
        return ToolResult.fail(str(exc))
    if d.get("binary"):
        return ToolResult.fail(f"{path} is a binary file ({human(d['size'])})")
    d["content"] = redact(d["content"])
    return ToolResult(True, f"lines {d['start']}-{d['end']} of {d['total_lines']}", d)


@tool("search_files", "Find files/folders by name pattern (glob or substring), content, size or age.", "files", timeout=180,
      params={"root": "directory to search", "pattern": "glob like '*.py' or a substring", "contains": "text the file must contain",
              "dirs": "search for directories instead of files"})
async def search_files(ctx: ToolContext, root: str = "~", pattern: str = "*", contains: str = "", min_size_mb: float = 0,
                       modified_within_days: float | None = None, dirs: bool = False, limit: int = 100) -> ToolResult:
    r = await ctx.app.files.search(root, pattern, contains, int(min_size_mb * 1024 * 1024), modified_within_days, dirs, min(limit, 500))
    return ToolResult(True, f"{len(r['results'])} match(es) (scanned {r['scanned']} entries)", r)


@tool("directory_sizes", "Disk usage of the sub-directories of a folder (like du), largest first.", "files", timeout=200)
async def directory_sizes(ctx: ToolContext, path: str = "~", depth: int = 1, limit: int = 25) -> ToolResult:
    r = await ctx.app.files.directory_sizes(path, max(1, min(depth, 3)), min(limit, 100))
    top = ", ".join(f"{os.path.basename(e['path'])} {e['size_human']}" for e in r["entries"][:5])
    return ToolResult(True, f"{r['root']} uses {r['total_human']}. Largest: {top}", r, verified=True)


@tool("find_large_files", "Largest files under a directory.", "files", timeout=200)
async def find_large_files(ctx: ToolContext, root: str = "~", min_size_mb: float = 100, limit: int = 30) -> ToolResult:
    r = await ctx.app.files.large_files(root, min_size_mb, min(limit, 200))
    return ToolResult(True, f"{len(r['files'])} files ≥ {min_size_mb} MB", r, verified=True)


@tool("find_duplicate_files", "Find identical files (content hash) and how much space duplicates waste.", "files", timeout=600)
async def find_duplicate_files(ctx: ToolContext, root: str = "~", min_size_mb: float = 1) -> ToolResult:
    r = await ctx.app.files.duplicates(root, min_size_mb)
    return ToolResult(True, f"{r['group_count']} duplicate groups, {r['reclaimable_human']} reclaimable", r, verified=True)


@tool("find_project_versions", "Find duplicate/old copies of projects (e.g. multiple JARVIS folders, old Omnix updates), with size, "
      "date, git activity and whether each copy is in use.", "files", timeout=600,
      params={"name": "optional project name to focus on, e.g. 'jarvis' or 'omnix'"})
async def find_project_versions(ctx: ToolContext, name: str = "", roots: list[str] | None = None) -> ToolResult:
    roots = roots or ctx.app.settings.current.system.project_scan_roots
    r = await ctx.app.files.duplicate_project_versions(roots, name_filter=name)
    n = sum(len(g["versions"]) for g in r["groups"])
    return ToolResult(True, f"{len(r['groups'])} project group(s), {n} copies", r, verified=True)


@tool("storage_report", "Analyse storage and produce a CLEANUP PROPOSAL (old backups, duplicate project versions, large old files, "
      "duplicates, caches, old installers). Deletes nothing. Returns a report_id for apply_cleanup.", "files", timeout=900)
async def storage_report(ctx: ToolContext, roots: list[str] | None = None, older_than_days: int = 60, min_size_mb: float = 50) -> ToolResult:
    roots = roots or ["~"]
    r = await ctx.app.files.build_cleanup_report(roots, older_than_days=older_than_days, min_size_mb=min_size_mb)
    s = r["summary"]
    return ToolResult(True, f"Report {r['report_id']}: {s['items']} items; {s['proposed_trash_human']} proposed for Trash, "
                            f"{s['review_human']} to review. Nothing deleted.", r)


@tool("get_cleanup_report", "Retrieve a previously generated cleanup report.", "files")
async def get_cleanup_report(ctx: ToolContext, report_id: str) -> ToolResult:
    r = ctx.app.files.get_report(report_id)
    return ToolResult(bool(r), data=r, error="" if r else "report not found")


def _cleanup_risk(ctx: ToolContext, args: dict[str, Any]) -> RiskAssessment:
    rep = ctx.app.files.get_report(args.get("report_id", ""))
    items = {i["id"]: i for i in (rep or {}).get("items", [])}
    chosen = [items[i] for i in args.get("item_ids", []) if i in items]
    total = sum(i["size"] for i in chosen)
    mode = args.get("mode", "trash")
    lines = [f"{'PERMANENTLY DELETE' if mode == 'delete' else 'Move to Trash'} {len(chosen)} item(s), {human(total)}:"]
    lines += [f"• {i['path']} ({i['size_human']})" + (" [PROTECTED]" if i.get("protected") else "") for i in chosen[:12]]
    if len(chosen) > 12:
        lines.append(f"… and {len(chosen) - 12} more")
    return RiskAssessment(Risk.HIGH, ["deletes files"], "\n".join(lines))


@tool("apply_cleanup", "Apply selected items of a cleanup report (move to Trash, or permanently delete). Requires explicit user "
      "approval. Reports the verified free-space change.", "files", Risk.HIGH, risk_fn=_cleanup_risk, timeout=900)
async def apply_cleanup(ctx: ToolContext, report_id: str, item_ids: list[str], mode: Literal["trash", "delete"] = "trash") -> ToolResult:
    import asyncio

    try:
        r = await asyncio.to_thread(ctx.app.files.apply_cleanup, report_id, item_ids, mode, False)
    except ValueError as exc:
        return ToolResult.fail(str(exc))
    return ToolResult(r["failed"] == 0, f"{r['succeeded']} item(s) processed, {r['failed']} failed", r, verified=r["failed"] == 0)


@tool("delete_path", "Delete a file or folder (moves to Trash unless permanent=true). Always requires approval; protected paths "
      "(databases, configs, active projects, JARVIS data) are refused unless allow_protected.", "files", Risk.HIGH,
      risk_fn=_write_risk("path", deleting=True), timeout=300)
async def delete_path(ctx: ToolContext, path: str, permanent: bool = False, allow_protected: bool = False) -> ToolResult:
    import asyncio

    p = os.path.expanduser(path)
    if not os.path.lexists(p):
        return ToolResult.fail(f"{p} does not exist")
    try:
        if permanent:
            await asyncio.to_thread(ctx.app.files.delete_permanently, p, allow_protected)
        else:
            await asyncio.to_thread(ctx.app.files.trash, p, allow_protected)
    except PermissionError as exc:
        return ToolResult.fail(str(exc))
    gone = not os.path.lexists(p)
    return ToolResult(gone, f"{'Deleted' if permanent else 'Moved to Trash'}: {p}", verified=gone)


@tool("move_path", "Move or rename a file/folder.", "files", Risk.MEDIUM, risk_fn=_write_risk("destination"))
async def move_path(ctx: ToolContext, source: str, destination: str, overwrite: bool = False) -> ToolResult:
    src_chk = ctx.app.path_policy.check_write(source, deleting=False)
    if src_chk.protected:
        return ToolResult.fail(f"Source is protected: {', '.join(src_chk.reasons)}")
    try:
        r = ctx.app.files.move(source, destination, overwrite)
    except (FileNotFoundError, FileExistsError, PermissionError) as exc:
        return ToolResult.fail(str(exc))
    return ToolResult(r["verified"], f"moved to {r['to']}", r, verified=r["verified"])


@tool("copy_path", "Copy a file or folder.", "files", Risk.MEDIUM, risk_fn=_write_risk("destination"), timeout=600)
async def copy_path(ctx: ToolContext, source: str, destination: str, overwrite: bool = False) -> ToolResult:
    import asyncio

    try:
        r = await asyncio.to_thread(ctx.app.files.copy, source, destination, overwrite)
    except (FileNotFoundError, FileExistsError, PermissionError) as exc:
        return ToolResult.fail(str(exc))
    return ToolResult(r["verified"], f"copied to {r['to']}", r, verified=r["verified"])


def _mkdir_risk(ctx: ToolContext, args: dict[str, Any]) -> RiskAssessment:
    c = ctx.app.path_policy.check_write(args.get("path", ""))
    home = Path.home().resolve()
    if not c.protected and ctx.app.path_policy.is_within(c.path, home):
        return RiskAssessment(Risk.LOW, [], f"create directory {c.path}")
    return RiskAssessment(max(c.risk, Risk.MEDIUM), c.reasons, f"create directory {c.path}")


@tool("create_directory", "Create a directory (and parents).", "files", Risk.LOW, risk_fn=_mkdir_risk, mutates=True)
async def create_directory(ctx: ToolContext, path: str) -> ToolResult:
    try:
        r = ctx.app.files.mkdir(path)
    except PermissionError as exc:
        return ToolResult.fail(str(exc))
    return ToolResult(r["verified"], f"created {r['path']}", r, verified=r["verified"])


@tool("set_permissions", "Change a file's permission bits (octal mode like 644 / 755).", "files", Risk.HIGH,
      summary=lambda a: f"chmod {a.get('mode')} {a.get('path')}")
async def set_permissions(ctx: ToolContext, path: str, mode: str) -> ToolResult:
    try:
        r = ctx.app.files.chmod(path, mode)
    except (PermissionError, ValueError, FileNotFoundError) as exc:
        return ToolResult.fail(str(exc))
    return ToolResult(True, f"{r['path']} is now {r['mode']}", r, verified=True)


@tool("plan_organize_folder", "Propose how to organise a folder (e.g. Downloads) into category sub-folders. Moves nothing.", "files")
async def plan_organize_folder(ctx: ToolContext, folder: str = "~/Downloads", older_than_days: int = 0) -> ToolResult:
    try:
        plan = ctx.app.files.plan_organize(folder, older_than_days)
    except (FileNotFoundError, NotADirectoryError) as exc:
        return ToolResult.fail(str(exc))
    plan["moves"] = plan["moves"][:300]
    return ToolResult(True, f"{len(plan['moves'])} files would be sorted: {plan['by_category']}", plan)


def _organize_risk(ctx: ToolContext, args: dict[str, Any]) -> RiskAssessment:
    try:
        plan = ctx.app.files.plan_organize(args.get("folder", "~/Downloads"), args.get("older_than_days", 0))
        return RiskAssessment(Risk.MEDIUM, ["moves files into sub-folders"],
                              f"organise {plan['folder']}: move {len(plan['moves'])} files into {', '.join(plan['by_category'])}")
    except Exception:
        return RiskAssessment(Risk.MEDIUM, ["moves files"], "organise folder")


@tool("apply_organize_folder", "Sort a folder's files into category sub-folders (Documents, Images, Archives, Installers…). "
      "Never overwrites; nothing is deleted.", "files", Risk.MEDIUM, risk_fn=_organize_risk, timeout=300)
async def apply_organize_folder(ctx: ToolContext, folder: str = "~/Downloads", older_than_days: int = 0) -> ToolResult:
    plan = ctx.app.files.plan_organize(folder, older_than_days)
    r = ctx.app.files.apply_organize(plan["moves"])
    return ToolResult(not r["failed"], f"moved {r['moved']} files", r, verified=not r["failed"])
