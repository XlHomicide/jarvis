"""Threat Intelligence Centre – IOC analysis, CVE lookup, reputation and rule management.

These tests pin: IOC extraction/classification (incl. defanged forms), that reputation is honest when no key is
configured and never fabricates a verdict, CVE id validation and the public-lookup fallback, YARA/Sigma rule
validation and storage, and that every result carries the "a match is not proof" framing. No network call is made
(the HTTP helpers are mocked)."""
import pytest

from core import threatintel as ti
from database.db import db
from security.auth import Principal

DESK = Principal(username="owner", client="desktop")


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    db.execute("DELETE FROM threat_rules")
    # no reputation keys unless a test sets them
    monkeypatch.setattr(ti, "_key", lambda name: None)
    yield


# ------------------------------------------------------------------ IOC extraction
def test_extract_and_refang():
    text = ("Contact evil at bad@phish.test, C2 at 1[.]2[.]3[.]4 and hxxps://malware[.]example/x "
            "hash 44d88612fea8a8f36de82e1278abb02f CVE-2024-3094")
    r = ti.extract_iocs(text)
    ind = r["indicators"]
    assert "1.2.3.4" in ind.get("ipv4", [])
    assert any("malware.example" in u for u in ind.get("url", []))
    assert "44d88612fea8a8f36de82e1278abb02f" in ind.get("md5", [])
    assert any(c.upper() == "CVE-2024-3094" for c in ind.get("cve", []))
    assert "bad@phish.test" in ind.get("email", [])
    assert "not" in r["note"].lower()                       # "NOT evidence of malicious activity"


def test_classify():
    assert ti.classify("8.8.8.8") == "ipv4"
    assert ti.classify("example.com") == "domain"
    assert ti.classify("hxxp://a[.]b/c") == "url"
    assert ti.classify("44d88612fea8a8f36de82e1278abb02f") == "md5"
    assert ti.classify("not an ioc!!") == "unknown"


# ------------------------------------------------------------------ reputation honesty
def test_reputation_no_key_is_honest():
    r = ti.reputation("8.8.8.8")
    assert r["available"] is False and "configure" in r["result"].lower()
    assert not any(r["sources_configured"].values())
    assert "proof" in r["note"].lower()


def test_reputation_unknown_indicator_refused():
    with pytest.raises(ti.ThreatError):
        ti.reputation("this is not an indicator")


def test_reputation_uses_key_when_present(monkeypatch):
    monkeypatch.setattr(ti, "_key", lambda name: "VT_KEY" if name == "virustotal_key" else None)
    monkeypatch.setattr(ti, "_reputation_lookup", lambda kind, ind, src: {"virustotal": {"malicious": 0}})
    r = ti.reputation("example.com")
    assert r["available"] and r["result"]["virustotal"]["malicious"] == 0


# ------------------------------------------------------------------ CVE
def test_cve_validates_id():
    with pytest.raises(ti.ThreatError):
        ti.cve("not-a-cve")


def test_cve_lookup_parses(monkeypatch):
    monkeypatch.setattr(ti, "_get_json", lambda url: {"summary": "bad bug", "cvss": 9.8,
                                                      "references": ["https://x"], "Published": "2024"})
    r = ti.cve("CVE-2024-3094")
    assert r["cve"] == "CVE-2024-3094" and r["cvss"] == 9.8 and r["source"] == "CIRCL"


def test_cve_lookup_falls_back_when_unreachable(monkeypatch):
    monkeypatch.setattr(ti, "_get_json", lambda url: None)
    r = ti.cve("CVE-2024-3094")
    assert r["source"] is None and "investigate_cve" in r["note"]


# ------------------------------------------------------------------ rules
def test_yara_and_sigma_rule_validation_and_store():
    y = ti.add_rule("yara", "evil", 'rule evil { strings: $a = "x" condition: $a }', DESK)
    assert y["rule_id"] and y["kind"] == "yara"
    s = ti.add_rule("sigma", "susp", "title: x\ndetection:\n  sel:\n    a: b\n  condition: sel", DESK)
    assert s["kind"] == "sigma"
    assert len(ti.rules()) == 2 and len(ti.rules("yara")) == 1
    with pytest.raises(ti.ThreatError):
        ti.add_rule("yara", "broken", "rule broken {", DESK)       # unbalanced braces
    with pytest.raises(ti.ThreatError):
        ti.add_rule("sigma", "broken", "just some text", DESK)     # no detection:
    with pytest.raises(ti.ThreatError):
        ti.add_rule("other", "x", "y", DESK)                       # bad kind


def test_rule_delete():
    r = ti.add_rule("yara", "x", "rule x { condition: true }", DESK)
    assert ti.delete_rule(r["rule_id"]) is True
    with pytest.raises(ti.ThreatError):
        ti.delete_rule(r["rule_id"])


# ------------------------------------------------------------------ registry wiring
def test_threat_tools_registered_safe():
    from core.orchestration.registry import registry
    for name in ("ti_extract_iocs", "ti_cve", "ti_reputation", "ti_add_rule", "ti_rules", "ti_status"):
        assert name in registry.tools and registry.tools[name].assess({})[0] == "safe"
