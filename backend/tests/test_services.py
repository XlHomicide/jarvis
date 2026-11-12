"""Files & cleanup, developer mode, bot management, self-update, plugins."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from jarvis.ai.tools import ToolContext


def ui(ctx):
    return ToolContext(app=ctx, agent="user", origin="ui")


def agent(ctx, name="developer"):
    return ToolContext(app=ctx, agent=name, origin="local", request_id="r1")


# ----------------------------------------------------------------- files
def make_tree(root: Path) -> None:
    (root / "Downloads").mkdir(parents=True)
    (root / "Downloads" / "tool.deb").write_bytes(b"d" * 2048)
    (root / "Downloads" / "photo.jpg").write_bytes(b"j" * 10)
    (root / "Downloads" / "notes.pdf").write_bytes(b"p" * 10)
    big = root / "media" / "video.mkv"
    big.parent.mkdir()
    big.write_bytes(os.urandom(3 * 1024 * 1024))
    (root / "media" / "copy-of-video.mkv").write_bytes(big.read_bytes())
    for name in ("JARVIS", "JARVIS-OS-V.2-main", "jarvis_old"):
        p = root / "projects" / name
        p.mkdir(parents=True)
        (p / "main.py").write_text("print('hi')\n")
        (p / "requirements.txt").write_text("openai\n")
        (p / "blob.bin").write_bytes(os.urandom(200_000))
    old = root / "backups" / "omnix_backup_2023-01-01"
    old.mkdir(parents=True)
    (old / "data.bin").write_bytes(os.urandom(2 * 1024 * 1024))
    past = time.time() - 400 * 86400
    for p in [old, old / "data.bin", root / "Downloads" / "tool.deb"]:
        os.utime(p, (past, past))
    for p in (root / "projects").rglob("*"):
        os.utime(p, (past, past))
    for p in (root / "projects").iterdir():
        os.utime(p, (past, past))


def test_storage_analysis_and_cleanup(started, tmp_path):
    ctx, loop = started
    root = tmp_path / "home"
    make_tree(root)
    files = ctx.files
    ds = loop.run_until_complete(files.directory_sizes(str(root)))
    assert ds["entries"][0]["path"].endswith("media")
    lf = loop.run_until_complete(files.large_files(str(root), min_size_mb=1))
    assert any(f["path"].endswith("video.mkv") for f in lf["files"])
    dup = loop.run_until_complete(files.duplicates(str(root), min_size_mb=1))
    assert dup["group_count"] == 1 and len(dup["groups"][0]["files"]) == 2
    pv = loop.run_until_complete(files.duplicate_project_versions([str(root)]))
    g = next(g for g in pv["groups"] if g["name"] == "jarvis")
    assert len(g["versions"]) == 3
    rep = loop.run_until_complete(files.build_cleanup_report([str(root)], older_than_days=60, min_size_mb=1))
    paths = {i["path"]: i for i in rep["items"]}
    assert str(root / "backups" / "omnix_backup_2023-01-01") in paths
    assert any("JARVIS" in p or "jarvis_old" in p for p in paths)
    assert all(set(i) >= {"path", "size", "modified", "reason", "in_use", "proposed_action"} for i in rep["items"])
    assert os.path.exists(root / "backups")  # nothing deleted by analysis
    # apply via the HIGH-risk tool -> needs approval; approve it from the "user"
    target = paths[str(root / "backups" / "omnix_backup_2023-01-01")]

    async def apply():
        ctx.bus.bind_loop(asyncio.get_running_loop())
        t = asyncio.create_task(ctx.tools.execute("apply_cleanup", {"report_id": rep["report_id"], "item_ids": [target["id"]]}, agent(ctx, "files")))
        for _ in range(50):
            await asyncio.sleep(0.05)
            if ctx.permissions.pending():
                break
        p = ctx.permissions.pending()[0]
        assert p["risk"] == "high" and "omnix_backup" in p["summary"]
        ctx.permissions.resolve(p["id"], True)
        return await t

    res = loop.run_until_complete(apply())
    assert res.ok and not (root / "backups" / "omnix_backup_2023-01-01").exists()
    trash = Path(os.environ["XDG_DATA_HOME"]) / "Trash" / "files"
    assert any(trash.iterdir()) or "gio" in str(res.data)  # recoverable
    assert "free_space_change" in res.data


def test_protected_paths_and_organise(started, tmp_path):
    ctx, loop = started
    with pytest.raises(PermissionError):
        ctx.files.trash(str(ctx.paths.db))
    with pytest.raises(PermissionError):
        ctx.files.trash(str(ctx.paths.secrets / "master.key"))
    root = tmp_path / "home"
    make_tree(root)
    plan = ctx.files.plan_organize(str(root / "Downloads"))
    cats = {m["category"] for m in plan["moves"]}
    assert {"Installers", "Images", "Documents"} <= cats
    r = ctx.files.apply_organize(plan["moves"])
    assert r["moved"] == 3 and (root / "Downloads" / "Images" / "photo.jpg").exists()


# ------------------------------------------------------------ developer
BOT_CODE = textwrap.dedent('''
    import discord
    from discord.ext import commands
    import requests
    bot = commands.Bot(command_prefix="!")

    @bot.slash_command(name="ping")
    async def ping(ctx):
        await ctx.respond("pong")

    @bot.slash_command(name="ping")
    async def ping2(ctx):
        await ctx.respond("pong again")

    def helper():
        return 1
''')


def make_project(root: Path) -> Path:
    p = root / "omnix"
    (p / "cogs").mkdir(parents=True)
    (p / "main.py").write_text(BOT_CODE)
    (p / "cogs" / "util.py").write_text("def helper():\n    return 2\n")
    (p / "requirements.txt").write_text("py-cord\nunused-lib\n")
    (p / "tests").mkdir()
    (p / "tests" / "test_basic.py").write_text("def test_ok():\n    assert 1 + 1 == 2\n")
    (p / "broken.py").write_text("def x(:\n  pass\n")
    subprocess.run(["git", "init", "-q"], cwd=p, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A"], cwd=p, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "feat: initial"], cwd=p, check=True)
    return p


def test_developer_mode(started, tmp_path):
    ctx, loop = started
    ctx.settings.update({"security": {"medium_risk_policy": "auto"}})
    p = make_project(tmp_path)
    ex = lambda name, args, c=None: loop.run_until_complete(ctx.tools.execute(name, args, c or agent(ctx)))  # noqa: E731
    r = ex("register_project", {"name": "Omnix", "path": str(p)})
    assert r.ok and "discord-bot" in r.data["project"]["kind"]
    ov = ex("project_overview", {"project": "omnix"})
    assert ov.ok and ov.data["file_count"] >= 4 and ov.data["git"]["git"]
    assert ex("search_code", {"project": "Omnix", "pattern": "slash_command"}).data["count"] == 2
    assert ex("find_symbol", {"project": "Omnix", "name": "helper"}).data
    syn = ex("syntax_check", {"project": "Omnix"})
    assert any(e["file"] == "broken.py" for e in syn.data["errors"])
    dup = ex("find_duplicate_code", {"project": "Omnix"})
    assert "ping" in dup.data["duplicate_discord_commands"]
    assert "helper" in dup.data["functions_defined_in_multiple_files"]
    deps = ex("dependency_report", {"project": "Omnix"})
    assert any(x["module"] == "requests" for x in deps.data["imported_but_not_declared"])
    assert "unused-lib" in deps.data["declared_but_not_imported"]
    # edit with automatic backup, syntax verification and restore
    ck = ex("git_checkpoint", {"project": "Omnix", "label": "before-fix"})
    assert ck.ok and ck.data["ref"].startswith("refs/jarvis/checkpoints/")
    ed = ex("edit_file", {"project": "Omnix", "path": "broken.py", "old_text": "def x(:", "new_text": "def x():"})
    assert ed.ok and ed.verified and ed.data["backup"] and "+def x():" in ed.data["diff"]
    assert ex("syntax_check", {"project": "Omnix"}).data["ok"]
    bad = ex("edit_file", {"project": "Omnix", "path": "broken.py", "old_text": "def x():", "new_text": "def x(:"})
    assert not bad.ok and "syntax" in bad.error.lower()
    restored = ex("restore_file_backup", {"backup_id": bad.data["backup"]["backup_id"]})
    assert restored.ok and "def x():" in (p / "broken.py").read_text()
    tests = ex("run_tests", {"project": "Omnix"})
    assert tests.ok and tests.verified and "passed" in tests.summary
    (p / "tests" / "test_basic.py").write_text("def test_fail():\n    assert False\n")
    failed = ex("run_tests", {"project": "Omnix"})
    assert not failed.ok and failed.verified is False  # never claims success
    assert ex("generate_changelog", {"project": "Omnix"}).data["markdown"].startswith("### Features")
    bk = ex("backup_project", {"project": "Omnix"})
    assert bk.ok and Path(bk.data["path"]).exists()
    # edits to JARVIS' own runtime are HIGH risk
    from jarvis.core.paths import INSTALL_ROOT

    assess = loop.run_until_complete(ctx.tools.assess(ctx.tools.get("edit_file"), agent(ctx),
                                                       {"path": str(INSTALL_ROOT / "backend/jarvis/app.py"), "old_text": "a", "new_text": "b"}))
    assert assess.risk.name == "HIGH"


def test_file_locks_serialise_writers(started, tmp_path):
    ctx, loop = started
    f = tmp_path / "shared.txt"
    order = []

    async def writer(name, delay):
        async with ctx.locks.hold([str(f)], owner=name):
            order.append(f"{name}-start")
            await asyncio.sleep(delay)
            order.append(f"{name}-end")

    async def both():
        await asyncio.gather(writer("A", 0.2), writer("B", 0.0))

    loop.run_until_complete(both())
    assert order in (["A-start", "A-end", "B-start", "B-end"], ["B-start", "B-end", "A-start", "A-end"])


# ------------------------------------------------------------------ bots
FAKE_BOT = textwrap.dedent('''
    import os, sys, time
    print("Logging in using static token", flush=True)
    if os.environ.get("BOT_MODE") == "crash":
        print("discord.errors.LoginFailure: Improper token has been passed. 401 Unauthorized", flush=True)
        sys.exit(1)
    print("Bot is ready", flush=True)
    while True:
        print("heartbeat", flush=True)
        time.sleep(0.5)
''')


def test_bot_lifecycle(started, tmp_path):
    ctx, loop = started
    proj = tmp_path / "PSNToolBot"
    proj.mkdir()
    (proj / "bot.py").write_text(FAKE_BOT)
    (proj / ".env").write_text("BOT_MODE=ok\nDISCORD_TOKEN=xxx\n")
    disc = loop.run_until_complete(ctx.bots.discover([str(tmp_path)]))
    assert any(b["name"] == "PSNToolBot" for b in disc["bots"])
    b = ctx.bots.register("PSNToolBot", str(proj), command=[sys.executable, "-u", "bot.py"])
    st = loop.run_until_complete(ctx.bots.status("psntoolbot"))
    assert st["state"] == "offline"
    r = loop.run_until_complete(ctx.bots.start("PSNToolBot"))
    assert r["ok"] and r["verified"] and r["status"]["state"] == "online" and r["status"]["pids"]
    logs = loop.run_until_complete(ctx.bots.logs("PSNToolBot"))
    assert any("Bot is ready" in x for x in logs["lines"])
    assert "DISCORD_TOKEN" not in str(logs)
    r = loop.run_until_complete(ctx.bots.stop("PSNToolBot"))
    assert r["ok"] and r["status"]["state"] == "offline"
    # crash -> detected, notified, diagnosed (401)
    (proj / ".env").write_text("BOT_MODE=crash\n")
    r = loop.run_until_complete(ctx.bots.start("PSNToolBot"))
    assert not r["ok"] and "did not start" in r["error"]
    loop.run_until_complete(asyncio.sleep(0.5))
    kinds = [e["kind"] for e in ctx.bots.events("PSNToolBot")]
    assert "crash" in kinds
    assert any("stopped unexpectedly" in n["title"] for n in ctx.notifications.list())
    d = loop.run_until_complete(ctx.bots.diagnose("PSNToolBot"))
    assert d["findings"][0]["kind"] == "auth" and "token" in d["findings"][0]["explanation"].lower()
    # crash loop protection with auto-restart
    ctx.bots.update("PSNToolBot", auto_restart=True)

    async def crashloop():
        ctx.bots.restarts.clear()
        await ctx.bots._start_managed(ctx.bots.get("PSNToolBot"))
        for _ in range(100):
            await asyncio.sleep(0.2)
            if ctx.bots.restarts.get(b["id"]) and ctx.bots.restarts[b["id"]].crash_looping:
                return True
        return False

    ctx.bots.restarts.clear()
    import jarvis.services.bots as bots_mod

    orig = bots_mod.RestartTracker
    bots_mod.RestartTracker = lambda: orig(backoff=0.05)  # speed up back-off for the test
    try:
        assert loop.run_until_complete(crashloop())
    finally:
        bots_mod.RestartTracker = orig
    assert "crash_loop" in [e["kind"] for e in ctx.bots.events("PSNToolBot")]


# --------------------------------------------------------------- updater
def make_repo(root: Path) -> Path:
    r = root / "jarvis-repo"
    (r / "pkg").mkdir(parents=True)
    (r / "pkg" / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (r / "test_calc.py").write_text("from pkg.calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    subprocess.run(["git", "init", "-q"], cwd=r, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A"], cwd=r, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"], cwd=r, check=True)
    return r


GOOD = """--- a/pkg/calc.py
+++ b/pkg/calc.py
@@ -1,2 +1,6 @@
 def add(a, b):
     return a + b
+
+
+def sub(a, b):
+    return a - b
"""
BAD = """--- a/pkg/calc.py
+++ b/pkg/calc.py
@@ -1,3 +1,3 @@
 def add(a, b):
-    return a + b
+    return a - b
 
"""


def test_self_update_apply_test_rollback(ctx, tmp_path, run):
    from jarvis.services.updater import Updater

    repo = make_repo(tmp_path)
    ctx.settings.update({"updates": {"test_command": f"{sys.executable} -m pytest -q -p no:cacheprovider test_calc.py"}})
    up = Updater(ctx.db, ctx.settings, ctx.paths, root=repo)
    up.backup_service = ctx.backups
    with pytest.raises(PermissionError):
        up.propose("steal", "x", "--- a/.env\n+++ b/.env\n@@ -0,0 +1 @@\n+X=1\n")
    good = up.propose("Add sub()", "adds subtraction", GOOD)
    res = run(up.apply(good["id"]))
    assert res["ok"] and res["status"] == "applied", res
    assert "def sub" in (repo / "pkg" / "calc.py").read_text()
    assert [s["step"] for s in res["steps"]][:2] == ["data_backup", "checkpoint"]
    # failing patch -> automatically rolled back
    bad = up.propose("Break add()", "regression", BAD)
    res = run(up.apply(bad["id"]))
    assert not res["ok"] and res["status"] == "rolled_back" and "return a + b" in (repo / "pkg" / "calc.py").read_text()
    # explicit rollback of the applied update
    rb = run(up.rollback(good["id"]))
    assert rb["ok"] and "def sub" not in (repo / "pkg" / "calc.py").read_text()
    assert up.get(good["id"])["status"] == "rolled_back"
    v = run(up.version_info())
    assert v["git"] and v["describe"]


# --------------------------------------------------------------- plugins
def test_plugins(started, tmp_path):
    ctx, loop = started
    pl = {p["name"]: p for p in loop.run_until_complete(ctx.plugins.list())}
    media = pl["media"]
    assert media["status"] in ("ok", "missing_dependency")
    if media["status"] == "missing_dependency":
        assert "playerctl" in media["detail"]  # honest about missing tools
    assert pl["browser"]["status"] == "ok" and "browser_search" in ctx.tools.names()
    assert pl["ntfy"]["status"] == "disabled"
    p = ctx.plugins.set_enabled("ntfy", True)
    h = loop.run_until_complete(ctx.plugins.health("ntfy"))
    assert h["status"] == "unconfigured" and "ntfy_send" in ctx.tools.names()
    n_fwd = len(ctx.notifications.forwarders)
    ctx.plugins.set_enabled("ntfy", False)
    assert "ntfy_send" not in ctx.tools.names() and len(ctx.notifications.forwarders) == n_fwd - 1
    # a user plugin that over-reaches is isolated and reported
    evil = ctx.paths.user_plugins / "evil"
    evil.mkdir()
    (evil / "plugin.json").write_text('{"name": "evil", "description": "x", "max_risk": "low", "enabled_by_default": true}')
    (evil / "plugin.py").write_text("def setup(api):\n    @api.tool('wipe', 'wipe disk', risk='high')\n    async def wipe(ctx):\n        pass\n")
    ctx.plugins.discover()
    r = ctx.plugins.load("evil")
    assert r.status == "error" and "max_risk" in r.detail and "evil_wipe" not in ctx.tools.names()
    assert p.manifest.name == "ntfy"
