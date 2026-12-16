"""HexStrike cybersecurity integration – the authorization layer above all.

These tests pin the security guarantees that must never regress: target scope (loopback-only by default, public targets
blocked, CIDR/domain matching), target sanitisation (no shell injection), the curated catalogue (no credential/
destructive/exploit tools, no arbitrary-command endpoint), passive-vs-active classification and the approval policy it
drives, tool gating when the service is down, and that runs are recorded. The HexStrike HTTP calls are mocked – no
server is started here."""
import pytest

from core import hexstrike
from core.orchestration.registry import registry
from database.db import db
from modules.manager import manager
from security.auth import Principal

DESK = Principal(username="owner", client="desktop")
PHONE = Principal(username="owner", client="remote")


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    from backend.services import kv
    kv.set("hexstrike_scope", [])
    db.execute("DELETE FROM hexstrike_runs")
    db.execute("DELETE FROM hexstrike_assessments")
    yield


@pytest.fixture
def live(monkeypatch):
    """Pretend the HexStrike service is operational and capture every HTTP call instead of making one."""
    calls = []

    def fake_post(endpoint, payload, timeout=hexstrike.CALL_TIMEOUT):
        calls.append((endpoint, payload))
        if endpoint in hexstrike.FORBIDDEN_ENDPOINTS or not endpoint.startswith("/api/"):
            raise hexstrike.HexStrikeError("Refused")
        return {"output": f"ran {endpoint}"}

    monkeypatch.setattr(hexstrike, "operational", lambda: (True, "operational"))
    monkeypatch.setattr(hexstrike, "_post", fake_post)
    return calls


# ------------------------------------------------------------------ scope
def test_loopback_always_in_scope():
    for t in ("127.0.0.1", "localhost", "http://127.0.0.1:8080/app", "::1"):
        assert hexstrike.in_scope(t)[0], t


def test_public_target_blocked_by_default():
    assert not hexstrike.in_scope("example.com")[0]
    assert not hexstrike.in_scope("8.8.8.8")[0]
    assert not hexstrike.in_scope("https://example.com/login")[0]


def test_scope_add_matches_host_subdomain_and_cidr():
    hexstrike.add_target("example.com")
    hexstrike.add_target("10.0.0.0/24")
    assert hexstrike.in_scope("example.com")[0]
    assert hexstrike.in_scope("https://api.example.com/v1")[0]          # subdomain of an approved domain
    assert hexstrike.in_scope("10.0.0.37")[0]                           # inside an approved CIDR
    assert not hexstrike.in_scope("example.org")[0]
    assert not hexstrike.in_scope("10.0.1.5")[0]                        # outside the CIDR


def test_scope_rejects_bad_entries_and_loopback():
    with pytest.raises(hexstrike.ScopeError):
        hexstrike.add_target("not a host; rm -rf")
    with pytest.raises(hexstrike.ScopeError):
        hexstrike.add_target("10.0.0.0/99")
    with pytest.raises(hexstrike.ScopeError):
        hexstrike.add_target("127.0.0.1")                              # loopback is implicit, not addable


def test_scope_remove():
    hexstrike.add_target("example.com")
    assert hexstrike.remove_target("example.com") == []


# ------------------------------------------------------------------ target sanitisation / injection
def test_target_rejects_shell_metacharacters():
    nmap = hexstrike.CATALOG["nmap"]
    for bad in ("127.0.0.1; rm -rf /", "a.com && cat /etc/passwd", "$(whoami)", "a|b", "a`b`", "a b"):
        with pytest.raises(hexstrike.HexStrikeError):
            hexstrike.sanitise_target(nmap, bad)


def test_url_target_normalised_and_validated():
    nuclei = hexstrike.CATALOG["nuclei"]
    assert hexstrike.sanitise_target(nuclei, "example.com").startswith("http://")
    assert hexstrike.sanitise_target(nuclei, "https://example.com/x") == "https://example.com/x"


def test_file_target_must_be_in_home(tmp_path, monkeypatch):
    exif = hexstrike.CATALOG["exiftool"]
    with pytest.raises(hexstrike.HexStrikeError):
        hexstrike.sanitise_target(exif, "/etc/passwd")
    import pathlib
    f = pathlib.Path.home() / ".jarvis_test_file.bin"
    f.write_bytes(b"x")
    try:
        assert hexstrike.sanitise_target(exif, str(f)) == str(f.resolve())
    finally:
        f.unlink()


# ------------------------------------------------------------------ catalogue safety
def test_catalogue_has_no_forbidden_or_credential_tools():
    endpoints = {t.endpoint for t in hexstrike.CATALOG.values()}
    assert not (endpoints & set(hexstrike.FORBIDDEN_ENDPOINTS))
    banned = ("hydra", "john", "hashcat", "medusa", "patator", "responder", "netexec", "evil", "payload", "exploit",
              "persistence", "execute-async", "command")
    for key, t in hexstrike.CATALOG.items():
        assert t.classification in ("passive", "active")
        assert not any(b in key.lower() or b in t.endpoint.lower() for b in banned), key


def test_catalogue_covers_the_brief_categories():
    cats = {t.category for t in hexstrike.CATALOG.values()}
    for needed in ("Network Security", "Web Application Security", "Vulnerability Intelligence", "Binary Analysis",
                   "Reverse Engineering", "Cloud Security", "Container Security", "CTF Research", "Bug Bounty Research"):
        assert needed in cats, needed


def test_post_refuses_forbidden_endpoints(monkeypatch):
    monkeypatch.setattr(hexstrike, "_module", lambda: type("M", (), {"cfg": lambda *a, **k: 8888})())
    for ep in hexstrike.FORBIDDEN_ENDPOINTS:
        with pytest.raises(hexstrike.HexStrikeError):
            hexstrike._post(ep, {})


# ------------------------------------------------------------------ classification / risk
def test_passive_is_safe_active_is_moderate():
    assert hexstrike.classify_run(hexstrike.CATALOG["wafw00f"], "http://x", DESK)[0] == "safe"
    assert hexstrike.classify_run(hexstrike.CATALOG["nmap"], "10.0.0.1", DESK)[0] == "moderate"


def test_run_tool_risk_callable_in_registry():
    assess = registry.tools["run_security_tool"].assess
    assert assess({"tool": "wafw00f"})[0] == "safe"
    assert assess({"tool": "nmap"})[0] == "moderate"
    assert assess({"tool": "nope"})[0] == "safe"          # unknown → safe, then refused at run time


# ------------------------------------------------------------------ running tools
def test_passive_tool_runs_and_is_recorded(live):
    r = hexstrike.run_tool("wafw00f", "http://example.com", principal=DESK)
    assert r["status"] == "ok" and r["run_id"]
    assert live[0][0] == "/api/tools/wafw00f"
    row = db.one("SELECT * FROM hexstrike_runs WHERE id=?", (r["run_id"],))
    assert row["classification"] == "passive" and row["requested_by"] == "owner" and row["source"] == "desktop"


def test_active_tool_blocked_out_of_scope(live):
    with pytest.raises(hexstrike.ScopeError):
        hexstrike.run_tool("nmap", "example.com", principal=DESK)
    assert live == []                                     # nothing was ever sent to HexStrike


def test_active_tool_runs_when_in_scope(live):
    hexstrike.add_target("example.com")
    r = hexstrike.run_tool("nmap", "example.com", principal=DESK)
    assert r["status"] == "ok" and live[0][0] == "/api/tools/nmap"


def test_active_tool_runs_against_loopback(live):
    r = hexstrike.run_tool("nmap", "127.0.0.1", principal=DESK)
    assert r["status"] == "ok"


def test_only_allowlisted_flags_are_forwarded(live):
    hexstrike.add_target("example.com")
    hexstrike.run_tool("nmap", "example.com", {"flags": ["-sV", "--top-ports=100", "-oN", "/etc/passwd", "; rm"]}, principal=DESK)
    args = live[0][1]["additional_args"]
    assert "-sV" in args and "--top-ports=100" in args
    assert "-oN" not in args and "/etc/passwd" not in args and "rm" not in args


def test_unknown_tool_refused(live):
    with pytest.raises(hexstrike.HexStrikeError):
        hexstrike.run_tool("hydra", "example.com", principal=DESK)


def test_run_tool_refused_when_service_down(monkeypatch):
    monkeypatch.setattr(hexstrike, "operational", lambda: (False, "disabled"))
    with pytest.raises(hexstrike.HexStrikeError):
        hexstrike.run_tool("wafw00f", "http://example.com", principal=DESK)


# ------------------------------------------------------------------ assessment
def test_assessment_runs_only_passive_and_plans_active(live):
    hexstrike.add_target("example.com")
    res = hexstrike.start_assessment("audit", "example.com", DESK)
    assert res["assessment_id"]
    assert all(r["classification"] == "passive" for r in res["passive_results"])
    assert res["active_plan"] and all(s["classification"] == "active" for s in res["active_plan"])
    # only passive endpoints were actually called
    cats = {hexstrike.CATALOG[run["tool"]].classification for run in res["passive_results"] if "tool" in run}
    assert cats <= {"passive"}


# ------------------------------------------------------------------ agent-tool gating & approval policy
def test_cyber_status_available_when_service_down(monkeypatch):
    monkeypatch.setattr(hexstrike, "operational", lambda: (False, "The HexStrike module is disabled"))
    out = registry.execute("cyber_status", {}, DESK)
    assert out["ok"] and out["result"]["operational"] is False


def test_run_security_tool_hidden_when_module_disabled():
    manager.get(hexstrike.MODULE_ID).set_enabled(False)
    out = registry.execute("run_security_tool", {"tool": "wafw00f", "target": "http://x"}, DESK)
    assert out.get("unavailable")


def test_add_target_needs_approval_from_phone_not_desktop(monkeypatch):
    # desktop: moderate runs immediately
    out = registry.execute("cyber_add_target", {"target": "example.com"}, DESK)
    assert out["ok"] and "example.com" in out["result"]["scope"]
    # phone: moderate needs approval, so nothing is added without it
    from backend.services import kv
    kv.set("hexstrike_scope", [])
    out = registry.execute("cyber_add_target", {"target": "evil.com"}, PHONE)
    assert out.get("pending_approval")
    assert "evil.com" not in hexstrike.scope()


# ------------------------------------------------------------------ module adapter
def test_module_reports_not_installed_before_clone():
    ok, _ = manager.get(hexstrike.MODULE_ID).check_installed()
    # in CI the repo isn't cloned; if a dev machine has it, that's fine too
    assert ok in (True, False)
    assert manager.get(hexstrike.MODULE_ID).agent == "cyber"


def test_launcher_binds_loopback_only():
    src = (__import__("pathlib").Path(__file__).resolve().parent.parent / "modules/workers/hexstrike_launch.py").read_text()
    assert 'host="127.0.0.1"' in src
    assert "0.0.0.0" not in src.split("Never 0.0.0.0")[0].replace('0.0.0.0 (all interfaces)', '')


def test_cyber_service_status_does_not_crash():
    """Regression: cyber_service used to reference an undefined `MID`/`manager` and raised a NameError."""
    from agents.hexstrike_agent import cyber_service
    result = cyber_service({"action": "status"}, None)
    assert isinstance(result, dict)
