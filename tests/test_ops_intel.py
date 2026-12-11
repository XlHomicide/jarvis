"""Operations Centre, Agent Network, Intelligence & Memory, workflows and Remote Command System – real database, real threads, real tool registry.
The language model is the only stand-in: a scripted provider (so no API credit is spent); everything else (queueing, dependencies, tool execution,
approvals, shell commands, persistence) is the real code."""
import json
import sqlite3
import threading
import time

import pytest
from fastapi.testclient import TestClient

import agents  # noqa: F401
from backend.api.app import app
from core import agent_network as an
from core import intelligence_memory as im
from core import operations as ops
from core import remote, workflows as wf
from core.config import settings
from core.orchestration.registry import registry
from database.db import db
from security.auth import Principal

H = {"Authorization": f"Bearer {settings.desktop_token}"}
OWNER = Principal(username="owner", client="desktop")


def wait_for(cond, timeout=20, step=0.1):
    end = time.time() + timeout
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(step)
    raise AssertionError("condition not met in time")


class Resp:
    def __init__(self, content="", calls=None):
        self.content, self.calls, self.native = content, calls or [], None


class Fake:
    """Scripted model. `script` is a list of callables(messages) -> Resp, consumed one per round; `seen` records every prompt."""
    def __init__(self, script):
        self.script, self.seen, self.lock = list(script), [], threading.Lock()

    def round(self, model, messages, tools, native=None, purpose=""):
        with self.lock:
            self.seen.append((purpose, json.loads(json.dumps(messages, default=str))))
            fn = self.script.pop(0) if self.script else (lambda m: Resp("done (script exhausted)"))
        return fn(messages)


def call(name, args, cid="c1"):
    return Resp("", [{"id": cid, "name": name, "arguments": json.dumps(args)}])


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for t in ("agent_tasks", "agent_messages", "op_logs", "projects", "decisions", "project_items", "workflows", "workflow_runs", "remote_commands"):
        db.execute(f"DELETE FROM {t}")
    db.execute("DELETE FROM memories")
    an._running_role.clear(); wf._running.clear()
    yield
    an._running_role.clear(); wf._running.clear()


def use_model(monkeypatch, fake):
    from core.intelligence import providers
    monkeypatch.setattr(providers, "agent_selection", lambda a: ("fake", "scripted"))
    monkeypatch.setattr(providers, "get", lambda pid: fake)


# ================================================================== migrations / persistence
def test_tables_exist_and_data_is_on_disk():
    t = im.project_create("Disk Project", "d", "ctx")
    im.decision_add(t["id"], "Use SQLite", "simple")
    con = sqlite3.connect(settings.db_path)           # a brand-new connection to the file: it is really stored, not cached in memory
    assert con.execute("SELECT name FROM projects").fetchall() == [("Disk Project",)]
    assert con.execute("SELECT decision FROM decisions").fetchall() == [("Use SQLite",)]
    con.close()


# ================================================================== agent network
def test_roles_have_distinct_tool_sets_and_use_real_registry_tools():
    sets = {r: set(an.role_tools(r)) for r in an.ROLES}
    assert set(an.ROLES) == {"main", "coding", "research", "cyber", "sysadmin", "automation"}
    assert all(sets[r] for r in sets)
    assert sets["coding"] != sets["cyber"] and not (sets["cyber"] & sets["coding"])
    assert "list_tasks" in sets["main"] and "list_tasks" not in sets["cyber"]


def test_task_runs_a_real_tool_and_records_everything(monkeypatch):
    fake = Fake([lambda m: call("add_task", {"title": "network test task"}), lambda m: Resp("I added the task.")])
    use_model(monkeypatch, fake)
    t = an.create("Add a task called network test task", "main")
    done = wait_for(lambda: (x := an.get(t["id"]))["status"] in ("done", "failed") and x)
    assert done["status"] == "done" and done["result"] == "I added the task."
    assert done["actions"][0]["tool"] == "add_task" and done["actions"][0]["ok"]
    assert db.one("SELECT id FROM tasks WHERE title='network test task'")            # the tool REALLY ran
    log = " ".join(l["message"] for l in an.logs(t["id"]))
    assert "started by Main JARVIS Agent" in log and "tool add_task" in log and "finished" in log
    db.execute("DELETE FROM tasks WHERE title='network test task'")


def test_agent_cannot_use_tools_outside_its_role(monkeypatch):
    fake = Fake([lambda m: call("add_task", {"title": "should not exist"}), lambda m: Resp("tried")])
    use_model(monkeypatch, fake)
    t = an.create("do it", "cyber")
    done = wait_for(lambda: (x := an.get(t["id"]))["status"] == "done" and x)
    assert done["actions"][0]["ok"] is False and not db.one("SELECT id FROM tasks WHERE title='should not exist'")
    assert "outside" in json.dumps(fake.seen[1][1])


def test_dependency_results_are_passed_and_order_is_respected(monkeypatch):
    fake = Fake([lambda m: Resp("RESEARCH-FINDINGS-42"), lambda m: Resp("used the findings")])
    use_model(monkeypatch, fake)
    a = an.create("research X", "research")
    b = an.create("write code from the research", "coding", depends_on=[a["id"]])
    assert b["status"] == "queued"
    wait_for(lambda: an.get(b["id"])["status"] == "done")
    assert an.get(a["id"])["finished_at"] <= an.get(b["id"])["started_at"]
    second_prompt = json.dumps(fake.seen[1][1])
    assert "RESEARCH-FINDINGS-42" in second_prompt and "result of task #" in second_prompt


def test_failed_dependency_fails_the_dependant_without_running_it(monkeypatch):
    class Boom:
        def round(self, *a, **k):
            raise RuntimeError("provider unavailable")
    use_model(monkeypatch, Boom())
    a = an.create("x", "research")
    b = an.create("y", "coding", depends_on=[a["id"]])
    wait_for(lambda: an.get(b["id"])["status"] == "failed")
    assert "provider unavailable" in an.get(a["id"])["error"] and "Dependency task" in an.get(b["id"])["error"]


def test_duplicate_active_tasks_are_not_started_twice(monkeypatch):
    gate = threading.Event()
    use_model(monkeypatch, Fake([lambda m: (gate.wait(10), Resp("ok"))[1]]))
    a = an.create("same job", "research")
    b = an.create("same job", "research")
    assert b["duplicate"] and b["id"] == a["id"]
    assert db.one("SELECT COUNT(*) AS n FROM agent_tasks")["n"] == 1
    gate.set()
    wait_for(lambda: an.get(a["id"])["status"] == "done")


def test_cancel_running_and_queued(monkeypatch):
    gate = threading.Event()
    def slow(m):
        gate.wait(10)
        return call("list_tasks", {})
    use_model(monkeypatch, Fake([slow, lambda m: Resp("never")]))
    a = an.create("long one", "main")
    wait_for(lambda: an.get(a["id"])["status"] == "running")
    q = an.create("waits behind the first (same role)", "main")
    assert an.get(q["id"])["status"] == "queued"
    assert an.cancel(q["id"])["status"] == "cancelled"
    an.cancel(a["id"])
    gate.set()
    wait_for(lambda: an.get(a["id"])["status"] == "cancelled")
    with pytest.raises(an.AgentNetError):
        an.cancel(a["id"])


def test_agents_talk_through_messages_and_subtasks(monkeypatch):
    fake = Fake([lambda m: call("message_agent", {"to": "coding", "content": "please review module X"}, "m1"),
                 lambda m: call("create_subtask", {"role": "research", "instruction": "look up Y"}, "m2"),
                 lambda m: Resp("asked others")])
    use_model(monkeypatch, fake)
    t = an.create("coordinate", "main")
    wait_for(lambda: an.get(t["id"])["status"] == "done")
    msg = db.one("SELECT * FROM agent_messages WHERE from_role='main' AND to_role='coding'")
    assert msg and "review module X" in msg["content"]
    sub = db.one("SELECT * FROM agent_tasks WHERE parent_id=?", (t["id"],))
    assert sub and sub["role"] == "research" and sub["depth"] == 1
    wait_for(lambda: an.get(sub["id"])["status"] in ("done", "failed"))


def test_message_is_delivered_into_the_next_task_of_that_role(monkeypatch):
    an.post_message("research", "coding", "the API key lives in vault X")
    fake = Fake([lambda m: Resp("noted")])
    use_model(monkeypatch, fake)
    t = an.create("do coding", "coding")
    wait_for(lambda: an.get(t["id"])["status"] == "done")
    assert "vault X" in json.dumps(fake.seen[0][1])


def test_plan_delegates_to_roles_and_combine_merges(monkeypatch):
    from core.intelligence import engine
    plan = json.dumps([{"role": "research", "instruction": "find facts", "depends_on": []}, {"role": "coding", "instruction": "implement", "depends_on": [0]}])
    outs, prompts = iter([plan, "FINAL COMBINED ANSWER"]), []
    monkeypatch.setattr(engine, "complete", lambda prompt, *a, **k: (prompts.append(prompt), next(outs))[1])
    use_model(monkeypatch, Fake([lambda m: Resp("facts found"), lambda m: Resp("code written")]))
    r = an.plan("build feature Z")
    assert len(r["tasks"]) == 2
    done = wait_for(lambda: (x := an.get(r["combine"]))["status"] in ("done", "failed") and x, 30)
    assert done["status"] == "done" and done["result"] == "FINAL COMBINED ANSWER"
    assert "facts found" in prompts[1] and "code written" in prompts[1]        # the combine step really received both agents' results


def test_unusable_plan_is_reported_not_faked(monkeypatch):
    from core.intelligence import engine
    monkeypatch.setattr(engine, "complete", lambda *a, **k: "sorry I cannot")
    with pytest.raises(an.AgentNetError, match="did not return a usable plan"):
        an.plan("whatever goal")


def test_restart_marks_running_tasks_interrupted_and_retry_works(monkeypatch):
    tid = db.insert("agent_tasks", kind="task", title="t", instruction="i", role="research", status="running", depends_on="[]", created_at=time.time(), started_at=time.time())
    assert an.recover_marking_only() == 1
    t = an.get(tid)
    assert t["status"] == "interrupted" and "restarted" in t["error"]
    use_model(monkeypatch, Fake([lambda m: Resp("second time ok")]))
    an.retry(tid)
    wait_for(lambda: an.get(tid)["status"] == "done")


def test_after_a_restart_queued_tasks_continue_and_running_ones_are_marked(monkeypatch):
    stuck = db.insert("agent_tasks", kind="task", title="was running", instruction="a", role="research", status="running", depends_on="[]", created_at=time.time(), started_at=time.time())
    waiting = db.insert("agent_tasks", kind="task", title="was queued", instruction="b", role="coding", status="queued", depends_on="[]", created_at=time.time())
    use_model(monkeypatch, Fake([lambda m: Resp("resumed after restart")]))
    assert an.recover() == 1                                  # the real start-up path
    assert an.get(stuck)["status"] == "interrupted"
    wait_for(lambda: an.get(waiting)["status"] == "done")
    assert an.get(waiting)["result"] == "resumed after restart"


def test_status_shows_real_current_assignment(monkeypatch):
    gate = threading.Event()
    use_model(monkeypatch, Fake([lambda m: (gate.wait(10), Resp("x"))[1]]))
    t = an.create("busy work", "sysadmin", title="Busy work")
    wait_for(lambda: an.get(t["id"])["status"] == "running")
    st = {a["role"]: a for a in an.status()["agents"]}
    assert st["sysadmin"]["status"] == "working" and st["sysadmin"]["current"]["id"] == t["id"] and st["research"]["status"] == "idle"
    gate.set()
    wait_for(lambda: an.get(t["id"])["status"] == "done")


# ================================================================== memory / intelligence
def test_project_memory_decisions_items_context_and_unfinished():
    p = im.project_create("Apollo", "moon base dashboard", "uses FastAPI and vanilla JS")
    im.decision_add(p["id"], "Use SQLite for storage", "no server needed")
    it = im.item_add(p["id"], "Write the telemetry parser")
    d = im.item_add(p["id"], "Done already")
    im.item_set(d["id"], "done")
    im.remember("Apollo telemetry arrives every 5 seconds", "note", p["id"])
    ctx = im.context_for("continue working on Apollo telemetry")
    assert "Project 'Apollo'" in ctx and "Use SQLite for storage" in ctx and "Write the telemetry parser" in ctx and "every 5 seconds" in ctx
    assert any(i["title"] == "Write the telemetry parser" for i in im.unfinished()["project_items"])
    assert not any(i["title"] == "Done already" for i in im.unfinished()["project_items"])
    s = im.search("telemetry")
    assert [m["content"] for m in s["memories"]] == ["Apollo telemetry arrives every 5 seconds"]
    assert im.search("SQLite")["decisions"][0]["project"] == "Apollo"
    with pytest.raises(im.MemError):
        im.project_create("apollo")                       # names are unique, case-insensitively


def test_previous_instructions_are_recalled_from_the_conversation_log():
    cid = db.insert("conversations", title="Planning", created_at=time.time(), updated_at=time.time(), source="test")
    db.insert("messages", conversation_id=cid, role="user", content="Please always back up the database before migrating", created_at=time.time())
    r = im.instructions("backup database migrating")
    assert r and "back up the database" in r[0]["content"]
    assert im.search("database migrating")["instructions"]


def test_project_delete_keeps_memories_but_unlinks_them():
    p = im.project_create("Temp")
    m = im.remember("keep me", "note", p["id"])
    im.project_delete(p["id"])
    assert db.one("SELECT project_id FROM memories WHERE id=?", (m["id"],))["project_id"] is None


def test_context_is_given_to_agents_before_they_start(monkeypatch):
    im.project_create("Zephyr", "wind tool", "ctx-marker-777")
    fake = Fake([lambda m: Resp("ok")])
    use_model(monkeypatch, fake)
    t = an.create("continue Zephyr", "coding")
    wait_for(lambda: an.get(t["id"])["status"] == "done")
    assert "ctx-marker-777" in json.dumps(fake.seen[0][1])


# ================================================================== workflows
def G(nodes, edges):
    return {"nodes": nodes, "edges": edges}


def act(i, tool, args=None, **p):
    return {"id": i, "type": "action", "params": {"tool": tool, "args": args or {}, **p}}


def test_workflow_validation_rejects_bad_graphs():
    with pytest.raises(wf.WorkflowError, match="unknown tool"):
        wf.save("x", G([act("a", "no_such_tool")], []))
    with pytest.raises(wf.WorkflowError, match="exactly one starting"):
        wf.save("x", G([act("a", "list_tasks"), act("b", "list_tasks")], []))
    with pytest.raises(wf.WorkflowError, match="can't be used"):
        wf.save("x", G([act("a", "automation_list")], []))
    with pytest.raises(wf.WorkflowError, match="missing"):
        wf.save("x", G([act("a", "add_task")], []))
    with pytest.raises(wf.WorkflowError, match="true/false"):
        wf.save("x", G([act("a", "list_tasks"), act("b", "list_tasks")], [{"from": "a", "to": "b", "label": "true"}]))


def test_workflow_runs_steps_passes_outputs_and_follows_conditions():
    g = G([act("a", "add_task", {"title": "wf-task"}),
           {"id": "c", "type": "condition", "params": {"left": "{steps.a.ok}", "op": "truthy", "right": ""}},
           {"id": "n", "type": "notify", "params": {"message": "task created: {steps.a.result}"}},
           {"id": "bad", "type": "notify", "params": {"message": "should not run"}}],
          [{"from": "a", "to": "c", "label": ""}, {"from": "c", "to": "n", "label": "true"}, {"from": "c", "to": "bad", "label": "false"}])
    w = wf.save("Make task", g)
    assert w["risks"][0]["tool"] == "add_task"
    r = wf.start(w["id"])
    run = wait_for(lambda: (x := wf.get_run(r["run"]))["finished_at"] and x)
    assert run["status"] == "ok", run
    assert [e["node"] for e in run["trace"]] == ["a", "c", "n"] and all(e["ok"] for e in run["trace"])
    assert db.one("SELECT id FROM tasks WHERE title='wf-task'")
    assert "task created" in run["trace"][2]["detail"]
    assert wf.get(w["id"])["run_count"] == 1 and wf.get(w["id"])["last_status"] == "ok"
    db.execute("DELETE FROM tasks WHERE title='wf-task'")


def test_condition_false_branch_and_numeric_compare():
    g = G([{"id": "c", "type": "condition", "params": {"left": "{ctx.value}", "op": ">", "right": "80"}},
           {"id": "hi", "type": "notify", "params": {"message": "high"}}, {"id": "lo", "type": "notify", "params": {"message": "low"}}],
          [{"from": "c", "to": "hi", "label": "true"}, {"from": "c", "to": "lo", "label": "false"}])
    w = wf.save("branch", g)
    r = wf.start(w["id"], {"value": "42"})
    run = wait_for(lambda: (x := wf.get_run(r["run"]))["finished_at"] and x)
    assert [e["node"] for e in run["trace"]] == ["c", "lo"]


def test_failed_step_stops_the_run_with_the_real_error_and_error_edge_handles_it():
    g1 = G([act("a", "list_directory", {"path": "/definitely/not/here"}), {"id": "n", "type": "notify", "params": {"message": "after"}}], [{"from": "a", "to": "n", "label": ""}])
    w1 = wf.save("fails", g1)
    r = wf.start(w1["id"])
    run = wait_for(lambda: (x := wf.get_run(r["run"]))["finished_at"] and x)
    assert run["status"] == "failed" and "step a" in run["error"] and len(run["trace"]) == 1 and run["trace"][0]["ok"] is False
    g2 = G([act("a", "list_directory", {"path": "/definitely/not/here"}), {"id": "n", "type": "notify", "params": {"message": "recovered"}}], [{"from": "a", "to": "n", "label": "error"}])
    w2 = wf.save("handled", g2)
    r2 = wf.start(w2["id"])
    run2 = wait_for(lambda: (x := wf.get_run(r2["run"]))["finished_at"] and x)
    assert run2["status"] == "ok" and [e["node"] for e in run2["trace"]] == ["a", "n"]


def test_pause_resume_and_stop_a_running_workflow():
    g = G([{"id": "d", "type": "delay", "params": {"seconds": 1}}, {"id": "n", "type": "notify", "params": {"message": "end"}},
           {"id": "m", "type": "notify", "params": {"message": "very end"}}], [{"from": "d", "to": "n", "label": ""}, {"from": "n", "to": "m", "label": ""}])
    w = wf.save("slow", g)
    r = wf.start(w["id"])
    assert wf.start(w["id"])["status"] == "skipped"                       # never two runs at once
    wf.control(r["run"], "pause")
    run = wait_for(lambda: (x := wf.get_run(r["run"]))["status"] == "paused" and x, 10)      # it really stops at the next step boundary
    time.sleep(1.2)
    assert not wf.get_run(r["run"])["finished_at"] and wf.get_run(r["run"])["trace"] == []       # and stays stopped: no step ran while paused
    wf.control(r["run"], "resume")
    done = wait_for(lambda: (x := wf.get_run(r["run"]))["finished_at"] and x, 10)
    assert done["status"] == "ok" and [e["node"] for e in done["trace"]] == ["d", "n", "m"]
    r2 = wf.start(w["id"])
    wf.control(r2["run"], "pause")
    wait_for(lambda: wf.get_run(r2["run"])["status"] == "paused", 10)
    wf.control(r2["run"], "stop")
    run2 = wait_for(lambda: (x := wf.get_run(r2["run"]))["finished_at"] and x, 10)
    assert run2["status"] == "stopped"
    with pytest.raises(wf.WorkflowError):
        wf.control(r2["run"], "stop")


def test_dangerous_step_waits_for_approval_then_continues_or_stops():
    @registry.tool("operations", "zz_test_dangerous", "test only", risk="dangerous")
    def _danger(a):
        return {"did": "the dangerous thing"}
    try:
        g = G([act("a", "zz_test_dangerous"), {"id": "n", "type": "notify", "params": {"message": "result {steps.a.result}"}}], [{"from": "a", "to": "n", "label": ""}])
        w = wf.save("needs approval", g)
        assert w["risks"][0]["risk"] == "dangerous"
        r = wf.start(w["id"])
        run = wait_for(lambda: (x := wf.get_run(r["run"]))["status"].startswith("waiting") and x)
        aid = int(run["status"].split("#")[1])
        assert registry.get_approval(aid)["status"] == "pending"
        assert not wf.get_run(r["run"])["finished_at"]                       # really paused on the owner's decision
        registry.decide(aid, True, OWNER)
        run = wait_for(lambda: (x := wf.get_run(r["run"]))["finished_at"] and x, 20)
        assert run["status"] == "ok" and "the dangerous thing" in run["trace"][1]["detail"]
        r2 = wf.start(w["id"])
        run2 = wait_for(lambda: (x := wf.get_run(r2["run"]))["status"].startswith("waiting") and x)
        registry.decide(int(run2["status"].split("#")[1]), False, OWNER)
        run2 = wait_for(lambda: (x := wf.get_run(r2["run"]))["finished_at"] and x, 20)
        assert run2["status"] == "failed" and "rejected" in run2["error"]
    finally:
        registry.tools.pop("zz_test_dangerous", None)
        registry.agents["operations"].tools.remove("zz_test_dangerous")


def test_interval_trigger_starts_the_workflow_and_restart_marks_active_runs_interrupted():
    g = G([{"id": "n", "type": "notify", "params": {"message": "tick"}}], [])
    w = wf.save("scheduled", g, {"type": "interval", "minutes": 5})
    assert wf.tick(time.time()) == 0                                     # not due yet
    assert wf.tick(time.time() + 400) == 1                               # five minutes later it fires
    wait_for(lambda: not wf.get(w["id"])["running_run"])
    assert wf.runs(w["id"])[0]["reason"].startswith("every 5")
    rid = db.insert("workflow_runs", workflow_id=w["id"], status="running", trace="[]", started_at=time.time())
    assert wf.recover() == 1 and wf.get_run(rid)["status"] == "interrupted"


def test_disabled_workflow_does_not_fire_and_delete_cleans_up():
    g = G([{"id": "n", "type": "notify", "params": {"message": "x"}}], [])
    w = wf.save("off", g, {"type": "interval", "minutes": 5})
    wf.set_enabled(w["id"], False)
    assert wf.tick(time.time() + 9999) == 0
    wf.delete(w["id"])
    assert not db.one("SELECT id FROM workflows WHERE id=?", (w["id"],))


# ================================================================== remote command system
def test_tailnet_reports_real_state_and_public_exposure(monkeypatch):
    from core.computer_control import network as net
    monkeypatch.setattr(net, "tailscale", lambda max_age=0: {"installed": True, "running": True, "state": "Running", "tailnet": "me.ts.net", "self": {"name": "kali", "dns": "kali.me.ts.net"},
        "peers": [{"name": "iphone", "dns": "iphone.me.ts.net", "os": "iOS", "online": True, "ip": "100.1.1.1", "last_seen": "now"}, {"name": "ipad", "dns": "ipad.me.ts.net", "os": "iOS", "online": False}],
        "serve": True, "funnel": True, "note": "WARNING"})
    t = remote.tailnet()
    assert t["devices"][0]["name"] == "iphone" and t["devices"][0]["online"] is True and t["devices"][1]["online"] is False
    assert t["public_exposure"] is True
    assert remote.laptop()["tailscale"]["reachable_from_tailnet"] is True
    monkeypatch.setattr(net, "tailscale", lambda max_age=0: {"installed": False})
    assert remote.tailnet()["installed"] is False and "not installed" in remote.tailnet()["note"]


def test_metrics_and_apps_are_live_readings():
    m = remote.metrics()
    assert 0 <= m["cpu"] <= 100 and m["mem"]["total"] > 0 and m["disk"]["total"] > 0 and m["net"]["recv"] >= 0
    assert "terminal" in remote.apps()["apps"]


def test_remote_shell_needs_desktop_approval_then_really_runs():
    c = remote.submit("shell", "echo remote_marker_$((6*7))", "remote", "iphone", "iPhone")
    row = wait_for(lambda: (lambda x: x if (x["status"].startswith("waiting") or x["finished_at"]) else None)(remote.get(c["id"])))
    if row["status"].startswith("waiting"):
        assert row["approval_id"] and not row["finished_at"]
        assert remote.submit("shell", "echo remote_marker_$((6*7))", "remote", "iphone")["duplicate"]       # no double submit
        registry.decide(row["approval_id"], True, OWNER)
    done = wait_for(lambda: (x := remote.get(c["id"]))["finished_at"] and x, 30)
    assert done["status"] == "done", done
    assert "remote_marker_42" in json.dumps(done["result"])               # computed by a real shell, not echoed back


def test_remote_shell_rejection_and_cancel_are_recorded():
    c = remote.submit("shell", "rm -rf /tmp/zz_not_real_dir_remote", "remote", "iphone")
    row = wait_for(lambda: (x := remote.get(c["id"]))["status"].startswith("waiting") and x)
    registry.decide(row["approval_id"], False, OWNER)
    done = wait_for(lambda: (x := remote.get(c["id"]))["finished_at"] and x)
    assert done["status"] == "failed" and "rejected" in done["error"]
    c2 = remote.submit("shell", "rm -rf /tmp/zz_not_real_dir_remote2", "remote", "iphone")
    wait_for(lambda: remote.get(c2["id"])["status"].startswith("waiting"))
    assert remote.cancel(c2["id"])["status"] == "cancelled"


def test_remote_task_goes_through_the_agent_network(monkeypatch):
    use_model(monkeypatch, Fake([lambda m: Resp("the answer from the main agent")]))
    c = remote.submit("task", "what is on my to-do list", "remote", "iphone")
    done = wait_for(lambda: (x := remote.get(c["id"]))["finished_at"] and x, 30)
    assert done["status"] == "done" and done["result"]["result"] == "the answer from the main agent"
    assert db.one("SELECT id FROM agent_tasks WHERE title LIKE 'Remote:%'")


def test_remote_commands_active_at_restart_are_interrupted():
    cid = db.insert("remote_commands", kind="shell", command="x", status="running", created_at=time.time())
    assert remote.recover() == 1 and remote.get(cid)["status"] == "interrupted"


# ================================================================== operations centre
def test_operations_reflects_real_state_and_routes_controls():
    from core.computer_control import jobs
    j = jobs.start("sleep 30")
    try:
        snap = ops.snapshot()
        it = next(i for i in snap["items"] if i["id"] == f"job:{j['job_id']}")
        assert it["status"] == "running" and it["controls"] == ["stop"] and snap["counts"]["running"] >= 1
        assert "sleep 30" in ops.logs("job", j["job_id"])["title"]
        ops.control("job", j["job_id"], "stop")
        wait_for(lambda: next(i for i in ops.snapshot()["items"] if i["id"] == f"job:{j['job_id']}")["status"] == "cancelled")
    finally:
        jobs.stop_all()
    with pytest.raises(ops.OpsError):
        ops.control("job", j["job_id"], "pause")                  # shell jobs genuinely cannot be paused: refused, not faked


def test_operations_lists_agent_tasks_workflow_runs_and_pending_approvals(monkeypatch):
    use_model(monkeypatch, Fake([lambda m: Resp("done")]))
    t = an.create("ops visible task", "research")
    wait_for(lambda: an.get(t["id"])["status"] == "done")
    w = wf.save("ops wf", G([{"id": "n", "type": "notify", "params": {"message": "x"}}], []))
    r = wf.start(w["id"])
    wait_for(lambda: wf.get_run(r["run"])["finished_at"])
    @registry.tool("operations", "zz_ops_pending", "test only", risk="dangerous")
    def _pending(a):
        return {"ok": True}
    ap = registry.execute("zz_ops_pending", {}, OWNER)
    assert ap["pending_approval"]
    snap = ops.snapshot()
    ids = {i["id"]: i for i in snap["items"]}
    assert ids[f"agent:{t['id']}"]["status"] == "completed" and ids[f"workflow:{r['run']}"]["status"] == "completed"
    assert "ops visible task" in ops.logs("agent", t["id"])["title"] and ops.logs("agent", t["id"])["status"] == "done"
    assert set(snap["counts"]) == {"running", "pending", "completed", "failed", "paused", "cancelled"}
    try:
        appr = [i for i in ops.snapshot()["items"] if i["kind"] == "approval"]
        assert appr and appr[0]["status"] == "pending" and "zz_ops_pending" in appr[0]["title"]
    finally:
        registry.decide(ap["approval_id"], False, OWNER)
        registry.tools.pop("zz_ops_pending", None)
        registry.agents["operations"].tools.remove("zz_ops_pending")


def test_ops_stop_and_retry_agent_tasks_via_controls(monkeypatch):
    class Boom:
        def round(self, *a, **k):
            raise RuntimeError("nope")
    use_model(monkeypatch, Boom())
    t = an.create("will fail", "automation")
    wait_for(lambda: an.get(t["id"])["status"] == "failed")
    it = next(i for i in ops.snapshot()["items"] if i["id"] == f"agent:{t['id']}")
    assert it["status"] == "failed" and "retry" in it["controls"] and "nope" in it["detail"]
    use_model(monkeypatch, Fake([lambda m: Resp("fine now")]))
    ops.control("agent", t["id"], "retry")
    wait_for(lambda: an.get(t["id"])["status"] == "done")


# ================================================================== HTTP API
@pytest.fixture
def client():
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        yield c


def test_api_end_to_end(client, monkeypatch):
    use_model(monkeypatch, Fake([lambda m: Resp("api result")]))
    assert client.get("/api/ops", headers={}).status_code == 401                          # authentication is required
    r = client.post("/api/agentnet/tasks", headers=H, json={"instruction": "api task", "role": "research"})
    assert r.status_code == 200
    tid = r.json()["id"]
    wait_for(lambda: client.get(f"/api/agentnet/tasks/{tid}", headers=H).json()["status"] == "done")
    d = client.get(f"/api/agentnet/tasks/{tid}", headers=H).json()
    assert d["result"] == "api result" and d["logs"]
    assert client.get("/api/agentnet", headers=H).json()["agents"][0]["role"] == "main"
    assert client.post("/api/agentnet/tasks", headers=H, json={"instruction": "x", "role": "wizard"}).status_code == 400
    assert client.get("/api/agentnet/tasks/99999", headers=H).status_code == 404
    snap = client.get("/api/ops", headers=H).json()
    assert any(i["id"] == f"agent:{tid}" for i in snap["items"])
    assert client.get(f"/api/ops/logs/agent/{tid}", headers=H).json()["status"] == "done"
    assert client.post("/api/ops/control", headers=H, json={"kind": "agent", "ref": str(tid), "action": "stop"}).status_code == 400
    p = client.post("/api/intel/projects", headers=H, json={"name": "API project", "description": "d"}).json()
    assert client.post("/api/intel/projects", headers=H, json={"name": "API project"}).status_code == 400
    client.post("/api/intel/decisions", headers=H, json={"project_id": p["id"], "decision": "ship it"})
    assert client.get("/api/intel/context", headers=H, params={"q": "API project work"}).json()["context"].count("ship it") == 1
    w = client.post("/api/workflows", headers=H, json={"name": "api wf", "graph": G([{"id": "n", "type": "notify", "params": {"message": "hi"}}], [])}).json()
    assert client.post("/api/workflows", headers=H, json={"name": "bad", "graph": {"nodes": [], "edges": []}}).status_code == 400
    run = client.post(f"/api/workflows/{w['id']}/run", headers=H).json()
    wait_for(lambda: client.get(f"/api/workflows/runs/{run['run']}", headers=H).json()["status"] == "ok")
    assert client.get("/api/remote/overview", headers=H).json()["laptop"]["online"] is True
    assert client.get("/api/remote/metrics", headers=H).json()["cpu"] >= 0
    assert client.post("/api/remote/commands", headers=H, json={"kind": "bogus", "command": "x"}).status_code == 400
