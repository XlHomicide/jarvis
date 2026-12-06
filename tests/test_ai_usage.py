"""AI Model Manager usage & cost: prices, cached-token discount, unknown prices, overrides, budget warnings, routes, tool."""
import time

import pytest
from fastapi.testclient import TestClient

from core import ai_usage
from core.config import settings
from core.orchestration.registry import registry
from database.db import db
from security.auth import Principal


@pytest.fixture(autouse=True)
def clean():
    from backend.services import kv
    db.execute("DELETE FROM api_usage")
    kv.set("ai_price_overrides", {})
    kv.set("ai_budget", {})
    yield


def add(provider, model, p, c, k=0, purpose="chat", ago=0):
    db.insert("api_usage", provider=provider, model=model, prompt_tokens=p, completion_tokens=c, cached_tokens=k,
              purpose=purpose, created_at=time.time() - ago)


def test_cost_uses_cached_rate_and_never_guesses():
    # gpt-4.1-mini: $0.40 in, $0.10 cached, $1.60 out per 1M
    assert ai_usage.cost("openai", "gpt-4.1-mini", 1_000_000, 1_000_000, 500_000) == pytest.approx(0.2 + 0.05 + 1.6)
    assert ai_usage.cost("anthropic", "claude-opus-5-5", 1_000_000, 0) == pytest.approx(4.0)
    assert ai_usage.cost("openai", "gpt-4.1-2025-04-14", 1_000_000, 0) == pytest.approx(2.0)     # dated snapshot
    assert ai_usage.cost("openai", "gpt-5.6", 1000, 1000) is None                               # unknown ≠ free, ≠ gpt-5
    assert ai_usage.cost("ollama", "llama3.2", 10**6, 10**6) == 0.0                             # local


def test_summary_groups_and_flags_unpriced():
    add("openai", "gpt-4.1-mini", 1_000_000, 100_000, 0, "chat")
    add("openai", "gpt-4.1", 500_000, 50_000, 0, "factory-agent")
    add("openai", "gpt-9-experimental", 1000, 1000, 0, "chat")
    add("openai", "gpt-4.1-mini", 1_000_000, 0, 0, "chat", ago=40 * 86400)                    # outside 30 days
    s = ai_usage.summary(30)
    assert s["totals"]["calls"] == 3 and s["totals"]["unpriced_calls"] == 1
    assert s["totals"]["cost"] == pytest.approx(0.4 + 0.16 + 1.0 + 0.4, abs=1e-3)
    feats = {f["feature"]: f for f in s["by_feature"]}
    assert feats["Chat & voice"]["unpriced_calls"] == 1 and "Self-development" in feats
    m = {r["model"]: r for r in s["by_model"]}
    assert m["gpt-9-experimental"]["price_source"] == "unknown" and m["gpt-4.1"]["price"] == [2.0, 0.5, 8.0]


def test_price_override():
    add("openai", "gpt-9-experimental", 1_000_000, 0)
    ai_usage.set_price("gpt-9-experimental", 3.0, 0.3, 12.0)
    s = ai_usage.summary(30)
    assert s["totals"]["cost"] == pytest.approx(3.0) and s["by_model"][0]["price_source"] == "yours"
    ai_usage.set_price("gpt-9-experimental", None)
    assert ai_usage.summary(30)["totals"]["unpriced_calls"] == 1
    with pytest.raises(ValueError):
        ai_usage.set_price("bad model; drop", 1)
    with pytest.raises(ValueError):
        ai_usage.set_price("gpt-x", -1)


def test_budget_warns_once_per_level(monkeypatch):
    sent = []
    import backend.services.notifications as n
    monkeypatch.setattr(n, "notify", lambda title, body="", **k: sent.append((title, k.get("level"))))
    ai_usage.set_budget(1.0)
    add("openai", "gpt-4.1", 400_000, 0)            # $0.80 → 80 %
    assert ai_usage.check_budget(force=True) == "80"
    assert ai_usage.check_budget(force=True) is None                       # not again
    add("openai", "gpt-4.1", 200_000, 0)            # $1.20 → 100 %
    assert ai_usage.check_budget(force=True) == "100"
    assert ai_usage.check_budget(force=True) is None
    assert [t for t, _ in sent] == ["AI budget 80% used", "AI budget reached"]
    with pytest.raises(ValueError):
        ai_usage.set_budget(-5)
    assert ai_usage.set_budget(None)["monthly_usd"] is None


def test_routes_and_tool():
    from backend.api.app import app
    desk = TestClient(app, client=("127.0.0.1", 5000), headers={"Authorization": f"Bearer {settings.desktop_token}"})
    add("openai", "gpt-4.1-mini", 1_000_000, 0)
    r = desk.get("/api/ai/usage?days=7").json()
    assert r["days"] == 7 and r["totals"]["cost"] == pytest.approx(0.4)
    assert desk.put("/api/ai/budget", json={"monthly_usd": 20}).json()["monthly_usd"] == 20
    assert desk.put("/api/ai/prices", json={"model": "gpt-4.1-mini", "input": 1}).status_code == 200
    res = registry.execute("ai_usage_report", {"days": 30}, Principal(username="owner", client="remote"))
    assert res["ok"] and res["result"]["totals"]["cost"] == pytest.approx(1.0) and res["result"]["budget_usd"] == 20


def test_price_change_is_desktop_only():
    from backend.api.app import app
    from security import auth
    if not db.one("SELECT 1 FROM users WHERE username='costowner'"):
        auth.create_user("costowner", "cost-password-123")
    phone = TestClient(app, client=("100.64.0.9", 5000), headers={"Authorization": f"Bearer {auth.issue_token('costowner', 'owner', 'remote')}"})
    assert phone.put("/api/ai/prices", json={"model": "gpt-4.1", "input": 0}).status_code == 403
    assert phone.get("/api/ai/usage").status_code == 200
