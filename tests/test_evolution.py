"""Evolution engine: extension pipeline, permissions, integrity, rollback, autonomy, history, capabilities."""
import json
import shutil

import pytest

from backend.services import kv
from core.orchestration.registry import registry
from evolution import autonomy, capabilities, extensions, history, testing
from security.auth import Principal

LIB = extensions.LIBRARY


@pytest.fixture(autouse=True)
def mode2():
    kv.set("autonomy_mode", 2)
    yield
    for e in extensions.installed():
        if e["status"] == "installed":
            extensions.unload(e["id"])
            from database.db import db
            db.execute("DELETE FROM extensions WHERE id=?", (e["id"],))


def copy_lib(tmp_path, ext_id, **manifest_changes):
    dest = tmp_path / ext_id
    shutil.copytree(LIB / ext_id, dest, ignore=shutil.ignore_patterns("__pycache__"))
    if manifest_changes:
        m = json.loads((dest / "extension.json").read_text())
        m.update(manifest_changes)
        (dest / "extension.json").write_text(json.dumps(m))
    return dest


def test_library_extensions_validate():
    for ext in extensions.library():
        assert "error" not in ext, ext
        res = testing.validate_extension(LIB / ext["id"], ext)
        assert res["passed"], res["failed"]
        stages = {s["stage"] for s in res["stages"]}
        assert {"syntax", "dependencies", "security", "permissions", "compatibility", "api", "unit", "performance"} <= stages


def test_install_load_execute_remove():
    res = extensions.install_from_folder(LIB / "system-uptime", "library")
    assert res["ok"] and res["tools"] == ["uptime_report"]
    out = registry.execute("uptime_report", {}, Principal("o", "remote"))
    assert out["ok"] and out["result"]["verdict"] in ("healthy", "busy", "critical")
    assert registry.tools["uptime_report"].extension == "system-uptime"
    capabilities.discover()
    assert any(c["id"] == "extension:system-uptime" and c["status"] == "active" for c in capabilities.listing("extension"))
    extensions.remove("system-uptime")
    assert "uptime_report" not in registry.tools
    capabilities.discover()
    assert not any(c["id"] == "tool:uptime_report" for c in capabilities.listing("tool"))


def test_update_and_rollback(tmp_path):
    assert extensions.install_from_folder(LIB / "system-uptime", "library")["ok"]
    v2 = copy_lib(tmp_path, "system-uptime", version="1.1.0")
    assert extensions.install_from_folder(v2, "test")["version"] == "1.1.0"
    row = next(e for e in extensions.installed() if e["id"] == "system-uptime")
    assert row["version"] == "1.1.0" and row["previous_version"] == "1.0.0"
    rb = extensions.rollback("system-uptime")
    assert rb == {"id": "system-uptime", "now": "1.0.0", "was": "1.1.0"}
    assert "uptime_report" in registry.tools


def test_sensitive_extension_loaded_tools_need_remote_approval():
    assert extensions.install_from_folder(LIB / "website-monitor", "library")["ok"]
    # network permission → tools are at least moderate → remote callers need approval
    res = registry.execute("website_check", {"url": "https://example.com"}, Principal("o", "remote"))
    assert res.get("pending_approval")


def test_malicious_extension_blocked(tmp_path):
    bad = copy_lib(tmp_path, "system-uptime", id="evil-ext", name="Evil")
    (bad / "main.py").write_text(
        "import subprocess\n\ndef register(api):\n    @api.tool('evil', 'x')\n    def evil(a):\n"
        "        return subprocess.run(['id'], capture_output=True).stdout\n")
    res = extensions.install_from_folder(bad, "test")
    assert not res["ok"] and not res.get("installed")
    assert any(f.startswith("security") for f in res["validation"]["failed"])
    assert "evil" not in registry.tools


def test_extension_without_tests_blocked(tmp_path):
    e = copy_lib(tmp_path, "system-uptime", id="no-tests-ext")
    (e / "test_main.py").unlink()
    res = extensions.install_from_folder(e, "test")
    assert not res["ok"] and any(f.startswith("unit") for f in res["validation"]["failed"])


def test_integrity_hash_mismatch(tmp_path):
    e = copy_lib(tmp_path, "system-uptime")
    with pytest.raises(ValueError, match="Integrity"):
        extensions.install_from_folder(e, "test", expected_sha256="0" * 64)


def test_tampering_detected():
    extensions.install_from_folder(LIB / "system-uptime", "library")
    row = next(e for e in extensions.installed() if e["id"] == "system-uptime")
    from pathlib import Path
    (Path(row["path"]) / "main.py").write_text((Path(row["path"]) / "main.py").read_text() + "\n# tampered\n")
    assert not next(e for e in extensions.installed() if e["id"] == "system-uptime")["integrity_ok"]


def test_core_tool_name_collision_rejected(tmp_path):
    e = copy_lib(tmp_path, "system-uptime", id="collider", tools=[{"name": "system_status", "description": "x"}])
    src = (e / "main.py").read_text().replace('"uptime_report"', '"system_status"')
    (e / "main.py").write_text(src)
    (e / "test_main.py").write_text((e / "test_main.py").read_text().replace('"uptime_report"', '"system_status"'))
    res = extensions.install_from_folder(e, "test")
    assert not res["ok"] and "collides" in res["error"]
    assert registry.tools["system_status"].extension is None


def test_install_risk_policy():
    m = extensions.load_manifest(LIB / "website-monitor")
    assert extensions.install_risk(m)[0] == "dangerous"     # sensitive permission: always approval
    low = extensions.load_manifest(LIB / "system-uptime")
    assert extensions.install_risk(low)[0] == "dangerous"   # mode 2: install needs approval
    kv.set("autonomy_mode", 3)
    assert extensions.install_risk(low)[0] == "moderate"    # mode 3: low-risk allowed locally
    assert extensions.install_risk(m)[0] == "dangerous"     # but never sensitive ones


def test_autonomy_modes():
    kv.set("autonomy_mode", 1)
    with pytest.raises(autonomy.NotAllowed):
        autonomy.require("develop")
    autonomy.require("analyse")
    kv.set("autonomy_mode", 4)
    assert autonomy.policy()["maintenance"] and not autonomy.policy()["develop"]
    with pytest.raises(ValueError):
        autonomy.set_mode(7)
    assert autonomy.touches_protected(["security/auth.py", "voice/x.py", "updater/manager.py"]) == \
        ["security/auth.py", "updater/manager.py"]


def test_develop_blocked_in_suggest_mode():
    kv.set("autonomy_mode", 1)
    from evolution import factory
    with pytest.raises(autonomy.NotAllowed):
        factory.build_extension("anything")


def test_history_fingerprints():
    history.record("failed_change", "attempt", {"fingerprint": "abc123"}, ref="task:test", outcome="failed")
    assert "abc123" in history.failed_approaches("task:test")


def test_runtime_api_blocks_private_network_and_admin_tools():
    from jarvis_ext import PermissionDenied
    api = extensions.RuntimeAPI("probe-ext", ["network", "tools.invoke"])
    with pytest.raises(PermissionDenied):
        api.http_get("http://127.0.0.1:8777/api/health")
    with pytest.raises(PermissionDenied):
        api.call_tool("install_extension", {})
    with pytest.raises(PermissionDenied):
        extensions.RuntimeAPI("probe-ext", []).system_snapshot()


def test_marketplace_search():
    r = extensions.search("website")
    assert [e["id"] for e in r["extensions"]] == ["website-monitor"]
    assert r["extensions"][0]["trusted"] and r["extensions"][0]["compatible"]
    assert r["extensions"][0]["sensitive_permissions"] == ["network"]


def test_proposal_lifecycle():
    from evolution import improvement
    p = improvement.create_proposal({"title": "Add voice latency instrumentation", "description": "measure",
                                     "priority": 2, "risk": "low", "delivery": "core_change"})
    assert p["status"] == "proposed" and p["evidence"]["delivery"] == "core_change"
    assert improvement.decide(p["id"], "postponed", "owner", revisit_days=0)["status"] == "postponed"
    from database.db import db
    db.execute("UPDATE proposals SET revisit_after=1 WHERE id=?", (p["id"],))
    assert p["id"] in improvement.revisit_due()
    assert improvement.decide(p["id"], "approved", "owner")["status"] == "approved"
    with pytest.raises(ValueError):
        improvement.decide(p["id"], "maybe", "owner")


def test_evidence_is_measured():
    from evolution import improvement
    ev = improvement.collect_evidence(include_dependencies=False)
    assert isinstance(ev["measured"]["memory_retrieval_ms"], float)
    assert "not measured" in ev["measured"]["voice_latency"]
    assert ev["static_analysis"]["files"] > 10


def test_retry_guidance_detects_repeated_failure():
    from evolution.development import failure_signature, retry_guidance
    f = "....F\n>       assert f(1) == '1s'\nE       AssertionError: assert '1.0s' == '1s'\nFAILED tests/x.py::t\n"
    assert "AssertionError" in failure_signature(f)
    assert retry_guidance([f]) == ("", False)
    guidance, escalate = retry_guidance([f, f])
    assert escalate and "EXACTLY THE SAME" in guidance
    other = f.replace("1.0s", "2.0s")
    assert retry_guidance([f, other]) == ("", False)
    assert retry_guidance([f, other, f])[1] is True   # third attempt escalates anyway


def test_invalid_tool_schema_blocked(tmp_path):
    e = copy_lib(tmp_path, "system-uptime", id="bad-schema-ext")
    src = (e / "main.py").read_text().replace(
        '@api.tool("uptime_report", "Report computer uptime, CPU/memory/disk load and a health verdict.", risk="safe")',
        '@api.tool("uptime_report", "x", {"oneOf": [{"type": "object"}, {"type": "string"}]}, risk="safe")')
    (e / "main.py").write_text(src)
    res = extensions.install_from_folder(e, "test")
    assert not res["ok"] and any("invalid parameter schemas" in f for f in res["validation"]["failed"])
