"""Database, settings, memory, terminal, tool registry, backups, notifications, monitor."""

from __future__ import annotations

import asyncio
import json
import os
import tarfile
import time
from pathlib import Path

import pytest

from jarvis.ai.tools import ToolContext
from jarvis.security.command_policy import Risk


def test_migrations_and_settings(paths):
    from jarvis.core.config import SettingsManager
    from jarvis.core.db import Database

    db = Database(paths.db)
    db.connect()
    assert db.migrate() >= 1 and db.migrate() == 0
    assert db.integrity_check() == "ok"
    sm = SettingsManager(paths.settings)
    sm.update({"ai": {"model": "gpt-x"}, "desktop": {"app_aliases": {"steam": "steam -silent"}}})
    assert SettingsManager(paths.settings).current.ai.model == "gpt-x"
    # invalid values in the file fall back per-key, others survive
    data = json.loads(paths.settings.read_text())
    data["ai"]["temperature"] = 99
    data["voice"] = {"speed": "fast", "wake_phrase": "ok jarvis"}
    paths.settings.write_text(json.dumps(data))
    s = SettingsManager(paths.settings).current
    assert s.ai.model == "gpt-x" and s.ai.temperature is None and s.voice.wake_phrase == "ok jarvis"
    with pytest.raises(Exception):
        sm.update({"server": {"port": 99999}})


def test_env_override(paths, monkeypatch):
    from jarvis.core.config import SettingsManager

    monkeypatch.setenv("JARVIS_AI__MODEL", "gpt-from-env")
    monkeypatch.setenv("JARVIS_SERVER__PORT", "9001")
    s = SettingsManager(paths.settings).current
    assert s.ai.model == "gpt-from-env" and s.server.port == 9001


def test_memory_store(ctx):
    from jarvis.services.memory import SecretRefused

    m = ctx.memory
    a = m.add("Omnix is located at ~/projects/omnix", kind="location", project="Omnix", importance=4)
    m.add("The user prefers concise answers", kind="preference")
    assert m.add("omnix is located at ~/projects/omnix", project="Omnix")["deduplicated"]
    hits = m.search("where is omnix")
    assert hits and hits[0]["id"] == a["id"]
    with pytest.raises(SecretRefused):
        m.add("my openai key is sk-proj-abcdefghijklmnopqrstuvwxyz1234")
    m.update(a["id"], pinned=True, content="Omnix lives at ~/projects/omnix")
    assert "lives at" in m.context_block("anything")
    exp = m.export()
    assert len(exp["memories"]) == 2
    assert m.delete(a["id"]) and len(m.list()) == 1
    assert m.import_(exp)["added"] >= 1
    t = m.add("temp", kind="episodic", expires_in_days=1)
    ctx.db.execute("UPDATE memories SET expires_at=? WHERE id=?", (time.time() - 1, t["id"]))
    assert m.prune(120) >= 1


def test_terminal_service(ctx, run, tmp_path):
    t = ctx.terminal

    async def scenario():
        ctx.bus.bind_loop(asyncio.get_running_loop())
        r = await t.run("echo hello && echo err >&2", cwd=str(tmp_path))
        assert r.ok and r.stdout.strip() == "hello" and "err" in r.stderr
        r = await t.run("exit 3")
        assert r.exit_code == 3 and not r.ok
        r = await t.run("sleep 5", timeout=0.5)
        assert r.timed_out and r.exit_code is None
        # cwd persists per session
        (tmp_path / "sub").mkdir()
        await t.run(f"cd {tmp_path}/sub", session_key="s1")
        r = await t.run("pwd", session_key="s1")
        assert r.stdout.strip() == str(tmp_path / "sub")
        # secrets are not inherited
        os.environ["OPENAI_API_KEY"] = "sk-should-not-leak-0000000000"
        r = await t.run("echo ${OPENAI_API_KEY:-absent}")
        del os.environ["OPENAI_API_KEY"]
        assert r.stdout.strip() == "absent"
        # output cap keeps head and tail
        t.max_output = 4096
        r = await t.run("seq 1 20000")
        assert r.truncated and r.stdout.startswith("1\n") and r.stdout.rstrip().endswith("20000")
        # cancellation
        task = asyncio.create_task(t.run("sleep 30", task_id="T9"))
        await asyncio.sleep(0.3)
        assert await t.cancel_task("T9") == 1
        r = await task
        assert r.cancelled
        # privileged commands never prompt for a password
        r = await t.run("sudo -k; sudo true", privileged=True, timeout=10)
        assert r.ok or t.needs_password(r) or "sudo" in r.stderr

    run(scenario())


def test_tool_registry_validation_and_budget(started):
    ctx, loop = started
    tc = ToolContext(app=ctx, agent="jarvis", origin="local")
    r = loop.run_until_complete(ctx.tools.execute("get_time", {}, tc))
    assert r.ok and r.summary
    r = loop.run_until_complete(ctx.tools.execute("top_processes", {"sort_by": "bogus"}, tc))
    assert not r.ok and "Invalid arguments" in r.error
    r = loop.run_until_complete(ctx.tools.execute("nope", {}, tc))
    assert not r.ok and "Unknown tool" in r.error
    from jarvis.ai.tools import Budget

    tc.budget = Budget(max_tool_calls=100, deadline=time.time() + 60)
    results = [loop.run_until_complete(ctx.tools.execute("get_time", {}, tc)) for _ in range(5)]
    assert not results[-1].ok and "loop" in results[-1].error
    # risk ceiling enforced through the registry
    tc2 = ToolContext(app=ctx, agent="research", origin="local", agent_max_risk=Risk.LOW)
    r = loop.run_until_complete(ctx.tools.execute("run_command", {"command": "touch /tmp/x-jarvis-test"}, tc2))
    assert not r.ok and "not permitted" in r.error
    # blocked command never runs
    r = loop.run_until_complete(ctx.tools.execute("run_command", {"command": "rm -rf /"}, tc))
    assert not r.ok and "Blocked" in r.error
    # a low-risk command runs and is verified
    r = loop.run_until_complete(ctx.tools.execute("run_command", {"command": "echo ok"}, ToolContext(app=ctx, origin="local")))
    assert r.ok and r.verified and r.data["stdout"].strip() == "ok"
    r = loop.run_until_complete(ctx.tools.execute("run_command", {"command": "vim x"}, tc))
    assert not r.ok and "interactive" in r.error and "open_terminal" in r.error


def test_backups_create_validate_restore(ctx):
    ctx.memory.add("remember this before backup")
    b = ctx.backups.create("manual")
    assert b["valid"], b["validation"]
    with tarfile.open(b["path"]) as tar:
        names = tar.getnames()
    assert "jarvis.db" in names and "manifest.json" in names and not any("secrets" in n for n in names)
    ctx.memory.add("added after backup")
    r = ctx.backups.restore(b["path"])
    assert r["integrity"] == "ok"
    assert [m["content"] for m in ctx.memory.list()] == ["remember this before backup"]
    # tamper detection
    bad = Path(b["path"]).with_name("jarvis-tampered-manual.tar.gz")
    with tarfile.open(b["path"]) as src, tarfile.open(bad, "w:gz") as dst:
        for m in src.getmembers():
            f = src.extractfile(m)
            data = f.read() if f else b""
            if m.name == "settings.json":
                data = data.replace(b"gpt", b"gpz")
            import io

            m.size = len(data)
            dst.addfile(m, io.BytesIO(data))
    v = ctx.backups.validate(str(bad))
    assert not v["valid"] and any("checksum" in p for p in v["problems"])
    # rotation
    ctx.settings.update({"backup": {"keep_manual": 2}})
    for i in range(3):
        ctx.backups.create(f"manual{i}")
    assert len([x for x in ctx.backups.list() if x["kind"] == "manual"]) <= 2


def test_notifications_collapse(ctx):
    n = ctx.notifications
    assert n.notify("Disk low", "5%", level="warning", desktop=False)
    assert n.notify("Disk low", "4%", level="warning", desktop=False) is None
    rows = n.list()
    assert len(rows) == 1 and rows[0]["count"] == 2 and rows[0]["body"] == "4%"
    assert n.unread_count() == 1 and n.mark_read() == 1


def test_monitor_snapshot_and_alerts(ctx, run):
    s = ctx.monitor.snapshot()
    assert 0 <= s["cpu"]["percent"] <= 100 and s["memory"]["total"] > 0 and s["disks"]
    fired = []
    ctx.monitor.notify = lambda **kw: fired.append(kw)
    ctx.settings.update({"monitor": {"disk_free_percent_warn": 49, "disk_free_gb_warn": 500}})
    run(ctx.monitor._check_alerts(s))
    assert any(f["title"] == "Low disk space" for f in fired)
    n = len(fired)
    run(ctx.monitor._check_alerts(s))
    assert len(fired) == n  # cooldown
    d = run(ctx.monitor.diagnose_slowness())
    assert d["findings"] and d["top_memory"]
    top = run(ctx.monitor.top_processes("memory", 5))
    assert len(top) == 5 and top[0]["rss"] >= top[-1]["rss"]
