"""AI brain against a protocol-faithful fake OpenAI server (real SDK code path)."""

from __future__ import annotations

import asyncio
import time

from conftest import configure_ai


def _collect(ctx):
    events = []
    sub = ctx.bus.subscribe()

    def drain():
        while not sub.queue.empty():
            events.append(sub.queue.get_nowait())
        return events

    return drain


def test_streaming_tool_call_and_verified_answer(started, fake_openai):
    ctx, loop = started
    from fake_openai import REQUESTS

    configure_ai(ctx, fake_openai)
    drain = _collect(ctx)
    r = loop.run_until_complete(ctx.orchestrator.handle_message("How much space do I have left?"))
    assert r["mode"] == "ai"
    assert r["reply"].startswith("Done. Verified result:") and "free on" in r["reply"]
    assert r["actions"] and "disk_usage → ok" in r["actions"][0]
    types = [e["type"] for e in drain()]
    assert "chat.delta" in types and "tool.start" in types and "tool.end" in types and types[-1] in ("chat.done", "agent.update")
    # the tool result went back to the model as function_call_output with the same call id
    second = REQUESTS[-1]["body"]["input"]
    call = next(i for i in second if i.get("type") == "function_call")
    out = next(i for i in second if i.get("type") == "function_call_output")
    assert call["call_id"] == out["call_id"] and '"ok": true' in out["output"]
    assert REQUESTS[0]["body"]["stream"] is True and REQUESTS[0]["body"]["store"] is False
    assert any(t.get("name") == "delegate_to_agent" for t in REQUESTS[0]["body"]["tools"])
    usage = ctx.db.query("SELECT * FROM usage")
    assert len(usage) >= 2 and usage[0]["total_tokens"] == 150
    # conversation persisted with actions metadata
    msgs = ctx.db.query("SELECT role, meta FROM messages")
    assert msgs[-1]["role"] == "assistant" and "disk_usage" in msgs[-1]["meta"]


def test_plain_conversation(started, fake_openai):
    ctx, loop = started
    configure_ai(ctx, fake_openai)
    r = loop.run_until_complete(ctx.orchestrator.handle_message("Good evening, JARVIS."))
    assert r["mode"] == "ai" and r["reply"] == "Good evening. All systems are operational."
    r2 = loop.run_until_complete(ctx.orchestrator.handle_message("and how are you?", conversation_id=r["conversation_id"]))
    from fake_openai import REQUESTS

    inp = REQUESTS[-1]["body"]["input"]
    assert any(i.get("role") == "assistant" and "operational" in str(i.get("content")) for i in inp)  # multi-turn context
    assert r2["conversation_id"] == r["conversation_id"]


def test_delegation_to_terminal_agent(started, fake_openai):
    ctx, loop = started
    configure_ai(ctx, fake_openai)
    ctx.settings.update({"security": {"medium_risk_policy": "auto"}})
    drain = _collect(ctx)
    r = loop.run_until_complete(ctx.orchestrator.handle_message("Please delegate a quick terminal check"))
    assert r["mode"] == "ai"
    assert "delegate_to_agent" in r["actions"][0]
    evs = drain()
    deleg = [e for e in evs if e["type"] == "agent.delegation"]
    assert deleg and deleg[0]["data"]["to"] == "terminal"
    ends = [e["data"] for e in evs if e["type"] == "tool.end" and e["data"]["tool"] == "run_command"]
    assert ends and ends[0]["ok"] and ends[0]["agent"] == "terminal"
    assert "jarvis-fake-delegation" in r["reply"]
    st = ctx.agents_state.snapshot()
    assert st["terminal"]["state"] == "done" and st["terminal"]["tool_calls"] >= 1


def test_complex_task_plans_and_executes_in_parallel(started, fake_openai):
    ctx, loop = started
    configure_ai(ctx, fake_openai)
    r = loop.run_until_complete(ctx.orchestrator.handle_message("Run a complex health inspection for me"))
    assert r["mode"] == "ai" and "run_complex_task" in r["actions"][0]
    tasks = ctx.tasks.list()
    t = tasks[0]
    assert t["status"] == "completed", t
    assert [s["status"] for s in t["steps"]] == ["completed", "completed", "completed"]
    s1, s2, s3 = t["steps"]
    assert s3["started"] >= max(s1["finished"], s2["finished"])  # dependency respected
    assert abs(s1["started"] - s2["started"]) < 1.5  # independent steps ran in parallel
    assert t["result"] and t["title"] == "Fake multi-agent plan"
    # duplicate task prevention while running

    async def dedupe():
        step = [{"id": "a", "title": "x", "agent": "files", "instructions": "Task from jarvis: disk usage please", "depends_on": []}]
        a = ctx.tasks.create("Check disks then report", steps=step)
        b = ctx.tasks.create("check   disks then REPORT", steps=step)
        await ctx.tasks.wait(a.id, 30)
        return a, b

    a, b = loop.run_until_complete(dedupe())
    assert a.id == b.id


def test_task_cancellation(started, fake_openai):
    ctx, loop = started
    configure_ai(ctx, fake_openai)

    async def scenario():
        t = ctx.tasks.create("long running check", steps=[{"id": "a", "title": "sleep", "agent": "terminal",
                                                           "instructions": "Task from jarvis: echo", "depends_on": []}])
        await asyncio.sleep(0.05)
        assert await ctx.tasks.cancel(t.id)
        await asyncio.sleep(0.1)
        return ctx.tasks.get(t.id)

    t = loop.run_until_complete(scenario())
    assert t.status == "cancelled"


def test_loop_prevention(started, fake_openai):
    ctx, loop = started
    configure_ai(ctx, fake_openai)
    t0 = time.time()
    r = loop.run_until_complete(ctx.orchestrator.handle_message("loop forever please"))
    assert time.time() - t0 < 30
    assert any("failed" in a for a in r["actions"])  # repeated identical calls get stopped
    assert len(r["actions"]) <= 12


def test_unsupported_parameter_is_dropped_and_remembered(started, fake_openai):
    ctx, loop = started
    configure_ai(ctx, fake_openai, model="no-temperature-model", temperature=0.4)
    r = loop.run_until_complete(ctx.orchestrator.handle_message("Hello"))
    assert r["mode"] == "ai" and "operational" in r["reply"]
    assert "temperature" in ctx.llm._unsupported["no-temperature-model"]


def test_bad_key_falls_back_to_offline_mode(started, fake_openai):
    ctx, loop = started
    configure_ai(ctx, fake_openai, key="sk-bad-key-000000000000000")
    r = loop.run_until_complete(ctx.orchestrator.handle_message("how much space do I have left?"))
    assert r["mode"] == "offline" and "free" in r["reply"] and "rejected the API key" in r["reply"]
    assert ctx.state.subsystems["ai"].status == "error"


def test_chat_completions_mode(started, fake_openai):
    ctx, loop = started
    configure_ai(ctx, fake_openai, api_mode="chat")
    r = loop.run_until_complete(ctx.orchestrator.handle_message("How much storage is free?"))
    assert r["mode"] == "ai" and "Verified result" in r["reply"] and "disk_usage → ok" in r["actions"][0]
    from fake_openai import REQUESTS

    assert all(x["endpoint"] == "chat" for x in REQUESTS)


def test_ai_misc_endpoints(started, fake_openai, run):
    ctx, loop = started
    configure_ai(ctx, fake_openai)
    models = loop.run_until_complete(ctx.llm.list_models())
    assert "gpt-fake-1" in models and "whisper-1" not in models and "text-embedding-3-small" not in models
    t = loop.run_until_complete(ctx.llm.test_connection())
    assert t["ok"] and t["reply"]
    assert loop.run_until_complete(ctx.llm.transcribe(b"RIFF....", "a.wav")) == "open terminal"
    audio = loop.run_until_complete(ctx.llm.speech("hello", voice="onyx", model="gpt-4o-mini-tts"))
    assert audio[:4] == b"RIFF"


def test_memory_extraction_and_summary(started, fake_openai):
    ctx, loop = started
    configure_ai(ctx, fake_openai)
    ctx.settings.update({"memory": {"auto_extract": True}, "ai": {"summarize_after_messages": 6}})
    cid = None
    for i in range(6):
        r = loop.run_until_complete(ctx.orchestrator.handle_message(f"my project note number {i}", conversation_id=cid))
        cid = r["conversation_id"]
    loop.run_until_complete(asyncio.sleep(0.5))
    assert any("Omnix" in m["content"] for m in ctx.memory.list())
    conv = ctx.db.query_one("SELECT summary, summarized_upto FROM conversations WHERE id=?", (cid,))
    assert conv["summary"] and conv["summarized_upto"] > 0


def test_fast_path_skips_ai_for_simple_commands(started, fake_openai):
    ctx, loop = started
    configure_ai(ctx, fake_openai)
    ctx.settings.update({"ai": {"fast_path": True}})
    from fake_openai import REQUESTS

    r = loop.run_until_complete(ctx.orchestrator.handle_message("what time is it"))
    assert r["mode"] == "fast_path" and not REQUESTS
