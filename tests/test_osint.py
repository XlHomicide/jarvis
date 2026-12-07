"""OSINT Research Centre – lawful public-information research under JARVIS's controls.

These tests pin the guarantees that must not regress: strict subject sanitisation (no shell/option injection), the
catalogue shape, that runs execute an argument LIST (never a shell string) and are recorded, lead extraction, the
investigation-case workflow (evidence with confidence + verified flag, verified facts kept separate from leads in the
report), and the approval policy (username search needs approval from a remote device, not the desktop). No real
subprocess is launched – the runner is mocked."""
import pytest

from core import osint
from core.orchestration.registry import registry
from database.db import db
from security.auth import Principal

DESK = Principal(username="owner", client="desktop")
PHONE = Principal(username="owner", client="remote")


@pytest.fixture(autouse=True)
def clean():
    db.execute("DELETE FROM osint_runs")
    db.execute("DELETE FROM osint_findings")
    db.execute("DELETE FROM osint_cases")
    yield


@pytest.fixture
def live(monkeypatch):
    """Pretend every collector binary is installed and capture the argv instead of running it."""
    calls = []

    def fake_proc(argv, timeout):
        calls.append(argv)
        return 0, "found: https://example.com/u/bob and https://site.test/bob\nnoise"

    monkeypatch.setattr(osint, "available", lambda key: key in osint.CATALOG)
    monkeypatch.setattr(osint, "_run_proc", fake_proc)
    return calls


# ------------------------------------------------------------------ sanitisation / injection
def test_username_rejects_bad_input():
    for bad in ("bob; rm -rf", "a b", "$(whoami)", "-oProxyCommand", "a/b", "a`b`", "x" * 65):
        with pytest.raises(osint.OsintError):
            osint.sanitise("username", bad)
    assert osint.sanitise("username", "good.user_1-x") == "good.user_1-x"


def test_domain_normalised_and_validated():
    assert osint.sanitise("domain", "https://Example.com/login") == "example.com"
    assert osint.sanitise("domain", "sub.example.co.uk") == "sub.example.co.uk"
    for bad in ("not a domain", "-x.com", "a.com; ls", "exam ple.com"):
        with pytest.raises(osint.OsintError):
            osint.sanitise("domain", bad)


def test_email_and_ip_validation():
    assert osint.sanitise("email", "A@Example.com") == "a@example.com"
    assert osint.sanitise("ip", "8.8.8.8") == "8.8.8.8"
    with pytest.raises(osint.OsintError):
        osint.sanitise("ip", "8.8.8.999")


# ------------------------------------------------------------------ catalogue
def test_catalogue_is_public_recon_only():
    banned = ("hydra", "medusa", "credential", "exploit", "shodan_api", "stalk")
    for key, t in osint.CATALOG.items():
        assert t.subject_kind in ("username", "domain", "email", "ip")
        assert t.binary and not any(b in key.lower() or b in t.binary.lower() for b in banned), key
    assert osint.CATEGORIES == ["Username Intelligence", "Domain Intelligence", "Infrastructure Intelligence"]


def test_builders_produce_arg_lists_not_shell_strings():
    for key, t in osint.CATALOG.items():
        subj = "example.com" if t.subject_kind == "domain" else "bob"
        argv = t.build(subj, {})
        assert isinstance(argv, list) and argv[0] == t.binary
        assert all(isinstance(x, str) for x in argv)


# ------------------------------------------------------------------ running
def test_run_executes_argv_and_records(live):
    r = osint.run("sherlock", "bob", DESK)
    assert r["status"] == "ok" and r["run_id"]
    assert live[0] == ["sherlock", "--no-color", "--print-found", "--timeout", "8", "bob"]
    assert "https://example.com/u/bob" in r["leads"] and r["lead_count"] == 2
    row = db.one("SELECT * FROM osint_runs WHERE id=?", (r["run_id"],))
    assert row["tool"] == "sherlock" and row["requested_by"] == "owner" and row["source"] == "desktop"


def test_run_sanitises_before_executing(live):
    with pytest.raises(osint.OsintError):
        osint.run("sherlock", "bob; rm -rf /", DESK)
    assert live == []


def test_run_refused_when_binary_missing(monkeypatch):
    monkeypatch.setattr(osint, "available", lambda key: False)
    with pytest.raises(osint.OsintError):
        osint.run("sherlock", "bob", DESK)


def test_unknown_tool_refused(live):
    with pytest.raises(osint.OsintError):
        osint.run("nosuchtool", "bob", DESK)


# ------------------------------------------------------------------ cases, evidence, report
def test_case_workflow_and_report(live):
    c = osint.create_case("bob", "find public profiles", DESK)
    cid = c["id"]
    osint.run("sherlock", "bob", DESK, case_id=cid)
    osint.add_finding(cid, "Confirmed GitHub profile", DESK, source_url="https://github.com/bob",
                      confidence="high", verified=True, tool="sherlock")
    osint.add_finding(cid, "Possible Twitter handle", DESK, confidence="low", verified=False)
    full = osint.case(cid)
    assert len(full["runs"]) == 1 and len(full["findings"]) == 2
    rep = osint.report(cid)
    assert "Verified facts" in rep and "Confirmed GitHub profile" in rep
    assert "Unverified leads" in rep and "Possible Twitter handle" in rep
    assert "https://github.com/bob" in rep


def test_add_finding_rejects_bad_source_and_missing_case():
    c = osint.create_case("acme.com", "domain audit", DESK)
    with pytest.raises(osint.OsintError):
        osint.add_finding(c["id"], "x", DESK, source_url="not-a-url")
    with pytest.raises(osint.OsintError):
        osint.add_finding(999999, "x", DESK)


# ------------------------------------------------------------------ discovery
def test_discover_groups_by_category():
    d = osint.discover()
    assert set(d["categories"]) == set(osint.CATEGORIES)
    assert d["total"] == len(osint.CATALOG)


# ------------------------------------------------------------------ approval policy via the registry
def test_username_search_needs_approval_from_phone_not_desktop(live):
    # desktop: moderate runs immediately
    out = registry.execute("osint_username", {"username": "bob"}, DESK)
    assert out["ok"] and out["result"]["run_id"]
    # phone: moderate needs approval, so nothing runs without it
    before = len(live)
    out = registry.execute("osint_username", {"username": "bob"}, PHONE)
    assert out.get("pending_approval")
    assert len(live) == before          # the collector was never launched


def test_domain_lookup_is_safe_and_runs_from_phone(live):
    out = registry.execute("osint_domain", {"tool": "whois", "domain": "example.com"}, PHONE)
    assert out["ok"] and out["result"]["run_id"]
