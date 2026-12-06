"""Serious Mode: activation / deactivation (voice-text commands, API, tool), model selection, reasoning effort, longer
sessions, independent review, specialist collaboration, the hard spending limit, build missions (a real sandboxed
run end to end with scripted models) and persistence across restarts."""
import json
import shutil
import types

import pytest
from fastapi.testclient import TestClient

from core import ai_usage, serious_builds, serious_mode, serious_team
from core.config import settings
from core.intelligence import engine, providers, router, serious_commands
from core.orchestration.registry import registry
from database.db import db
from security.auth import Principal

DESK = Principal(username="owner", client="desktop")
PHONE = Principal(username="owner", client="remote")
CANDS = {"code": [("anthropic", "claude-opus-5-5"), ("openai", "gpt-5.5")],
         "reasoning": [("anthropic", "claude-opus-5-5"), ("openai", "gpt-5.5")],
         "research": [("anthropic", "claude-sonnet-5-5"), ("openai", "gpt-4.1")],
         "quick": [("openai", "gpt-4.1-mini")]}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    from backend.services import kv
    kv.set("serious_mode", {})
    kv.set("serious_settings", {})
    kv.set("ai_budget", {})
    kv.set("ai_provider", "openai")
    ai_usage._month_cache[:] = [0.0, 0.0]
    db.execute("DELETE FROM api_usage")
    db.execute("DELETE FROM serious_missions")
    monkeypatch.setattr(router, "candidates", lambda task: list(CANDS.get(task, [])))
    yield
    kv.set("serious_mode", {})


class FakeProv:
    """A provider whose replies come from a script(purpose, system, user) -> str; records every call."""
    def __init__(self, pid, script):
        self.id, self.name, self.script, self.calls = pid, pid.title(), script, []
        self.streams_tools = True

    def configured(self):
        return True, "ready"

    def require(self):
        pass

    def list_models(self, refresh=False):
        return []

    def round(self, model, messages, tools, on_text=None, on_tools=None, native=None, max_tokens=None, purpose="chat"):
        providers.spend_guard(self.id, model, messages, tools, max_tokens)
        sys_ = next((m["content"] for m in messages if m["role"] == "system"), "")
        user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        self.calls.append({"model": model, "purpose": purpose, "system": sys_, "user": user, "max_tokens": max_tokens})
        text = self.script(purpose, sys_, user)
        engine.record_usage(types.SimpleNamespace(input_tokens=1000, output_tokens=500), model, purpose, self.id)
        if on_text:
            on_text(text)
        return providers.Round(text, [])


def use_fakes(monkeypatch, script):
    from evolution import development
    fakes = {p: FakeProv(p, script) for p in ("anthropic", "openai")}
    monkeypatch.setattr(providers, "get", lambda pid: fakes[pid])
    # the OpenAI JSON path normally calls the SDK directly – route it through the fake too
    monkeypatch.setattr(development, "call_json", lambda pid, model, prompt, system, purpose, max_tokens=16000: development._parse_json(
        fakes[pid].round(model, [{"role": "system", "content": system}, {"role": "user", "content": prompt}], [],
                         max_tokens=max_tokens, purpose=purpose).content))
    return fakes


# ------------------------------------------------------------------ commands
@pytest.mark.parametrize("text,want", [
    ("JARVIS, Serious Mode.", ("on", "")),
    ("Jarvis Sirius Mode.", ("on", "")),                       # how local Whisper actually heard it
    ("Sirius mode off", ("off", "")),
    ("Enter Serious Mode", ("on", "")),
    ("serious mode on", ("on", "")),
    ("JARVIS, Serious Mode. Build us a complete application tonight.", ("on", "Build us a complete application tonight")),
    ("Serious Mode off", ("off", "")),
    ("Normal Mode", ("off", "")),
    ("JARVIS, switch back to normal mode please", ("off", "")),
    ("exit serious mode", ("off", "")),
    ("Serious Mode status", ("status", "")),
    ("is serious mode on?", ("status", "")),
    ("Serious Mode settings", ("settings", "")),
    ("what is serious mode?", None),
    ("serious mode is a great idea for the weekend", None),
    ("I'm in a serious mood", None),
])
def test_command_parsing(text, want):
    assert serious_commands.parse(text) == want


def test_voice_activation_confirms_and_never_calls_the_ai(monkeypatch):
    monkeypatch.setattr(engine, "_run_loop", lambda *a, **k: pytest.fail("the AI must not be called"))
    spoken = []
    speech = types.SimpleNamespace(feed=spoken.append, finish=lambda: None, cid=None, fed=False)
    cid = engine.new_conversation("desktop", "serious")
    r = engine.chat("JARVIS, Serious Mode.", DESK, cid, voice=True, speech=speech)
    assert r["reply"].startswith(serious_mode.CONFIRM) and r["model"] == "jarvis:serious"
    assert spoken and spoken[0].startswith("Serious Mode activated. Maximum intelligence and quality configuration enabled.")
    assert serious_mode.state()["on"] and serious_mode.active()
    r = engine.chat("Normal Mode", DESK, cid)
    assert r["reply"].startswith(serious_mode.OFF_TEXT) and not serious_mode.active()


def test_confirmation_is_honest_about_limits(monkeypatch):
    monkeypatch.setattr(serious_mode, "capabilities", lambda: {"limits": ["Anthropic not configured"], "any_cloud": True,
                                                                "tasks": {}, "media": {}, "providers": {}})
    msg = serious_mode.confirmation()
    assert msg.startswith(serious_mode.CONFIRM) and "Limits: Anthropic not configured" in msg
    monkeypatch.setattr(serious_mode, "capabilities", lambda: {"limits": [], "any_cloud": False, "tasks": {}, "media": {}, "providers": {}})
    assert "can't actually reach a strong model" in serious_mode.confirmation()


def test_combined_request_activates_then_runs_the_rest(monkeypatch):
    seen = {}

    def fake_loop(cid, text, principal, source, actions, voice, speech, info):
        seen["text"], seen["serious"] = text, serious_mode.active()
        info["used"], info["route"] = "anthropic:claude-opus-5-5", "Serious Mode: coding task"
        return "Starting the build."
    monkeypatch.setattr(engine, "_run_loop", fake_loop)
    monkeypatch.setattr(serious_mode, "should_review", lambda *a: False)
    cid = engine.new_conversation("desktop", "serious2")
    r = engine.chat("JARVIS, Serious Mode. Build us a complete application tonight.", DESK, cid)
    assert seen == {"text": "Build us a complete application tonight", "serious": True}
    assert r["reply"].startswith(serious_mode.CONFIRM) and r["reply"].endswith("Starting the build.")


# ------------------------------------------------------------------ model selection and reasoning
def test_strongest_model_selection(monkeypatch):
    from backend.services import kv
    kv.set("ai_provider", "auto")
    r = router.route(None, "hello there")
    assert r.task == "quick" and (r.pid, r.model) == ("openai", "gpt-4.1-mini")          # Normal Mode: fast model
    serious_mode.activate()
    r = router.route(None, "hello there")
    assert r.task == "reasoning" and (r.pid, r.model) == ("anthropic", "claude-opus-5-5")
    assert r.reason.startswith("Serious Mode") and "effort max" in r.reason
    assert router.route(None, "fix this python traceback").task == "code"
    assert router.route(None, "summarise this research paper in depth").task == "reasoning"   # not the weaker long-context tier
    # a hand-picked conversation model and agent models give way to the strongest one while Serious Mode is on
    kv.set("ai_provider", "openai")
    kv.set("ai_conversation_models", {"77": "openai:gpt-4.1-mini"})
    assert providers.selection(77) == ("auto", "")
    assert providers.agent_selection("background") == ("anthropic", "claude-opus-5-5")
    from evolution.development import dev_selection
    assert dev_selection() == ("anthropic", "claude-opus-5-5")
    serious_mode.deactivate()
    assert providers.selection(77) == ("openai", "gpt-4.1-mini")                        # Normal Mode restored
    kv.set("ai_conversation_models", {})


def test_reasoning_effort_and_session_limits():
    from backend.services import kv
    kv.set("ai_effort", "low")
    assert serious_mode.effort("openai", "gpt-5.5") == "low" and serious_mode.tool_rounds() == 8
    serious_mode.activate()
    assert serious_mode.effort("openai", "gpt-5.5") == "high"
    assert serious_mode.effort("anthropic", "claude-opus-5-5") == "max"
    assert serious_mode.effort("anthropic", "claude-opus-4-8") == "high"                 # older models top out at high
    assert serious_mode.tool_rounds() == 40 and serious_mode.output_tokens(16000) == 32000


def test_openai_request_really_carries_high_effort(monkeypatch):
    sent = []
    prov = providers.PROVIDERS["openai"]

    class Comp:
        def create(self, **kw):
            sent.append(kw)
            msg = types.SimpleNamespace(content="ok", tool_calls=None)
            return types.SimpleNamespace(usage=None, choices=[types.SimpleNamespace(message=msg, finish_reason="stop")])
    monkeypatch.setattr(prov, "client", lambda: types.SimpleNamespace(chat=types.SimpleNamespace(completions=Comp())))
    monkeypatch.setattr(prov, "require", lambda: None)
    monkeypatch.setattr(prov, "configured", lambda: (True, "ready"))
    serious_mode.activate()
    prov.round("gpt-5.5", [{"role": "user", "content": "hi"}], [])
    tool = {"type": "function", "function": {"name": "x", "description": "", "parameters": {"type": "object", "properties": {}}}}
    prov.round("gpt-5.5", [{"role": "user", "content": "hi"}], [tool])
    assert sent[0]["reasoning_effort"] == "high"
    assert "reasoning_effort" not in sent[1]          # the API rejects tools + reasoning_effort – reported as a limit instead
    assert any("default reasoning effort" in l for l in serious_mode.capabilities()["limits"])


def test_forced_configuration_survives_normal_mode():
    assert not serious_mode.active()
    with serious_mode.forced():
        assert serious_mode.active()
    assert not serious_mode.active()


# ------------------------------------------------------------------ independent review
def test_review_corrects_an_important_answer(monkeypatch):
    def script(purpose, system, user):
        if purpose == "serious-review":
            return json.dumps({"verdict": "issues", "issues": ["The complexity is O(n log n), not O(n)."]})
        if purpose == "serious-revise":
            return "Corrected: the complexity is O(n log n)."
        return "x"
    fakes = use_fakes(monkeypatch, script)

    def fake_loop(cid, text, principal, source, actions, voice, speech, info):
        info["used"], info["route"] = "anthropic:claude-opus-5-5", "Serious Mode: planning / reasoning task"
        return "Merge sort is O(n). " * 20
    monkeypatch.setattr(engine, "_run_loop", fake_loop)
    serious_mode.activate()
    cid = engine.new_conversation("desktop", "review")
    r = engine.chat("What is the complexity of merge sort and why?", DESK, cid)
    assert r["review"]["verdict"] == "issues" and r["review"]["reviewer"] == "openai:gpt-5.5"     # a different model
    assert "Corrected: the complexity is O(n log n)." in r["reply"] and "Independent review by openai:gpt-5.5" in r["reply"]
    assert [c["purpose"] for c in fakes["openai"].calls] == ["serious-review"]
    assert [c["purpose"] for c in fakes["anthropic"].calls] == ["serious-revise"]
    serious_mode.deactivate()
    assert not serious_mode.should_review("x" * 500, "Serious Mode: x", [])


# ------------------------------------------------------------------ specialist team
def test_team_roles_challenge_and_synthesis(monkeypatch):
    fakes = use_fakes(monkeypatch, lambda purpose, system, user: f"[{purpose}] " + ("Work so far" in user and "seen" or "first"))
    team = serious_team.assignments(["planner", "architect", "security", "qa", "reviewer"])
    assert team["planner"] == "anthropic:claude-opus-5-5"
    assert team["security"].startswith("openai:") and team["reviewer"].startswith("openai:")      # critics: another provider
    r = serious_team.collaborate("Design a backup system", roles=["planner", "architect", "security", "reviewer"])
    assert [c["role"] for c in r["contributions"]] == ["planner", "architect", "security", "reviewer"]
    assert r["contributions"][0]["text"].endswith("first") and r["contributions"][2]["text"].endswith("seen")
    assert r["final"].startswith("[team:synthesis]")
    assert any("CHALLENGE" in c["system"] for c in fakes["openai"].calls)


# ------------------------------------------------------------------ spending
def test_hard_limit_is_never_exceeded(monkeypatch):
    fakes = use_fakes(monkeypatch, lambda *a: "ok")
    ai_usage.set_hard_limit(1.0)
    db.insert("api_usage", provider="anthropic", model="claude-opus-5-5", prompt_tokens=240_000, completion_tokens=0,
              purpose="chat", created_at=__import__("time").time())          # $0.96 spent
    with pytest.raises(providers.ProviderError) as e:
        fakes["anthropic"].round("claude-opus-5-5", [{"role": "user", "content": "hi"}], [], max_tokens=4000)
    assert e.value.kind == "budget" and "hard limit" in str(e.value)
    assert fakes["anthropic"].calls == []                                        # refused before any request
    ai_usage.guard("ollama", "llama3", 10**6, 10**6)                             # local models are never blocked
    with pytest.raises(ValueError):
        ai_usage.set_hard_limit(-1)
    ai_usage.set_hard_limit(None)
    fakes["anthropic"].round("claude-opus-5-5", [{"role": "user", "content": "hi"}], [], max_tokens=4000)


def test_mission_budget_scope():
    tok = ai_usage.scope.set(lambda: (4.99, 5.0))
    try:
        with pytest.raises(ai_usage.BudgetExceeded):
            ai_usage.guard("openai", "gpt-5.5", 1000, 4000)
    finally:
        ai_usage.scope.reset(tok)
    ai_usage.guard("openai", "gpt-5.5", 1000, 4000)


# ------------------------------------------------------------------ build missions
def mission_script(purpose, system, user):
    if purpose.startswith("team:"):
        return f"{purpose}: plan for a word counter CLI with tests."
    if purpose == "plan-spec":
        return json.dumps({"name": "wordcount", "summary": "Counts words", "stack": "python",
                           "files": [{"path": "wordcount.py", "purpose": "library + CLI"}, {"path": "test_wordcount.py", "purpose": "tests"},
                                     {"path": "../escape.py", "purpose": "must be rejected"}],
                           "test_command": ["python3", "-m", "pytest", "-q"], "run_instructions": "python3 wordcount.py FILE",
                           "acceptance": ["counts words"]})
    if purpose == "implement":
        if "test_wordcount.py" in user.split("Write the file")[-1]:
            return json.dumps({"path": "test_wordcount.py", "content": "from wordcount import count\n\ndef test_count():\n    assert count('a b  c') == 3\n"})
        return json.dumps({"path": "wordcount.py", "content": "def count(text):\n    return len(text.split(' '))\n"})   # bug: double space
    if purpose == "debug":
        return json.dumps({"cause": "split(' ') counts empty strings", "files": {"wordcount.py": "def count(text):\n    return len(text.split())\n"}})
    if purpose.startswith("review-"):
        return json.dumps({"verdict": "approve", "blocking_issues": [], "notes": "fine"})
    if purpose == "docs":
        return json.dumps({"content": "# wordcount\n\nCounts the words in text. Run `python3 wordcount.py FILE`. " + "Details. " * 30})
    return "{}"


@pytest.mark.skipif(not shutil.which("bwrap"), reason="needs bubblewrap")
def test_full_build_mission_end_to_end(monkeypatch, tmp_path):
    fakes = use_fakes(monkeypatch, mission_script)
    monkeypatch.setattr(serious_builds, "PROJECTS", tmp_path / "projects")
    monkeypatch.setattr(serious_builds, "_spawn", lambda mid: None)               # run it here, synchronously
    m = serious_builds.start("Build a word counter command-line tool with tests.", "Word counter", "owner", "desktop")
    assert serious_mode.state()["on"]                                              # starting a build turns Serious Mode on
    serious_mode.deactivate()                                                      # owner goes back to Normal Mode…
    assert "keeps running in the Serious configuration" in serious_mode.deactivate()["message"]
    serious_builds._run(m["id"])                                                   # …the mission still runs Serious
    m = serious_builds.get(m["id"])
    assert m["status"] == "done" and m["tests_passed"] == 1 and m["iteration"] == 1, m["log"]
    root = tmp_path / "projects" / f"word-counter-{m['id']}"
    assert (root / "REPORT.md").exists() and "PASS" in (root / "REPORT.md").read_text()
    assert not (tmp_path / "projects" / "escape.py").exists()                     # path escape rejected
    log = serious_builds._git(root, "log", "--oneline")[1]
    assert "plan" in log and "fix iteration 1" in log and "final build and report" in log
    purposes = [c["purpose"] for f in fakes.values() for c in f.calls]
    assert {"team:planner", "team:security", "team:synthesis", "plan-spec", "implement", "debug", "review-security", "review-qa"} <= set(purposes)
    rows = db.query("SELECT purpose FROM api_usage WHERE purpose LIKE ?", (f"mission:{m['id']}|%",))
    assert rows and serious_builds.cost(m["id"]) > 0                               # every call is tracked to the mission
    assert "Serious builds" in {f["feature"] for f in ai_usage.summary(1)["by_feature"]}


def test_mission_stops_at_its_budget(monkeypatch, tmp_path):
    use_fakes(monkeypatch, mission_script)
    monkeypatch.setattr(serious_builds, "PROJECTS", tmp_path / "p")
    monkeypatch.setattr(serious_builds, "_spawn", lambda mid: None)
    serious_mode.set_settings(mission_budget_usd=0.5)
    m = serious_builds.start("Build a word counter command-line tool with tests.", "Budget test", "owner", "desktop")
    db.insert("api_usage", provider="anthropic", model="claude-opus-5-5", prompt_tokens=120_000, completion_tokens=0,
              purpose=f"mission:{m['id']}|team:planner", created_at=__import__("time").time())    # $0.48 already spent
    serious_builds._run(m["id"])
    m = serious_builds.get(m["id"])
    assert m["status"] == "budget" and "mission budget" in m["log"] and m["cost_usd"] <= 0.5


def test_one_mission_at_a_time_and_persistence(monkeypatch, tmp_path):
    monkeypatch.setattr(serious_builds, "PROJECTS", tmp_path / "p")
    spawned = []
    monkeypatch.setattr(serious_builds, "_spawn", spawned.append)
    m = serious_builds.start("Build a word counter command-line tool with tests.", "First", "owner", "desktop")
    with pytest.raises(serious_builds.MissionError):
        serious_builds.start("Build another application please.", "Second", "owner", "desktop")
    db.execute("UPDATE serious_missions SET phase='test', iteration=3 WHERE id=?", (m["id"],))
    spawned.clear()
    assert serious_builds.resume_all() == [m["id"]] and spawned == [m["id"]]       # after a restart it carries on
    assert serious_builds.get(m["id"])["phase"] == "test" and "resuming" in serious_builds.get(m["id"])["log"]
    serious_builds.stop(m["id"])
    assert serious_builds.get(m["id"])["status"] in ("stopping", "stopped")
    assert serious_builds.resume_all() == [] and serious_builds.get(m["id"])["status"] == "stopped"


def test_sandbox_hides_private_folders(tmp_path):
    from evolution import sandbox
    if sandbox.backend() != "bwrap":
        pytest.skip("needs bubblewrap")
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "key").write_text("TOPSECRET")
    work = tmp_path / "work"
    work.mkdir()
    p = sandbox.run(["sh", "-c", f"cat {secret}/key 2>&1; ls {secret} | wc -l"], work, hide=[secret])
    assert "TOPSECRET" not in p.stdout and p.stdout.strip().endswith("0")


# ------------------------------------------------------------------ API and tools
def test_api_and_tools(monkeypatch):
    from backend.api.app import app
    from security import auth
    desk = TestClient(app, client=("127.0.0.1", 5000), headers={"Authorization": f"Bearer {settings.desktop_token}"})
    if not db.one("SELECT 1 FROM users WHERE username='seriousowner'"):
        auth.create_user("seriousowner", "serious-password-1")
    phone = TestClient(app, client=("100.64.0.9", 5000), headers={"Authorization": f"Bearer {auth.issue_token('seriousowner', 'owner', 'remote')}"})
    assert phone.post("/api/ai/serious", json={"on": True}).json()["message"].startswith(serious_mode.CONFIRM)   # iPhone command
    s = desk.get("/api/ai/serious").json()
    assert s["on"] and "limits" in s["capabilities"] and "missions" in s
    assert phone.get("/api/ai/serious/state").json()["on"] is True
    assert phone.put("/api/ai/hard-limit", json={"hard_limit_usd": 999}).status_code == 403
    assert phone.put("/api/ai/serious/settings", json={"mission_budget_usd": 400}).status_code == 403
    assert phone.put("/api/ai/serious/settings", json={"mission_budget_usd": 2}).status_code == 200
    assert desk.put("/api/ai/hard-limit", json={"hard_limit_usd": 50}).json()["hard_limit_usd"] == 50
    assert desk.post("/api/ai/serious", json={"on": False}).json()["on"] is False
    r = registry.execute("serious_build_start", {"goal": "Build a todo list web app with tests."}, PHONE)
    assert r.get("pending_approval")                                               # remote start needs approval
    db.execute("UPDATE approvals SET status='rejected' WHERE id=?", (r["approval_id"],))
    assert registry.execute("serious_mode_set", {"on": True}, PHONE)["result"]["on"] is True
    assert registry.execute("serious_mode_status", {}, DESK)["ok"]
