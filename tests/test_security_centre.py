"""Security Centre: findings are measured and honest, fixes are privileged and never automatic, essential services
are protected, the timeline hides JARVIS's own probes, and the audit log filters correctly."""
import pytest

import agents  # noqa: F401
from core import security_centre as sc
from core.orchestration.registry import registry
from security.auth import Principal

DESK = Principal(username="owner", client="desktop")
PHONE = Principal(username="owner", client="remote")


def test_overview_shape_and_score():
    o = sc.overview(fresh=True)
    assert 0 <= o["score"] <= 100 and o["findings"]
    assert all(f["status"] in ("risk", "warn", "info", "ok", "accepted") for f in o["findings"])
    assert any(f["area"] == "JARVIS" and "listens" in f["title"] or "reachable" in f["title"] for f in o["findings"])
    order = [f["status"] for f in o["findings"]]
    rank = {"risk": 0, "warn": 1, "accepted": 2, "info": 3, "ok": 4}
    assert order == sorted(order, key=rank.get)


def test_exposed_ssh_with_passwords_is_a_risk_with_an_approved_fix(monkeypatch):
    from core.computer_control import network as net
    monkeypatch.setattr(net, "connections", lambda: {"listening": [{"port": 8777, "reachable_from": "this computer only", "proto": "tcp"}],
                                                      "exposed": [{"port": 22, "program": "sshd", "reachable_from": "all networks", "proto": "tcp"}]})
    monkeypatch.setattr(net, "tailscale", lambda max_age=0: {"installed": True, "funnel": False, "note": ""})
    monkeypatch.setattr(sc, "ssh_config", lambda: {"running": True, "root_login": "prohibit-password", "password_login": "yes", "port": "22", "config_readable": True})
    o = sc.overview(fresh=True)
    f = next(x for x in o["findings"] if "SSH" in x["title"] and "reachable" in x["title"])
    assert f["status"] == "risk" and f["fix"]["tool"] == "security_disable_service" and f["fix"]["args"] == {"name": "ssh"}


def test_fixes_are_privileged_and_never_automatic():
    for n in ("security_disable_service", "security_fix_permissions"):
        assert registry.tools[n].risk == "dangerous"
    assert registry.tools["security_disable_service"].local_approval_only is True
    r = registry.execute("security_disable_service", {"name": "ssh"}, DESK)
    assert r.get("pending_approval")                                 # even from the desktop it waits for the owner
    from database.db import db
    db.execute("UPDATE approvals SET status='denied' WHERE id=?", (r["approval_id"],))
    for n in ("security_overview", "security_events", "audit_log"):
        assert registry.tools[n].risk == "safe"


@pytest.mark.parametrize("name", ["tailscaled", "NetworkManager", "dbus.service"])
def test_essential_services_protected(name, monkeypatch):
    monkeypatch.setattr(sc, "_run", lambda *a, **k: pytest.fail("must not run systemctl"))
    with pytest.raises(PermissionError):
        sc.disable_service(name)


@pytest.mark.parametrize("bad", ["--now", "a b", "x;reboot", ""])
def test_invalid_service_names(bad, monkeypatch):
    monkeypatch.setattr(sc, "_run", lambda *a, **k: pytest.fail("must not run systemctl"))
    with pytest.raises(ValueError):
        sc.disable_service(bad)


def test_sudo_probe_hidden_from_timeline(monkeypatch):
    monkeypatch.setattr(sc, "_journal", lambda args, since="-7d": [
        "1796567434.1 kali sudo[1]:     kali : PWD=/x ; USER=root ; COMMAND=/usr/bin/true",
        "1796567435.1 kali sudo[2]:     kali : PWD=/x ; USER=root ; COMMAND=/usr/bin/apt update"])
    ev = sc.sudo_events()
    assert [e["command"] for e in ev] == ["/usr/bin/apt update"]


def test_fix_permissions(tmp_path, monkeypatch):
    f = tmp_path / "secret"; f.write_text("x"); f.chmod(0o644)
    monkeypatch.setattr(sc, "file_permissions", lambda: [{"path": str(f), "mode": "0o644", "ok": False}])
    assert sc.fix_permissions()["made_owner_only"] == [str(f)] and oct(f.stat().st_mode & 0o777) == "0o600"


def test_audit_filters():
    from security.policy import audit
    audit(DESK, "unit_test_action", {"k": "needle-xyz"}, "ok", None, "security", "moderate")
    rows = sc.audit(10, risk="moderate", q="needle-xyz")
    assert rows and rows[0]["action"] == "unit_test_action"
    assert not sc.audit(10, risk="dangerous", q="needle-xyz")


def test_endpoints():
    from fastapi.testclient import TestClient
    from backend.api.app import app
    from core.config import settings
    h = {"Authorization": f"Bearer {settings.desktop_token}"}
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        assert "score" in c.get("/api/security/overview", headers=h).json()
        assert isinstance(c.get("/api/security/events", headers=h).json(), list)
        assert isinstance(c.get("/api/security/audit?risk=safe", headers=h).json(), list)
        assert c.get("/api/security/overview").status_code == 401


def test_accepted_finding_stays_listed_but_not_scored(monkeypatch):
    from core.computer_control import network as net
    monkeypatch.setattr(net, "connections", lambda: {"listening": [], "exposed": [{"port": 80, "program": "nginx", "reachable_from": "all networks", "proto": "tcp"}]})
    monkeypatch.setattr(net, "tailscale", lambda max_age=0: {"installed": False})
    before = sc.overview(fresh=True)
    f = next(x for x in before["findings"] if x["key"] == "port-80")
    assert f["status"] == "warn"
    try:
        sc.accept("port-80", "serves my website")
        after = sc.overview(fresh=True)
        g = next(x for x in after["findings"] if x["key"] == "port-80")
        assert g["status"] == "accepted" and g["accepted_reason"] == "serves my website" and after["score"] == before["score"] + 5
    finally:
        sc.unaccept("port-80")
    with pytest.raises(ValueError):
        sc.accept("port-80", " ")
    assert registry.tools["security_accept_finding"].risk == "moderate"
