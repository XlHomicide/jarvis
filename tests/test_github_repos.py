"""GitHub Repository Manager – read-only discovery/assessment of open-source repos before integration.

These tests pin the guarantees: repo-name validation (no odd input reaches the API path), search/assess parsing, the
scorecard logic (licence, activity, archived, security advisories, Kali/JARVIS fit, recommendation), comparison
ranking, dependency parsing, that assessments are saved, and that nothing clones/executes and no token leaks into
output. The HTTP layer is mocked – no network call is made."""
import json

import pytest

from core import github_repos as gh
from database.db import db
from security.auth import Principal

DESK = Principal(username="owner", client="desktop")


@pytest.fixture(autouse=True)
def clean():
    db.execute("DELETE FROM github_assessments")
    yield


def _repo(**over):
    base = {"full_name": "owner/tool", "html_url": "https://github.com/owner/tool", "description": "A useful tool",
            "language": "Python", "license": {"spdx_id": "MIT"}, "stargazers_count": 1200, "forks_count": 100,
            "open_issues_count": 5, "archived": False, "pushed_at": "2099-01-01T00:00:00Z", "size": 5000,
            "default_branch": "main"}
    base.update(over)
    return base


@pytest.fixture
def fake(monkeypatch):
    """Route every API call to canned data; record which paths were requested."""
    state = {"repo": _repo(), "tree": {"tree": [{"path": "requirements.txt"}, {"path": "README.md"},
                                               {"path": "src"}], "truncated": False},
             "texts": {"requirements.txt": "flask==2.0  # web\nrequests>=2\n# comment\n"},
             "releases": [{"tag_name": "v1.2", "name": "1.2", "published_at": "2099-01-01T00:00:00Z",
                           "prerelease": False}],
             "advisories": [], "paths": []}

    def gj(path, params=None):
        state["paths"].append(path)
        if path.startswith("/search/repositories"):
            return {"items": [state["repo"]]}
        if path.endswith("/releases"):
            return state["releases"]
        if path.endswith("/security-advisories"):
            return state["advisories"]
        if "/git/trees/" in path:
            return state["tree"]
        if path == "/rate_limit":
            return {"resources": {"core": {"remaining": 59, "limit": 60}}}
        if path.startswith("/repos/"):
            return state["repo"]
        raise gh.GithubError("unexpected path " + path)

    def gt(path):
        state["paths"].append(path)
        for name, txt in state["texts"].items():
            if path.endswith("/" + name) or path.endswith("/readme"):
                return state["texts"].get(name, "# README\nhello") if name != "readme" else "# README\nhello"
        if path.endswith("/readme"):
            return "# README\nhello"
        return None

    monkeypatch.setattr(gh, "_get_json", gj)
    monkeypatch.setattr(gh, "_get_text", gt)
    monkeypatch.setattr(gh, "_token", lambda: "SECRET_TOKEN_SHOULD_NOT_LEAK")
    return state


# ------------------------------------------------------------------ validation
def test_fullname_validation():
    assert gh._valid("https://github.com/owner/Repo.name") == "owner/Repo.name"
    assert gh._valid("owner/repo") == "owner/repo"
    for bad in ("", "noslash", "a b/c", "owner/repo; rm", "../etc", "owner/"):
        with pytest.raises(gh.GithubError):
            gh._valid(bad)


# ------------------------------------------------------------------ search
def test_search_parses_brief(fake):
    r = gh.search("osint")
    assert r[0]["full_name"] == "owner/tool" and r[0]["license"] == "MIT" and r[0]["stars"] == 1200


# ------------------------------------------------------------------ assessment scorecard
def test_assess_recommends_healthy_python_mit(fake):
    c = gh.assess("owner/tool")
    assert c["recommendation"] == "recommended" and c["score"] >= 4
    assert c["license"] == "MIT" and c["kali_compatible"] and c["jarvis_fit"] == "good"
    assert "requirements.txt" in c["manifests"] and c["dependency_count"] == 2
    # saved
    assert db.one("SELECT COUNT(*) c FROM github_assessments")["c"] == 1


def test_assess_flags_archived_unlicensed_stale(fake):
    fake["repo"] = _repo(archived=True, license=None, pushed_at="2000-01-01T00:00:00Z", language="C",
                         stargazers_count=3)
    fake["tree"] = {"tree": [{"path": "Makefile"}], "truncated": False}
    fake["texts"] = {}
    c = gh.assess("owner/old", save=False)
    assert c["recommendation"] == "caution" and c["score"] < 1
    joined = " ".join(c["flags"])
    assert "archived" in joined and "No clear licence" in joined and "No push" in joined


def test_assess_counts_security_advisories(fake):
    fake["advisories"] = [{"ghsa_id": "GHSA-x", "severity": "high", "summary": "bug", "published_at": "2099"}]
    c = gh.assess("owner/tool", save=False)
    assert c["advisory_count"] == 1 and any("advisor" in f for f in c["flags"])


def test_token_never_appears_in_output(fake):
    c = gh.assess("owner/tool", save=True)
    blob = json.dumps(c) + json.dumps(gh.saved()) + json.dumps(gh.rate_limit())
    assert "SECRET_TOKEN_SHOULD_NOT_LEAK" not in blob


# ------------------------------------------------------------------ dependencies
def test_dependency_parsing_strips_comments(fake):
    d = gh.dependencies("owner/tool")
    assert d["requirements.txt"] == ["flask", "requests"]


# ------------------------------------------------------------------ compare
def test_compare_ranks_and_requires_two(fake):
    with pytest.raises(gh.GithubError):
        gh.compare(["owner/only"])
    out = gh.compare(["owner/a", "owner/b"])
    # the fake returns the same repo for every name, so just check ranking shape
    assert out["best"] and len(out["repositories"]) == 2
    assert all("score" in r for r in out["repositories"])


# ------------------------------------------------------------------ registry: tools are read-only & present
def test_agent_tools_registered_and_safe():
    from core.orchestration.registry import registry
    for name in ("gh_search", "gh_assess", "gh_compare", "gh_readme", "gh_structure", "gh_saved"):
        assert name in registry.tools
        assert registry.tools[name].assess({})[0] == "safe"      # read-only, no approval needed


def test_gh_search_tool_runs_via_registry(fake):
    from core.orchestration.registry import registry
    out = registry.execute("gh_search", {"query": "osint"}, DESK)
    assert out["ok"] and out["result"]["results"][0]["full_name"] == "owner/tool"
