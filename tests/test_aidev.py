"""AI Development Centre – read-only project analysis + capability overview.

Pins: project analysis is read-only and home-confined (paths outside refused), it detects languages/manifests/tests/
git, and the capability overview aggregates existing tools without duplicating them. No build is run."""
import subprocess

import pytest

from core import aidev


@pytest.fixture
def proj(tmp_path, monkeypatch):
    monkeypatch.setattr(aidev.Path, "home", classmethod(lambda cls: tmp_path))
    (tmp_path / "app.py").write_text("print('hi')\nx = 1\n")
    (tmp_path / "util.js").write_text("const a = 1;\n")
    (tmp_path / "requirements.txt").write_text("flask\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_app.py").write_text("def test_x():\n    assert True\n")
    return tmp_path


def test_paths_outside_home_refused(proj):
    with pytest.raises(aidev.DevError):
        aidev.analyze_project("/etc")
    with pytest.raises(aidev.DevError):
        aidev.analyze_project(str(proj / "nope"))


def test_analyze_detects_languages_manifests_tests(proj):
    r = aidev.analyze_project(str(proj))
    exts = {l["ext"] for l in r["languages"]}
    assert ".py" in exts and ".js" in exts
    assert "requirements.txt" in r["manifests"]
    assert r["has_tests"] is True
    assert r["lines_of_code"] >= 3 and r["total_files"] >= 3
    assert r["git"]["is_repo"] is False


def test_analyze_reports_git_state(proj):
    subprocess.run(["git", "-C", str(proj), "init", "-q"], check=False)
    subprocess.run(["git", "-C", str(proj), "add", "."], check=False)
    r = aidev.analyze_project(str(proj))
    # git may or may not be configured for commits in CI, but the repo is detected
    assert r["git"]["is_repo"] is True


def test_capability_overview_aggregates(monkeypatch):
    import agents  # noqa: F401  register tools
    o = aidev.capability_overview()
    assert o["developer_tool_count"] >= 1
    assert "repo_manager" in o and "local_models" in o and "recent_build_missions" in o
    assert "duplicate" in o["note"]


def test_aidev_tools_registered_safe():
    import agents  # noqa: F401
    from core.orchestration.registry import registry
    for name in ("aidev_overview", "aidev_analyze_project"):
        assert name in registry.tools and registry.tools[name].assess({})[0] == "safe"
