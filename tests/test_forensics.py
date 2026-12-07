"""Digital Forensics Centre – read-only examination with chain-of-custody.

These tests pin the guarantees: examinations are read-only and confined to the home directory (paths outside are
refused), hashing/identify/strings are correct, directory integrity baselines detect change, and the evidence/case
workflow records a SHA-256 at collection time. No original file is ever modified."""
import hashlib

import pytest

from core import forensics
from database.db import db
from security.auth import Principal

DESK = Principal(username="owner", client="desktop")


@pytest.fixture(autouse=True)
def clean():
    db.execute("DELETE FROM forensics_evidence")
    db.execute("DELETE FROM forensics_cases")
    db.execute("DELETE FROM forensics_baselines")
    yield


@pytest.fixture
def sample(tmp_path, monkeypatch):
    # make home the tmp dir so paths are allowed, and create a file under it
    monkeypatch.setattr(forensics, "_home", lambda: tmp_path.resolve())
    f = tmp_path / "evidence.txt"
    f.write_bytes(b"hello forensics\x00\x01BINARYmarker")
    return f


# ------------------------------------------------------------------ path safety
def test_paths_outside_home_refused(sample, tmp_path):
    with pytest.raises(forensics.ForensicsError):
        forensics.hashes("/etc/passwd")
    with pytest.raises(forensics.ForensicsError):
        forensics.hashes(str(tmp_path / "does-not-exist"))


# ------------------------------------------------------------------ examinations
def test_hashes_match_hashlib(sample):
    data = sample.read_bytes()
    r = forensics.hashes(str(sample))
    assert r["sha256"] == hashlib.sha256(data).hexdigest()
    assert r["md5"] == hashlib.md5(data).hexdigest() and r["size"] == len(data)
    # original untouched
    assert sample.read_bytes() == data


def test_strings_extracts_printable(sample):
    r = forensics.strings(str(sample), min_len=5)
    assert "hello forensics" in r["strings"] and "BINARYmarker" in r["strings"]


def test_identify_returns_type(sample):
    r = forensics.identify(str(sample))
    assert "type" in r and "mime" in r and r["size"] > 0


# ------------------------------------------------------------------ integrity
def test_baseline_then_verify_detects_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(forensics, "_home", lambda: tmp_path.resolve())
    (tmp_path / "a.txt").write_text("one")
    (tmp_path / "b.txt").write_text("two")
    forensics.baseline(str(tmp_path))
    v = forensics.verify(str(tmp_path))
    assert v["intact"]
    (tmp_path / "a.txt").write_text("CHANGED")
    (tmp_path / "c.txt").write_text("new")
    (tmp_path / "b.txt").unlink()
    v2 = forensics.verify(str(tmp_path))
    assert "a.txt" in v2["changed"] and "c.txt" in v2["added"] and "b.txt" in v2["removed"]
    assert not v2["intact"]


# ------------------------------------------------------------------ cases / evidence
def test_case_evidence_chain_of_custody_and_report(sample):
    c = forensics.create_case("Laptop image", DESK, notes="seized 2026")
    cid = c["id"]
    full = forensics.add_evidence(cid, str(sample), DESK, note="from Downloads")
    ev = full["evidence"][0]
    assert ev["sha256"] == hashlib.sha256(sample.read_bytes()).hexdigest()
    assert ev["size"] == sample.stat().st_size
    rep = forensics.report(cid)
    assert "Laptop image" in rep and "chain of custody" in rep.lower() and ev["sha256"] in rep


# ------------------------------------------------------------------ registry: all forensic tools are read-only/safe
def test_forensic_tools_registered_safe():
    from core.orchestration.registry import registry
    for name in ("forensic_hash", "forensic_identify", "forensic_metadata", "forensic_strings", "forensic_scan",
                 "forensic_verify", "forensic_report"):
        assert name in registry.tools and registry.tools[name].assess({})[0] == "safe"
