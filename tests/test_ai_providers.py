"""AI Provider & API Key Manager: secure storage, real connection tests, provider switching, fallback, agent configuration."""
import json
import pathlib

import pytest
from fastapi.testclient import TestClient

from backend.api.app import app
from backend.services import kv
from core import credentials
from core.config import settings
from core.intelligence import providers as pv
from database.db import db
from security.secrets import SecretStore

H = {"Authorization": f"Bearer {settings.desktop_token}"}
KEY = "sk-test-ABCDEFGHIJKLMNOP1234"
KEY2 = "sk-test-ZZZZZZZZZZZZZZZZ9876"


@pytest.fixture
def c():
    with TestClient(app, client=("127.0.0.1", 5000)) as cl:
        yield cl
    for pid in list(credentials.BUILTIN_KEYS):
        credentials.remove_key(pid)
    for cp in credentials.custom_providers():
        credentials.remove_key(cp["id"])
    kv.set("custom_providers", []); kv.set("ai_fallback", ""); kv.set("provider_tests", {}); pv.load_user_providers()


def test_all_requested_providers_exist():
    assert {"openai", "anthropic", "gemini", "openrouter", "deepseek", "groq", "mistral", "custom"} <= set(pv.PROVIDERS)


def test_save_update_remove_key_and_never_return_it(c):
    r = c.put("/api/ai/providers/groq/key", json={"key": KEY}, headers=H)
    assert r.status_code == 200 and r.json()["key_set"] and r.json()["key_hint"] == "••••" + KEY[-4:]
    assert KEY not in r.text
    assert c.put("/api/ai/providers/groq/key", json={"key": KEY2}, headers=H).json()["key_hint"].endswith(KEY2[-4:])   # update
    dash = c.get("/api/ai/providers", headers=H)
    groq = next(p for p in dash.json()["providers"] if p["id"] == "groq")
    assert groq["key_set"] and groq["configured"] and KEY2 not in dash.text and KEY not in dash.text
    assert KEY2 not in c.get("/api/settings", headers=H).text and KEY2 not in c.get("/api/ai", headers=H).text
    d = c.delete("/api/ai/providers/groq/key", headers=H).json()
    assert d["key_set"] is False and d["key_hint"] is None
    assert not next(p for p in c.get("/api/ai/providers", headers=H).json()["providers"] if p["id"] == "groq")["configured"]


def test_key_is_encrypted_at_rest_and_survives_restart(c):
    c.put("/api/ai/providers/mistral/key", json={"key": KEY}, headers=H)
    raw = db.one("SELECT value FROM secrets WHERE key='mistral_api_key'")["value"]
    assert KEY.encode() not in (raw if isinstance(raw, bytes) else str(raw).encode())               # ciphertext, not the key
    assert SecretStore().get("mistral_api_key") == KEY                                              # a fresh store instance (= restart) reads it back
    assert credentials.has_key("mistral") and pv.PROVIDERS["mistral"].key() == KEY
    for f in pathlib.Path(settings.data_dir).rglob("*.log"):
        assert KEY not in f.read_text(errors="ignore")


@pytest.mark.parametrize("bad", ["", "   ", "has space inside", "line\nbreak", "short", "x" * 500])
def test_invalid_keys_rejected(c, bad):
    assert c.put("/api/ai/providers/openai/key", json={"key": bad}, headers=H).status_code == 400


def test_remote_clients_cannot_manage_keys():
    with TestClient(app, client=("100.64.0.9", 5000)) as r:
        assert r.put("/api/ai/providers/openai/key", json={"key": KEY}, headers=H).status_code in (401, 403)
        assert r.delete("/api/ai/providers/openai/key", headers=H).status_code in (401, 403)
        assert r.post("/api/ai/providers/custom", json={"name": "x", "base_url": "https://a.b"}, headers=H).status_code in (401, 403)
        assert r.put("/api/ai/providers/fallback", json={"provider": "openai"}, headers=H).status_code in (401, 403)


# ------------------------------------------------------------------ connection test
class _Auth(Exception):
    status_code = 401
    body = {"error": {"message": f"Incorrect API key provided: {KEY}"}}


def test_connection_test_requires_a_key_and_never_fakes_success(c):
    r = c.post("/api/ai/providers/deepseek/test", json={}, headers=H).json()
    assert r["ok"] is False and r["kind"] == "not_configured"


def test_connection_test_reports_invalid_key_without_leaking_it(c, monkeypatch):
    c.put("/api/ai/providers/openrouter/key", json={"key": KEY}, headers=H)
    monkeypatch.setattr(pv.PROVIDERS["openrouter"], "_discover", lambda: (_ for _ in ()).throw(_Auth("401")))
    r = c.post("/api/ai/providers/openrouter/test", json={}, headers=H)
    j = r.json()
    assert j["ok"] is False and j["kind"] == "auth" and "rejected the API key" in j["detail"] and KEY not in r.text
    saved = c.get("/api/ai/providers", headers=H).json()["providers"]
    t = next(p for p in saved if p["id"] == "openrouter")["last_test"]
    assert t["ok"] is False and t["at"] > 0 and KEY not in json.dumps(t)


def test_connection_test_success_only_when_provider_lists_models(c, monkeypatch):
    c.put("/api/ai/providers/groq/key", json={"key": KEY}, headers=H)
    monkeypatch.setattr(pv.PROVIDERS["groq"], "_discover", lambda: ["llama-a", "llama-b"])
    j = c.post("/api/ai/providers/groq/test", json={"model": "llama-a"}, headers=H).json()
    assert j["ok"] and j["models"] == 2 and j["model_available"] is True
    j2 = c.post("/api/ai/providers/groq/test", json={"model": "not-a-model"}, headers=H).json()
    assert j2["ok"] and j2["model_available"] is False and "NOT in that list" in j2["detail"]       # model access is checked, not assumed
    assert next(p for p in c.get("/api/ai/providers", headers=H).json()["providers"] if p["id"] == "groq")["last_test"]["ok"] is True


def test_changing_a_key_clears_the_old_test_result(c, monkeypatch):
    c.put("/api/ai/providers/groq/key", json={"key": KEY}, headers=H)
    monkeypatch.setattr(pv.PROVIDERS["groq"], "_discover", lambda: ["m"])
    c.post("/api/ai/providers/groq/test", json={}, headers=H)
    c.put("/api/ai/providers/groq/key", json={"key": KEY2}, headers=H)
    assert next(p for p in c.get("/api/ai/providers", headers=H).json()["providers"] if p["id"] == "groq")["last_test"] is None


def test_redaction_scrubs_every_saved_key_even_unprefixed_ones(c):
    c.put("/api/ai/providers/mistral/key", json={"key": "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6"}, headers=H)       # Mistral keys have no prefix
    assert "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6" not in pv.redact("failure: key A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6 rejected")


# ------------------------------------------------------------------ user-added providers
def test_add_custom_provider_with_its_own_key_and_remove_it(c):
    r = c.post("/api/ai/providers/custom", json={"name": "My Lab", "base_url": "https://llm.example.org/v1", "key": KEY}, headers=H)
    assert r.status_code == 200 and KEY not in r.text
    mine = next(p for p in r.json()["providers"] if p["name"] == "My Lab")
    assert mine["kind"] == "custom" and mine["key_set"] and mine["id"] == "custom-my-lab" and "custom-my-lab" in pv.PROVIDERS
    assert pv.PROVIDERS["custom-my-lab"].key() == KEY
    kv.set("agent_models", {"developer": "custom-my-lab:some-model"}); kv.set("ai_fallback", "custom-my-lab:some-model")
    after = c.delete("/api/ai/providers/custom/custom-my-lab", headers=H).json()
    assert "custom-my-lab" not in pv.PROVIDERS and not any(p["id"] == "custom-my-lab" for p in after["providers"])
    assert not credentials.has_key("custom-my-lab") and SecretStore().get("provider_key.custom-my-lab") == ""   # the key was deleted, not orphaned
    assert kv.get("agent_models") == {} and kv.get("ai_fallback") == ""                              # nothing points at the deleted provider


@pytest.mark.parametrize("name,url,code", [("A", "https://a.b", 400), ("Good Name", "ftp://x.y", 400), ("Good Name", "http://api.example.com/v1", 400),
                                           ("OpenAI", "https://x.y", 409), ("Local LLM", "http://localhost:8000/v1", 200), ("Lan LLM", "http://192.168.1.5:8000", 200)])
def test_custom_provider_validation(c, name, url, code):
    assert c.post("/api/ai/providers/custom", json={"name": name, "base_url": url}, headers=H).status_code == code


# ------------------------------------------------------------------ primary / fallback / agents
def test_provider_switching_and_per_agent_models(c):
    c.put("/api/ai/providers/groq/key", json={"key": KEY}, headers=H)
    assert c.put("/api/ai/default", json={"provider": "groq", "model": "llama-x"}, headers=H).status_code == 200
    assert pv.default_selection() == ("groq", "llama-x")
    assert next(p for p in c.get("/api/ai/providers", headers=H).json()["providers"] if p["id"] == "groq")["is_primary"]
    assert c.put("/api/ai/agent", json={"agent": "developer", "provider": "groq", "model": "llama-code"}, headers=H).status_code == 200
    assert pv.agent_selection("developer") == ("groq", "llama-code")
    c.put("/api/ai/default", json={"provider": "openai", "model": ""}, headers=H)


def test_fallback_validation(c):
    assert c.put("/api/ai/providers/fallback", json={"provider": "deepseek", "model": "m"}, headers=H).status_code == 409        # no key yet
    c.put("/api/ai/providers/deepseek/key", json={"key": KEY}, headers=H)
    assert c.put("/api/ai/providers/fallback", json={"provider": "deepseek"}, headers=H).status_code == 400                      # needs a model
    r = c.put("/api/ai/providers/fallback", json={"provider": "deepseek", "model": "deepseek-chat"}, headers=H).json()
    assert r["fallback"] == {"provider": "deepseek", "model": "deepseek-chat"}
    assert pv.fallback_selection() == ("deepseek", "deepseek-chat")
    assert c.put("/api/ai/providers/fallback", json={}, headers=H).json()["fallback"] is None


def test_engine_uses_the_fallback_when_the_chosen_model_fails_and_says_so(c, monkeypatch):
    from core.intelligence import engine
    from security.auth import Principal
    c.put("/api/ai/providers/deepseek/key", json={"key": KEY}, headers=H)
    kv.set("ai_provider", "openai"); kv.set("ai_fallback", "deepseek:deepseek-chat")
    prim, fb = pv.PROVIDERS["openai"], pv.PROVIDERS["deepseek"]
    monkeypatch.setattr(prim, "configured", lambda: (True, "ok"))
    monkeypatch.setattr(prim, "round", lambda *a, **k: (_ for _ in ()).throw(pv.ProviderError("OpenAI is rate-limiting requests", "rate_limit")))
    monkeypatch.setattr(fb, "round", lambda *a, **k: pv.Round("answered by the fallback", []))
    cid = engine.new_conversation("desktop")
    out = engine.chat("hello", Principal("owner", "desktop"), cid)
    assert "answered by the fallback" in json.dumps(out)
    assert fb.key() == KEY                                  # the fallback used its own central key
    kv.set("ai_fallback", "")


def test_a_hand_picked_model_is_not_replaced_without_a_fallback(c, monkeypatch):
    from core.intelligence import engine
    from security.auth import Principal
    kv.set("ai_provider", "openai"); kv.set("ai_fallback", "")
    prim = pv.PROVIDERS["openai"]
    monkeypatch.setattr(prim, "configured", lambda: (True, "ok"))
    calls = []
    monkeypatch.setattr(prim, "round", lambda *a, **k: calls.append(1) or (_ for _ in ()).throw(pv.ProviderError("rate limit", "rate_limit")))
    cid = engine.new_conversation("desktop")
    out = engine.chat("hello", Principal("owner", "desktop"), cid)
    assert calls and "rate limit" in json.dumps(out).lower()


# ------------------------------------------------------------------ agents never see credentials
def test_no_agent_tool_can_read_or_set_provider_keys():
    from core.orchestration.registry import registry
    assert not any(("key" in n and ("provider" in n or "api" in n)) or "secret" in n or "credential" in n for n in registry.tools)
    src = "".join(p.read_text() for p in pathlib.Path("agents").glob("*.py"))
    import re
    assert not re.search(r"secret_store|import credentials|from core\.credentials|credentials\.[a-z_]+\(|provider_key|PROVIDER_KEY", src)
