"""Live security audit (evolution/security_audit.py): finds a route with no auth dependency, never leaks a
matched secret's actual text, and reports CVE scanning honestly as not-measured when no scanner is installed."""
import os

from evolution import security_audit as sa


def test_route_auth_coverage_flags_a_genuinely_unauthenticated_route():
    from fastapi import FastAPI
    import backend.api.app as real_app
    app = FastAPI()

    @app.get("/api/devices/oops")
    def oops():
        return {}

    @app.get("/api/devices/ok")
    def ok(p=real_app.Auth):
        return {}

    orig = real_app.app
    try:
        real_app.app = app
        r = sa.route_auth_coverage()
    finally:
        real_app.app = orig
    paths = {u["path"] for u in r["unauthenticated"]}
    assert "/api/devices/oops" in paths
    assert "/api/devices/ok" not in paths


def test_known_public_routes_are_not_findings():
    r = sa.route_auth_coverage()
    assert all(u["path"] not in sa.KNOWN_PUBLIC_ROUTES for u in r["unauthenticated"])
    assert {k["path"] for k in r["known_public"]} <= set(sa.KNOWN_PUBLIC_ROUTES)


def test_exposed_secrets_never_include_the_matched_text(tmp_path, monkeypatch):
    fake_root = tmp_path
    (fake_root / "config.py").write_text("OPENAI_KEY = 'sk-THISISASECRETVALUE12345'\n")
    monkeypatch.setattr(sa, "ROOT_DIR", fake_root)
    monkeypatch.setattr(sa, "_tracked_files", lambda: ["config.py"])
    findings = sa.exposed_secrets()
    assert findings and findings[0]["pattern"] == "OpenAI-style key" and findings[0]["path"] == "config.py"
    assert all("sk-THISISASECRETVALUE12345" not in str(v) for f in findings for v in f.values())


def test_dependency_cves_reports_not_measured_when_no_scanner(monkeypatch):
    import subprocess
    def boom(*a, **k):
        raise FileNotFoundError("pip-audit not found")
    monkeypatch.setattr(subprocess, "run", boom)
    out = sa.dependency_cves()
    assert out["python"]["measured"] is False
    assert "not" in out["python"]["note"].lower()


def test_run_report_never_contains_a_real_secret_value(monkeypatch):
    os.environ["OPENAI_API_KEY"] = ""  # real key stripped for tests (conftest.py); belt and braces here too
    report = sa.run()
    blob = str(report)
    assert "sk-" not in blob or all("sk-" in str(f.get("pattern", "")) is False for f in report["exposed_secrets"])
    for f in report["exposed_secrets"]:
        assert set(f.keys()) == {"path", "line", "pattern"}  # never a 'text' or 'value' field
