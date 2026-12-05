"""Self-development engine: code may come from any configured provider; every change that passes the tests is reviewed
by a second, independent AI before it is ready to deploy; a rejected review makes the engine try again; review errors
never count as approval."""
import subprocess

from evolution import development as dev


def _repo(tmp_path):
    tree = tmp_path / "tree"
    tree.mkdir()
    for c in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "base"]):
        subprocess.run(["git", *c], cwd=tree, check=True)
    return tree


def _setup(monkeypatch, tmp_path, reviews):
    tree = _repo(tmp_path)
    monkeypatch.setattr(dev.autonomy, "require", lambda cap: None)
    monkeypatch.setattr(dev, "create_worktree", lambda tid, title: (tree, "dev/test"))
    monkeypatch.setattr(dev.testing, "validate_tree", lambda t, target, changed: {"passed": True, "run_id": 1, "failed": [], "stages": []})
    monkeypatch.setattr(dev, "dev_selection", lambda escalate=False: ("openai", "gpt-5.5"))
    monkeypatch.setattr(dev.router if hasattr(dev, "router") else __import__("core.intelligence.router", fromlist=["x"]),
                        "candidates", lambda task: [("openai", "gpt-5.5"), ("anthropic", "claude-opus-5-5")])
    calls = {"code": 0, "review": []}

    def fake_call(pid, model, prompt, system, purpose, max_tokens=16000):
        if purpose == "dev-review":
            calls["review"].append((pid, model, prompt))
            return reviews.pop(0)
        calls["code"] += 1
        return {"files": [{"path": "feature.py", "content": f"VALUE = {calls['code']}\n"}], "summary": "adds feature"}
    monkeypatch.setattr(dev, "call_json", fake_call)
    return tree, calls


def test_reviewer_is_a_different_provider(monkeypatch):
    import core.intelligence.router as router
    monkeypatch.setattr(router, "candidates", lambda task: [("openai", "gpt-5.5"), ("openai", "gpt-5.4"), ("anthropic", "claude-opus-5-5")])
    assert dev.reviewer_for(("openai", "gpt-5.5")) == ("anthropic", "claude-opus-5-5")
    monkeypatch.setattr(router, "candidates", lambda task: [("openai", "gpt-5.5"), ("openai", "gpt-5.4")])
    assert dev.reviewer_for(("openai", "gpt-5.5")) == ("openai", "gpt-5.4")
    monkeypatch.setattr(router, "candidates", lambda task: [("openai", "gpt-5.5")])
    assert dev.reviewer_for(("openai", "gpt-5.5")) is None


def test_rejected_review_retries_then_ready(monkeypatch, tmp_path):
    tree, calls = _setup(monkeypatch, tmp_path, [
        {"verdict": "changes_required", "blocking_issues": ["VALUE is wrong"], "notes": ""},
        {"verdict": "approve", "blocking_issues": [], "notes": "fine"}])
    res = dev.prepare_core_change("add feature", files=["README.md"])
    assert res["ok"] and calls["code"] == 2
    assert res["review"]["verdict"] == "approve" and res["review"]["reviewer"] == "anthropic:claude-opus-5-5"
    assert calls["review"][0][0] == "anthropic" and "+VALUE = 1" in calls["review"][0][2]     # reviewer saw the real diff
    log = subprocess.run(["git", "log", "--oneline"], cwd=tree, capture_output=True, text=True).stdout
    assert len(log.splitlines()) == 2                                                           # only the approved change committed
    assert (tree / "feature.py").read_text() == "VALUE = 2\n"


def test_review_error_is_unavailable_not_approval(monkeypatch):
    import core.intelligence.router as router
    monkeypatch.setattr(router, "candidates", lambda task: [("openai", "a"), ("anthropic", "b")])

    def boom(*a, **k):
        raise RuntimeError("network down")
    monkeypatch.setattr(dev, "call_json", boom)
    r = dev.review_change("g", "diff", ("openai", "a"))
    assert r["verdict"] == "unavailable" and "network down" in r["notes"]


def test_changes_required_without_issues_is_not_a_rejection(monkeypatch):
    import core.intelligence.router as router
    monkeypatch.setattr(router, "candidates", lambda task: [("openai", "a"), ("anthropic", "b")])
    monkeypatch.setattr(dev, "call_json", lambda *a, **k: {"verdict": "changes_required", "blocking_issues": []})
    assert dev.review_change("g", "d", ("openai", "a"))["verdict"] == "approve"


def test_json_from_non_openai_reply():
    assert dev._parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert dev._parse_json('Here you go: {"a": 2} done') == {"a": 2}
