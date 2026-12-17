"""Overnight error hunt: gating by autonomy mode, one mission at a time, the deadline/resource/maintenance-
window checks, and a real (mocked-AI) cycle that detects a seeded error and prepares a repair branch for it –
the same AI/worktree mocking convention as tests/test_dev_review.py, since prepare_core_change must not call
OpenAI or touch the real JARVIS repo during tests."""
import subprocess
import time

import pytest

from backend.services import kv
from database.db import db, now
from evolution import autonomy, development as dev, history, overnight


def _clear():
    db.execute("DELETE FROM maintenance_hunts")
    db.execute("DELETE FROM dev_history WHERE ref LIKE 'err:%' OR ref LIKE 'hunt:%'")
    db.execute("DELETE FROM operations WHERE agent='evolution' AND action='record'")
    db.execute("DELETE FROM dev_tasks WHERE kind='repair'")


@pytest.fixture(autouse=True)
def _reset():
    kv.set("autonomy_mode", 3)
    kv.set("maintenance_window_start", "")
    kv.set("maintenance_window_end", "")
    _clear()
    yield
    _clear()


def _repo(tmp_path):
    tree = tmp_path / "tree"
    tree.mkdir()
    for c in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "base"]):
        subprocess.run(["git", *c], cwd=tree, check=True)
    return tree


def _mock_dev_pipeline(monkeypatch, tmp_path):
    """Same boundary tests/test_dev_review.py mocks at: AI calls and the worktree, never OpenAI or this repo."""
    tree = _repo(tmp_path)
    monkeypatch.setattr(dev, "create_worktree", lambda tid, title: (tree, "dev/test"))
    monkeypatch.setattr(dev.testing, "validate_tree", lambda t, target, changed: {"passed": True, "run_id": 1, "failed": [], "stages": []})
    monkeypatch.setattr(dev, "dev_selection", lambda escalate=False: ("openai", "gpt-5.5"))
    from core.intelligence import router
    monkeypatch.setattr(router, "candidates", lambda task: [("openai", "gpt-5.5"), ("anthropic", "claude-opus-5-5")])

    def fake_call(pid, model, prompt, system, purpose, max_tokens=16000):
        if purpose == "repair-investigate":
            return {"component": "evolution.history", "root_cause": "off-by-one", "explanation": "test",
                    "is_code_bug": True, "fix_strategy": "fix it", "files_to_change": ["evolution/history.py"], "confidence": "high"}
        if purpose == "dev-review":
            return {"verdict": "approve", "blocking_issues": [], "notes": "looks fine"}
        return {"files": [{"path": "evolution/history.py", "content": "# patched\n"}], "summary": "fix the bug"}
    monkeypatch.setattr(dev, "call_json", fake_call)
    return tree


def _mock_maintenance_checks(monkeypatch):
    from evolution import testing
    from updater.manager import updater
    monkeypatch.setattr("diagnostics.engine.run", lambda *a, **k: {"results": {}})
    monkeypatch.setattr(updater, "check_dependencies", lambda: {"consistent": True, "outdated": []})
    monkeypatch.setattr(testing, "run_core_suite", lambda *a, **k: {"stage": "regression", "passed": True, "detail": "ok", "data": {}})
    # this machine's real free memory sits close to modules.resources.FLOOR_MB, so a cycle that checked it
    # for real would flake depending on what else is running – not what these tests are about.
    monkeypatch.setattr(overnight, "_resources_ok", lambda: (True, "ok"))


def _seed_error(text="Traceback (most recent call last):\n"
                      '  File "evolution/history.py", line 5, in record\n'
                      "    raise ValueError('boom')\n"
                      "ValueError: boom"):
    db.insert("operations", actor="jarvis", source="test", agent="evolution", action="record",
              params=None, status="error", result=text, risk=None, created_at=now())


def test_starting_requires_maintenance_mode():
    kv.set("autonomy_mode", 1)  # Suggest: no maintenance jobs allowed
    with pytest.raises(autonomy.NotAllowed):
        overnight.start(1)


def test_only_one_hunt_at_a_time():
    overnight.start(1)
    with pytest.raises(ValueError):
        overnight.start(1)


def test_tick_is_a_noop_with_nothing_running():
    assert overnight.tick() is None


def test_deadline_completes_the_hunt():
    overnight.start(0.01)  # 36 seconds
    h = overnight.active()
    assert overnight.tick(now_s=h["deadline"] + 1)["status"] == "completed"
    assert overnight.active() is None


def test_outside_maintenance_window_reschedules_without_running_a_cycle(monkeypatch):
    overnight.start(1)
    monkeypatch.setattr(autonomy, "in_maintenance_window", lambda now_dt=None: (False, "outside"))
    result = overnight.tick(now_s=time.time())
    assert result is None
    assert overnight.active()["cycles"] == 0  # no cycle ran


def test_resource_ceiling_reschedules_without_running_a_cycle(monkeypatch):
    overnight.start(1)
    monkeypatch.setattr(overnight, "_resources_ok", lambda: (False, "only 100 MB free"))
    h = overnight.active()
    result = overnight.tick(now_s=h["next_cycle_at"])
    assert result is None
    assert overnight.active()["cycles"] == 0  # no cycle ran


def test_stop_ends_an_active_hunt():
    overnight.start(1)
    assert overnight.active() is not None
    overnight.stop()
    assert overnight.active() is None
    assert overnight.status()["status"] == "stopped"


def test_cycle_detects_and_prepares_a_repair_for_a_seeded_error(monkeypatch, tmp_path):
    _mock_maintenance_checks(monkeypatch)
    _mock_dev_pipeline(monkeypatch, tmp_path)
    _seed_error()
    overnight.start(1)
    h = overnight.active()
    result = overnight.tick(now_s=h["next_cycle_at"])
    assert result["cycles"] == 1
    cycle = result["report"]["cycles"][-1]
    assert cycle["investigated"] and cycle["investigated"][0]["is_code_bug"] is True
    assert cycle["repaired"] and cycle["repaired"][0]["ok"] is True
    # repair.repair() recorded a 'ready to deploy' dev_task – deployment itself is untouched by the hunt
    tasks = [t for t in dev.tasks(5) if t["kind"] == "repair"]
    assert tasks and tasks[0]["status"] == "ready"


def test_cycle_never_re_investigates_an_already_seen_error(monkeypatch, tmp_path):
    """The DB is shared with the rest of the suite, so other tests' leftover error rows may also get
    investigated each cycle – what matters here is only whether *this test's own* seeded error, whose
    ref is already recorded after the first tick, gets investigated a second time."""
    _mock_maintenance_checks(monkeypatch)
    _mock_dev_pipeline(monkeypatch, tmp_path)
    seed_text = _seed_error.__defaults__[0]
    _seed_error()
    overnight.start(1)
    h = overnight.active()
    overnight.tick(now_s=h["next_cycle_at"])
    calls = {"n": 0}
    real_investigate = __import__("evolution.repair", fromlist=["x"]).investigate
    def counting_investigate(text):
        if text == seed_text:
            calls["n"] += 1
        return real_investigate(text)
    monkeypatch.setattr("evolution.repair.investigate", counting_investigate)
    h2 = overnight.active()
    overnight.tick(now_s=h2["next_cycle_at"])
    assert calls["n"] == 0  # already has a dev_history row for this error's ref


def test_maintenance_mode_4_investigates_but_never_develops(monkeypatch, tmp_path):
    """Mode 4 (Maintenance autonomy) explicitly disallows code generation without being asked directly."""
    kv.set("autonomy_mode", 4)
    _mock_maintenance_checks(monkeypatch)
    _mock_dev_pipeline(monkeypatch, tmp_path)
    _seed_error()
    overnight.start(1)
    h = overnight.active()
    result = overnight.tick(now_s=h["next_cycle_at"])
    cycle = result["report"]["cycles"][-1]
    assert cycle["investigated"] and cycle["investigated"][0]["is_code_bug"] is True
    assert cycle["repaired"] == []  # investigated, but never attempted a fix
