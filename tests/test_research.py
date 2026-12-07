"""Research & Data Intelligence Centre – projects/sources/report + CSV/text/PDF tools.

Pins: the project workspace records sourced findings with a verified flag and separates them in the report; CSV
summary computes per-column numeric stats; text analysis extracts terms/entities/urls; file tools are read-only and
home-confined (paths outside refused)."""
import pytest

from core import research
from database.db import db
from security.auth import Principal

DESK = Principal(username="owner", client="desktop")


@pytest.fixture(autouse=True)
def clean():
    db.execute("DELETE FROM research_sources")
    db.execute("DELETE FROM research_projects")
    yield


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(research.Path, "home", classmethod(lambda cls: tmp_path))
    return tmp_path


# ------------------------------------------------------------------ projects
def test_project_workflow_and_report():
    p = research.create_project("Quantum vendors", "who leads?", DESK)
    pid = p["id"]
    research.add_source(pid, "Vendor A shipped a 1000-qubit chip", DESK, url="https://a.example/paper",
                        title="A paper", verified=True)
    research.add_source(pid, "Rumour that Vendor B will follow", DESK, verified=False)
    full = research.project(pid)
    assert len(full["sources"]) == 2
    rep = research.report(pid)
    assert "Verified findings" in rep and "1000-qubit" in rep
    assert "Provisional findings" in rep and "Rumour" in rep
    assert "References" in rep and "https://a.example/paper" in rep


def test_add_source_rejects_bad_url_and_missing_project():
    p = research.create_project("x", "", DESK)
    with pytest.raises(research.ResearchError):
        research.add_source(p["id"], "finding", DESK, url="not-a-url")
    with pytest.raises(research.ResearchError):
        research.add_source(999999, "finding", DESK)


# ------------------------------------------------------------------ CSV
def test_csv_summary_numeric_stats(home):
    f = home / "data.csv"
    f.write_text("name,age,score\nAda,30,9.5\nBob,40,7.5\nCy,50,8.0\n")
    r = research.csv_summary(str(f))
    assert r["rows"] == 3 and r["columns"] == ["name", "age", "score"]
    age = next(s for s in r["stats"] if s["column"] == "age")
    assert age["is_numeric"] and age["min"] == 30 and age["max"] == 50 and age["mean"] == 40
    name = next(s for s in r["stats"] if s["column"] == "name")
    assert name["is_numeric"] is False


def test_csv_outside_home_refused(home, tmp_path):
    with pytest.raises(research.ResearchError):
        research.csv_summary("/etc/hosts")


# ------------------------------------------------------------------ text
def test_text_analyze_terms_and_entities():
    txt = ("The Transwarp Project studied quantum networking. Transwarp researchers at Cambridge University "
           "published in 2024 at https://example.com/paper contact team@example.com")
    r = research.text_analyze(txt)
    terms = {t["term"] for t in r["top_terms"]}
    assert "transwarp" in terms
    assert "https://example.com/paper" in r["urls"]
    assert "team@example.com" in r["emails"]
    assert "2024" in r["years"]
    assert any("Cambridge" in e["text"] for e in r["entities"])


def test_text_analyze_empty_refused():
    with pytest.raises(research.ResearchError):
        research.text_analyze("   ")


# ------------------------------------------------------------------ registry wiring
def test_research_centre_tools_registered_safe():
    import agents  # noqa: F401
    from core.orchestration.registry import registry
    for name in ("research_project_create", "research_add_source", "research_report", "research_csv",
                 "research_text", "research_pdf", "research_status"):
        assert name in registry.tools and registry.tools[name].assess({})[0] == "safe"
        assert registry.tools[name].agent == "research"
