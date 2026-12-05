"""Auto model routing: opt-in, per-task choice among configured providers, reason shown, no flip-flopping mid-task,
fallback only on Auto (a hand-picked model never changes)."""
import pytest
from fastapi.testclient import TestClient

from backend.services import kv
from core.intelligence import engine, providers, router
from security.auth import Principal
from tests.test_providers import Scripted

OWNER = Principal(username="owner", client="desktop")


class Listed(Scripted):
    def __init__(self, pid, models):
        super().__init__(pid, [])
        self.models = models

    def list_models(self, refresh=False):
        return self.models


@pytest.fixture
def auto(monkeypatch):
    fast = Listed("openai", ["gpt-4.1-mini", "gpt-5.5-2026-04-23", "gpt-4.1"])
    strong = Listed("anthropic", ["claude-opus-5-5", "claude-haiku-4-5"])
    monkeypatch.setitem(providers.PROVIDERS, "openai", fast)
    monkeypatch.setitem(providers.PROVIDERS, "anthropic", strong)
    gem = Listed("gemini", [])
    monkeypatch.setattr(gem, "configured", lambda: (False, "no key"))
    monkeypatch.setitem(providers.PROVIDERS, "gemini", gem)
    for k in ("ai_models", "ai_conversation_models", "agent_models", "ai_auto_state"):
        kv.set(k, {})
    kv.set("ai_provider", "auto")
    yield fast, strong
    kv.set("ai_provider", "openai")
    for k in ("ai_models", "ai_conversation_models", "agent_models", "ai_auto_state"):
        kv.set(k, {})


def test_classify():
    assert router.classify("hi jarvis, what time is it?") == "quick"
    assert router.classify("why does my python script crash with a KeyError?") == "code"
    assert router.classify("Traceback (most recent call last):\n  File x") == "code"
    assert router.classify("plan my week and compare the pros and cons of two gyms") == "reasoning"
    assert router.classify("summarize this article for me") == "research"


def test_candidates_use_only_configured_and_listed_models(auto):
    assert router.candidates("code") == [("anthropic", "claude-opus-5-5"), ("openai", "gpt-5.5-2026-04-23"), ("openai", "gpt-4.1")]
    assert router.candidates("quick")[0] == ("openai", "gpt-4.1-mini")
    assert all(p != "gemini" for p, _ in router.candidates("research"))       # no key → never chosen


def test_auto_routes_and_shows_reason(auto):
    fast, strong = auto
    cid = engine.new_conversation("desktop", "auto")
    fast.replies = [providers.Round("Hello!", [])]
    r1 = engine.chat("hello", OWNER, cid)
    assert r1["model"] == "openai:gpt-4.1-mini" and "quick request" in r1["route"]
    strong.replies = [providers.Round("Fixed it.", [])]
    r2 = engine.chat("debug this python function for me", OWNER, cid)
    assert r2["model"] == "anthropic:claude-opus-5-5" and "coding task" in r2["route"] and "switched" in r2["route"]
    assert "chosen automatically" in strong.seen[0]["messages"][0]["content"]
    sent = [m["content"] for m in strong.seen[0]["messages"] if m["role"] == "user"]
    assert "hello" in sent                                                     # context survives the switch
    strong.replies = [providers.Round("Sure.", [])]
    r3 = engine.chat("ok thanks, and rename it", OWNER, cid)                 # follow-up: keep the coding model
    assert r3["model"] == "anthropic:claude-opus-5-5" and "kept" in r3["route"]
    row = engine.db.one("SELECT route FROM messages WHERE id=?", (r3["message"]["id"],))
    assert "kept" in row["route"]


def test_auto_moves_to_next_model_when_one_fails(auto):
    fast, strong = auto
    cid = engine.new_conversation("desktop", "auto-fail")
    strong.replies = [providers.ProviderError("Claude is overloaded", "rate_limit")]
    fast.replies = [providers.Round("Here is the fix.", [])]
    out = engine.chat("fix this bug in my code", OWNER, cid)
    assert out["reply"] == "Here is the fix." and out["model"] == "openai:gpt-5.5-2026-04-23"
    assert "failed (rate_limit)" in out["route"] and "next model" in out["route"]


def test_hand_picked_model_still_never_falls_back(auto):
    fast, strong = auto
    cid = engine.new_conversation("desktop", "manual")
    kv.set("ai_conversation_models", {str(cid): "anthropic:claude-opus-5-5"})
    strong.replies = [providers.ProviderError("Claude is overloaded", "rate_limit")]
    out = engine.chat("fix this bug in my code", OWNER, cid)
    assert "I have not switched to another model" in out["reply"] and not fast.seen


def test_agents_and_background_on_auto(auto):
    assert providers.agent_selection("developer") == ("anthropic", "claude-opus-5-5")
    assert providers.default_selection() == ("openai", "gpt-4.1-mini")


def test_api_auto(auto):
    from backend.api.app import app
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        from core.config import settings
        h = {"Authorization": f"Bearer {settings.desktop_token}"}
        assert c.get("/api/ai", headers=h).json()["default"]["provider"] == "auto"
        plan = c.get("/api/ai/auto", headers=h).json()
        assert plan["code"]["candidates"][0] == "anthropic:claude-opus-5-5"
        cid = engine.new_conversation("desktop", "api")
        assert c.put(f"/api/ai/conversation/{cid}", json={"provider": "openai", "model": "gpt-4.1"}, headers=h).json()["model"] == "openai:gpt-4.1"
        assert c.put(f"/api/ai/conversation/{cid}", json={"provider": "auto"}, headers=h).json()["model"] == "auto"
        assert c.put("/api/ai/default", json={"provider": "openai", "model": "gpt-4.1-mini"}, headers=h).json()["default"]["provider"] == "openai"


def test_reasoning_effort_never_sent_with_tools(monkeypatch):
    sent = []

    class FakeCompletions:
        def create(self, **kw):
            sent.append(kw)
            from types import SimpleNamespace as NS
            msg = NS(content="ok", tool_calls=None)
            return NS(choices=[NS(message=msg, finish_reason="stop")], usage=None)
    prov = providers.OpenAIProvider()
    monkeypatch.setattr(prov, "require", lambda: None)
    from types import SimpleNamespace as NS
    monkeypatch.setattr(prov, "client", lambda: NS(chat=NS(completions=FakeCompletions())))
    monkeypatch.setattr(engine, "record_usage", lambda *a, **k: None)
    prov.round("gpt-5.5", [{"role": "user", "content": "x"}], [{"type": "function", "function": {"name": "t"}}])
    prov.round("gpt-5.5", [{"role": "user", "content": "x"}], [])
    assert "reasoning_effort" not in sent[0] and sent[1]["reasoning_effort"] == "low"
