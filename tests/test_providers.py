"""Multi-model AI: one interface for every provider, switching keeps the conversation, failures are reported and
never silently replaced by another model, keys never leak."""
import json
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

from backend.services import kv
from core import config
from core.intelligence import engine, providers
from security.auth import Principal

OWNER = Principal(username="owner", client="desktop")


class Scripted(providers.Provider):
    """A provider that records what it was sent and answers from a script (no network)."""

    def __init__(self, pid, replies):
        super().__init__(pid, pid.title(), None, needs_key=False)
        self.replies, self.seen = list(replies), []

    def default_model(self):
        return f"{self.id}-model"

    def round(self, model, messages, tools, on_text=None, on_tools=None, native=None, max_tokens=None, purpose="chat"):
        self.seen.append({"model": model, "messages": messages, "tools": tools})
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        if on_text and r.content and not r.calls:
            on_text(r.content)
        return r


@pytest.fixture
def two(monkeypatch):
    a = Scripted("alpha", [])
    b = Scripted("beta", [])
    monkeypatch.setitem(providers.PROVIDERS, "alpha", a)
    monkeypatch.setitem(providers.PROVIDERS, "beta", b)
    for k in ("ai_models", "ai_conversation_models", "agent_models"):
        kv.set(k, {})
    kv.set("ai_provider", "alpha")
    yield a, b
    kv.set("ai_provider", "openai")
    for k in ("ai_models", "ai_conversation_models", "agent_models"):
        kv.set(k, {})


def test_switching_models_keeps_the_conversation(two):
    a, b = two
    cid = engine.new_conversation("desktop", "switch test")
    a.replies = [providers.Round("Noted: your locker code is 4417.", [])]
    r1 = engine.chat("Remember my locker code is 4417.", OWNER, cid)
    assert r1["model"] == "alpha:alpha-model"
    kv.set("ai_conversation_models", {str(cid): "beta:beta-large"})      # switch mid-conversation
    b.replies = [providers.Round("It is 4417.", [])]
    r2 = engine.chat("What is my locker code?", OWNER, cid)
    assert r2["model"] == "beta:beta-large" and b.seen[0]["model"] == "beta-large"
    sent = [m["content"] for m in b.seen[0]["messages"] if m["role"] in ("user", "assistant")]
    assert "Remember my locker code is 4417." in sent and "Noted: your locker code is 4417." in sent
    assert "running on Beta, model beta-large" in b.seen[0]["messages"][0]["content"]   # it knows which model it is
    rows = engine.db.query("SELECT model FROM messages WHERE conversation_id=? AND role='assistant'", (cid,))
    assert [r["model"] for r in rows] == ["alpha:alpha-model", "beta:beta-large"]


def test_tool_calling_works_through_any_provider(two, monkeypatch):
    a, _ = two
    cid = engine.new_conversation("desktop", "tools")
    a.replies = [providers.Round("", [{"id": "c1", "name": "list_proposals", "arguments": "{}"}]),
                 providers.Round("You have no open proposals.", [])]
    out = engine.chat("Any proposals?", OWNER, cid)
    assert out["reply"] == "You have no open proposals."
    assert out["actions"][0]["tool"] == "list_proposals" and out["actions"][0]["ok"]
    second = a.seen[1]["messages"]
    assert any(m["role"] == "tool" and m["tool_call_id"] == "c1" for m in second)


def test_failure_is_reported_and_no_other_model_is_tried(two):
    a, b = two
    cid = engine.new_conversation("desktop", "fail")
    a.replies = [providers.ProviderError("Alpha model 'alpha-model' is not available to this account.", "model")]
    out = engine.chat("hello", OWNER, cid)
    assert "alpha:alpha-model" in out["reply"] and "not available" in out["reply"]
    assert "have not switched" in out["reply"] and b.seen == []


def test_unconfigured_provider_is_a_clear_error(monkeypatch, two):
    kv.set("ai_provider", "anthropic")
    monkeypatch.setattr(config, "get", lambda k: "")
    out = engine.chat("hi", OWNER, engine.new_conversation("desktop", "nokey"))
    assert "Anthropic Claude API key is not set" in out["reply"]


def test_agents_can_have_their_own_model(two, monkeypatch):
    from core.orchestration import delegation
    a, b = two
    agent = next(iter(engine.registry.agents))
    kv.set("agent_models", {agent: "beta:beta-small"})
    b.replies = [providers.Round("agent done", [])]
    res = delegation.delegate(agent, "check something", OWNER)
    assert res["result"] == "agent done" and res["model"] == "beta:beta-small" and a.seen == []


def test_errors_never_contain_keys(monkeypatch):
    monkeypatch.setattr(config, "get", lambda k: "sk-ant-api03-SECRETSECRETSECRET" if k == "anthropic_api_key" else "")
    exc = type("AuthenticationError", (Exception,), {"status_code": 401})("bad key sk-ant-api03-SECRETSECRETSECRET")
    e = providers.classify(exc, "Anthropic Claude", "claude-opus-5-5")
    assert "SECRET" not in str(e) and e.kind == "auth"
    assert "SECRET" not in providers.redact("Authorization: Bearer abcdefghijklmnopqrstu and AIzaSyA1234567890abcdefghijk")
    nf = type("NotFoundError", (Exception,), {"status_code": 404})("no such model")
    assert providers.classify(nf, "OpenAI", "gpt-x").kind == "model"
    rl = type("RateLimitError", (Exception,), {"status_code": 429})("slow down")
    assert providers.classify(rl, "OpenAI", "gpt-x").kind == "rate_limit"


def test_history_translates_to_claude_format():
    msgs = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "time?"},
            {"role": "assistant", "content": None,
             "tool_calls": [{"id": "t1", "type": "function", "function": {"name": "get_time", "arguments": "{}"}},
                            {"id": "t2", "type": "function", "function": {"name": "get_date", "arguments": "{\"tz\":\"UTC\"}"}}]},
            {"role": "tool", "tool_call_id": "t1", "content": "{\"ok\":true}"},
            {"role": "tool", "tool_call_id": "t2", "content": "{\"ok\":true}"},
            {"role": "assistant", "content": "Noon, Friday."}, {"role": "user", "content": "thanks"}]
    system, out = providers.AnthropicProvider.to_anthropic(msgs)
    assert system == "SYS"
    assert [m["role"] for m in out] == ["user", "assistant", "user", "assistant", "user"]
    assert out[1]["content"][1] == {"type": "tool_use", "id": "t2", "name": "get_date", "input": {"tz": "UTC"}}
    assert [b["tool_use_id"] for b in out[2]["content"]] == ["t1", "t2"]       # both results in one user turn
    native = {"t1": [NS(type="thinking"), NS(type="tool_use")]}
    _, out2 = providers.AnthropicProvider.to_anthropic(msgs, native)
    assert out2[1]["content"] is native["t1"]          # this request's own Claude turn replayed verbatim


def test_history_repairs_tool_calls_missing_a_response():
    """A restart/crash mid-tool-execution can leave an assistant tool_calls row with no stored tool
    response; OpenAI rejects such a request outright, so history() must synthesize one."""
    cid = engine.new_conversation("desktop", "orphaned tool call")
    engine.store_message(cid, "user", "run it", "desktop", broadcast=False)
    engine.store_message(cid, "assistant", None, "jarvis",
                          tool_calls=[{"id": "call_1", "type": "function",
                                       "function": {"name": "do_thing", "arguments": "{}"}}], broadcast=False)
    # no matching tool response was ever stored (the process died before it could run)
    out = engine.history(cid)
    assert [m["role"] for m in out] == ["user", "assistant", "tool"]
    assert out[2]["tool_call_id"] == "call_1"
    assert json.loads(out[2]["content"])["ok"] is False


def test_claude_round_streams_text_and_maps_tool_calls(monkeypatch):
    p = providers.AnthropicProvider()
    monkeypatch.setattr(config, "get", lambda k: "sk-ant-test-key-123456" if k == "anthropic_api_key" else "")
    final = NS(content=[NS(type="text", text="Checking."), NS(type="tool_use", id="tu1", name="get_time", input={"a": 1})],
               stop_reason="tool_use", usage=NS(input_tokens=10, output_tokens=5))
    events = [NS(type="content_block_delta", delta=NS(type="text_delta", text="Checking.")),
              NS(type="content_block_start", content_block=NS(type="tool_use"))]
    sent = {}

    class Stream:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def __iter__(self): return iter(events)
        def get_final_message(self): return final

    p.client = lambda: NS(messages=NS(stream=lambda **kw: (sent.update(kw), Stream())[1]))
    got, tools_seen = [], []
    r = p.round("claude-opus-5-5", [{"role": "system", "content": "S"}, {"role": "user", "content": "hi"}],
                [{"type": "function", "function": {"name": "get_time", "description": "d", "parameters": {"type": "object"}}}],
                on_text=got.append, on_tools=lambda: tools_seen.append(1))
    assert got == ["Checking."] and tools_seen == [1]
    assert r.calls == [{"id": "tu1", "name": "get_time", "arguments": json.dumps({"a": 1})}] and r.native == final.content
    assert sent["system"] == [{"type": "text", "text": "S", "cache_control": {"type": "ephemeral"}}] and sent["tools"][0]["input_schema"] == {"type": "object"}
    assert sent["output_config"] == {"effort": kv.get("ai_effort", "low")} and "fallbacks" not in sent


def test_claude_refusal_is_reported_not_rerouted(monkeypatch):
    p = providers.AnthropicProvider()
    monkeypatch.setattr(config, "get", lambda k: "sk-ant-test-key-123456" if k == "anthropic_api_key" else "")
    final = NS(content=[], stop_reason="refusal", stop_details=NS(category="cyber"), usage=None)

    class Stream:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def __iter__(self): return iter([])
        def get_final_message(self): return final

    p.client = lambda: NS(messages=NS(stream=lambda **kw: Stream()))
    with pytest.raises(providers.ProviderError, match="declined.*No other model was tried"):
        p.round("claude-opus-5-5", [{"role": "user", "content": "x"}], [])


def test_api_selection_and_validation(two):
    from backend.api.app import app
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        c.headers["Authorization"] = f"Bearer {config.settings.desktop_token}"
        st = c.get("/api/ai").json()
        assert {p["id"] for p in st["providers"]} >= {"openai", "anthropic", "gemini", "ollama", "custom"}
        assert "sk-" not in json.dumps(st)            # key names only, never key values
        assert c.put("/api/ai/default", json={"provider": "beta", "model": "beta-xl"}).json()["default"] == \
            {"provider": "beta", "model": "beta-xl"}
        assert c.put("/api/ai/default", json={"provider": "nope", "model": "x"}).status_code == 404
        assert c.put("/api/ai/default", json={"provider": "beta", "model": "has space"}).status_code == 400
        cid = engine.new_conversation("desktop", "api switch")
        assert c.put(f"/api/ai/conversation/{cid}", json={"provider": "alpha", "model": "alpha-2"}).json()["model"] == "alpha:alpha-2"
        assert c.get(f"/api/ai/conversation/{cid}").json() == {"conversation_id": cid, "model": "alpha:alpha-2", "own_choice": True}
        assert c.put(f"/api/ai/conversation/{cid}", json={}).json()["model"] == "beta:beta-xl"     # back to default
        assert c.put("/api/settings", json={"preferences": {"ai_models": {}}}).status_code == 400
    with TestClient(app, client=("100.64.0.9", 5000)) as remote:
        from security import auth
        if not auth.db.one("SELECT 1 FROM users WHERE username='remoteowner'"):
            auth.create_user("remoteowner", "remote-password-123")
        tok = auth.issue_token("remoteowner", "owner", "remote")
        assert remote.get("/api/ai", headers={"Authorization": f"Bearer {tok}"}).status_code == 200   # iPhone may view/choose
        r = remote.put("/api/ai/options", json={"custom_ai_base_url": "http://evil"}, headers={"Authorization": f"Bearer {tok}"})
        assert r.status_code == 403 and kv.get("custom_ai_base_url", "") != "http://evil"


def test_gemini_style_bad_key_400_is_reported_as_key_problem():
    exc = type("BadRequestError", (Exception,), {"status_code": 400})(
        "Error code: 400 - [{'error': {'message': 'API key not valid. Please pass a valid API key.', 'status': 'INVALID_ARGUMENT'}}]")
    assert providers.classify(exc, "Google Gemini", "gemini-2.5-flash").kind == "auth"


def test_system_prompt_is_cache_friendly():
    a, b = engine.system_prompt("hello"), engine.system_prompt("debug my python code")
    static_a, sep, _ = a.partition(providers.LIVE_MARKER)
    assert sep and static_a == b.partition(providers.LIVE_MARKER)[0]      # identical prefix on every request
    assert "Current local time" not in static_a                          # the clock is in the live part


def test_cloud_tool_list_capped_at_128_and_relevant_tools_kept():
    import agents, modules  # noqa: F401
    from core.intelligence.engine import MAX_CLOUD_TOOLS, cap_tools
    from core.orchestration.registry import registry
    all_tools = [t.openai_schema() for t in registry.tools.values()]
    assert len(all_tools) > MAX_CLOUD_TOOLS                  # the situation that broke chat live
    out = cap_tools(all_tools, "send an email with gmail and check my calendar")
    names = [t["function"]["name"] for t in out]
    assert len(out) == MAX_CLOUD_TOOLS and {"gmail_send", "google_calendar_list", "remember", "system_status"} <= set(names)
    order = [t["function"]["name"] for t in all_tools]
    assert names == sorted(names, key=order.index)           # registry order kept (prompt-cache friendly)
    assert cap_tools(all_tools[:50], "x") == all_tools[:50]
