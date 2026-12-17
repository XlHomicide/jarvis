"""Live security audit: a read-only check of the *running* system's security posture – auth coverage on its
own API routes, exposed secrets in tracked files, dependency CVEs, token/secrets file permissions and the
autonomy/protected-paths safety rules. Distinct from evolution/testing.py's ``security_scan``, which only
scans newly *generated* code before install.

Secret values are never included anywhere this writes to: report, history log or AI prompt – only the file,
line and which pattern matched (name only), the same rule core.intelligence.providers.redact already applies
to anything shown to the owner elsewhere. Anything not actually measured (no CVE scanner installed, etc.) is
reported as such rather than guessed, matching evolution/improvement.py's existing convention.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from core.config import ROOT_DIR, settings

_KEYISH = [
    ("OpenAI-style key", re.compile(r"sk-[A-Za-z0-9_\-]{8,}")),
    ("Anthropic key", re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}")),
    ("Google API key", re.compile(r"AIza[0-9A-Za-z_\-]{20,}")),
    ("Groq key", re.compile(r"gsk_[A-Za-z0-9]{16,}")),
    ("generic bearer token", re.compile(r"(?i:bearer)\s+[A-Za-z0-9._\-]{12,}")),
    ("private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
]
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", "dist"}


def _tracked_files() -> list[str]:
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT_DIR, capture_output=True, text=True, timeout=20).stdout
        return [l for l in out.splitlines() if l and not any(part in SKIP_DIRS for part in Path(l).parts)]
    except (OSError, subprocess.TimeoutExpired):
        return []


def exposed_secrets() -> list[dict]:
    """file:line and the matched pattern's NAME only – the matched text itself is never included."""
    findings = []
    for rel in _tracked_files():
        if Path(rel).suffix not in (".py", ".js", ".ts", ".json", ".yml", ".yaml", ".env", ".txt", ".cfg", ".ini", ".sh", ".md"):
            continue
        p = ROOT_DIR / rel
        try:
            if p.stat().st_size > 2_000_000:
                continue
            text = p.read_text(errors="ignore")
        except OSError:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            for name, pat in _KEYISH:
                if pat.search(line):
                    findings.append({"path": rel, "line": i, "pattern": name})
    return findings[:100]


def dependency_cves() -> dict:
    """pip-audit / npm audit if installed; otherwise honestly 'not measured' rather than guessed."""
    out = {"python": {"measured": False, "note": "pip-audit is not installed"}, "node": {"measured": False, "note": "npm audit not run"}}
    try:
        r = subprocess.run(["pip-audit", "--format", "json", "--progress-spinner", "off"], cwd=ROOT_DIR,
                          capture_output=True, text=True, timeout=120)
        if r.returncode in (0, 1):
            import json
            data = json.loads(r.stdout or "[]")
            deps = data if isinstance(data, list) else data.get("dependencies", [])
            vulns = [{"name": d.get("name"), "version": d.get("version"), "id": v.get("id")}
                     for d in deps for v in (d.get("vulns") or [])]
            out["python"] = {"measured": True, "vulnerabilities": vulns[:50], "count": len(vulns)}
    except (OSError, subprocess.TimeoutExpired, ValueError):
        pass
    pkg = ROOT_DIR / "web/frontend/package.json"
    if pkg.exists():
        try:
            r = subprocess.run(["npm", "audit", "--json"], cwd=pkg.parent, capture_output=True, text=True, timeout=120)
            import json
            data = json.loads(r.stdout or "{}")
            meta = data.get("metadata", {}).get("vulnerabilities", {})
            if meta:
                out["node"] = {"measured": True, "by_severity": meta, "count": sum(meta.values())}
        except (OSError, subprocess.TimeoutExpired, ValueError):
            pass
    return out


def token_permissions() -> list[dict]:
    """World/group-readable flags on files that hold real secrets."""
    paths = [settings.desktop_token_path, ROOT_DIR / "secrets"]
    out = []
    for p in paths:
        if not p.exists():
            continue
        targets = [p] if p.is_file() else [f for f in p.iterdir() if f.is_file()]
        for f in targets:
            mode = f.stat().st_mode & 0o777
            out.append({"path": str(f), "mode": oct(mode), "world_or_group_readable": bool(mode & 0o077)})
    return out


#: Routes that legitimately have no principal/local_only dependency, with why – checked here so they are a
#: deliberate, documented exception rather than something the audit just silently ignores.
KNOWN_PUBLIC_ROUTES = {
    "/api/health": "liveness probe, no owner data",
    "/api/auth/state": "tells an unauthenticated client whether setup/login is needed",
    "/api/auth/setup": "creates the first owner account – nothing to authenticate against yet",
    "/api/auth/login": "the login exchange itself",
    "/api/telephony/voice/{call_id}": "Twilio webhook – verified by telephony.verify()'s request signature, not a session",
    "/api/telephony/gather/{call_id}": "Twilio webhook – verified by telephony.verify()'s request signature, not a session",
    "/api/telephony/status/{call_id}": "Twilio webhook – verified by telephony.verify()'s request signature, not a session",
    "/api/telephony/audio/{name}": "short-lived generated audio Twilio fetches by URL, no owner data",
}


def route_auth_coverage() -> dict:
    """Every mounted /api/* route and whether it requires authentication – a route with no auth dependency
    and no documented reason in KNOWN_PUBLIC_ROUTES is a real finding (confirmed here, not assumed), not a
    newly-generated-code check."""
    from backend.api.app import app, local_only, principal
    AUTH_DEPS = {principal, local_only}
    unauthenticated, known_public = [], []
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/"):
            continue
        deps = {d.call for d in getattr(route.dependant, "dependencies", [])} if hasattr(route, "dependant") else set()
        if deps & AUTH_DEPS:
            continue
        if path in KNOWN_PUBLIC_ROUTES:
            known_public.append({"path": path, "reason": KNOWN_PUBLIC_ROUTES[path]})
        else:
            unauthenticated.append({"path": path, "methods": sorted(getattr(route, "methods", []) or [])})
    return {"checked": sum(1 for r in app.routes if getattr(r, "path", "").startswith("/api/")),
            "unauthenticated": unauthenticated, "known_public": known_public}


def run() -> dict:
    from evolution import autonomy, history
    secrets_found = exposed_secrets()
    perms = token_permissions()
    routes = route_auth_coverage()
    report = {
        "exposed_secrets": secrets_found,
        "dependency_cves": dependency_cves(),
        "token_permissions": perms,
        "route_auth_coverage": routes,
        "autonomy_mode": autonomy.policy(),
        "protected_paths": list(autonomy.PROTECTED_PATHS),
        "findings_summary": [],
    }
    if secrets_found:
        report["findings_summary"].append(f"{len(secrets_found)} secret-looking pattern(s) in tracked files – values never logged.")
    if any(p["world_or_group_readable"] for p in perms):
        report["findings_summary"].append("A secrets/token file is readable beyond the owner.")
    if routes["unauthenticated"]:
        report["findings_summary"].append(f"{len(routes['unauthenticated'])} API route(s) have no authentication dependency.")
    if not report["findings_summary"]:
        report["findings_summary"].append("Nothing found in these checks.")
    history.record("analysis", "Security audit: " + "; ".join(report["findings_summary"])[:280],
                   {"secrets": len(secrets_found), "unauthenticated_routes": len(routes["unauthenticated"])},
                   ref="security_audit", outcome="completed")
    return report
