"""Module discovery: find every dependency manifest in the JARVIS tree, check it against the REAL environment, install
what is missing, verify by actually importing/resolving, and keep a rollback snapshot.

* Python manifests: requirements*.txt, pyproject.toml ([project].dependencies), setup.py (install_requires, parsed
  statically – never executed).  npm manifests: package.json (+ package-lock.json presence).
* A dependency is only "verified" when an import (Python) or require.resolve (Node) succeeds in the target environment.
  "installed" without verification is reported as such, never as ready.
* Installs never run third-party code unseen: npm runs with --ignore-scripts (packages that declare install scripts are
  listed); module-specific install scripts (install.sh, setup.sh…) are listed and shown, never auto-executed.
* .env and existing configuration are never read or modified.
"""
from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
import threading
import time
import tomllib
import uuid
from importlib import metadata
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.version import InvalidVersion, Version

from core.config import ROOT_DIR
from core.events import bus
from database.db import db, now

SCAN_DIRS = ["agents", "backend", "core", "extensions", "modules", "voice", "desktop", "web", "evolution", "security", "."]
SKIP = {".venv", "node_modules", "__pycache__", ".git", ".jarvis-test-data", ".pytest_cache", "vendor"}
INSTALL_SCRIPTS = ("install.sh", "setup.sh", "install.py", "bootstrap.sh")
PY_MANIFESTS = ("requirements.txt", "pyproject.toml", "setup.py")
JOBS: dict[str, dict] = {}


def _schema() -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS module_installs (
        id INTEGER PRIMARY KEY, manifest TEXT NOT NULL, ecosystem TEXT, action TEXT NOT NULL, packages TEXT,
        ok INTEGER, verified INTEGER, log TEXT, snapshot TEXT, rolled_back INTEGER DEFAULT 0, at REAL NOT NULL)""")


# ------------------------------------------------------------------ discovery
def _manifests() -> list[Path]:
    found: list[Path] = []
    for d in SCAN_DIRS:
        base = ROOT_DIR / d
        if not base.is_dir():
            continue
        it = base.glob("*") if d == "." else base.rglob("*")
        for p in it:
            if not p.is_file() or any(x in SKIP for x in p.relative_to(ROOT_DIR).parts):
                continue
            if p.name in PY_MANIFESTS or p.name == "package.json" or (p.name.startswith("requirements") and p.suffix == ".txt"):
                if p not in found:
                    found.append(p)
    return sorted(found)


def _py_deps(path: Path) -> tuple[list[str], str | None]:
    """(requirement strings, requires-python)."""
    text = path.read_text(errors="replace")
    if path.name == "pyproject.toml":
        proj = tomllib.loads(text).get("project", {})
        return list(proj.get("dependencies", [])), proj.get("requires-python")
    if path.name == "setup.py":
        reqs: list[str] = []
        try:
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, ast.keyword) and node.arg == "install_requires":
                    reqs = list(ast.literal_eval(node.value))
        except (SyntaxError, ValueError):
            pass
        return reqs, None
    reqs = []
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if line and not line.startswith(("-", "git+", "http")):
            reqs.append(line)
    return reqs, None


def _installed_py(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def _import_names(dist: str) -> list[str]:
    try:
        d = metadata.distribution(dist)
    except metadata.PackageNotFoundError:
        return []
    top = (d.read_text("top_level.txt") or "").split()
    if top:
        return top
    names = {f.parts[0] for f in (d.files or []) if f.suffix == ".py" and not f.parts[0].endswith((".dist-info", ".data"))}
    return sorted(n.removesuffix(".py") for n in names)


def _verify_py(dist: str) -> tuple[bool, str]:
    names = [n for n in _import_names(dist) if not n.startswith("_")]
    if not names:
        return False, "package has no importable module to test"
    r = subprocess.run([sys.executable, "-c", f"import importlib; importlib.import_module({names[0]!r})"],
                       capture_output=True, text=True, timeout=120)
    return r.returncode == 0, ("import ok" if r.returncode == 0 else (r.stderr.strip().splitlines() or ["import failed"])[-1])


def _check_py(path: Path) -> dict:
    reqs, requires_python = _py_deps(path)
    deps = []
    for r in reqs:
        try:
            req = Requirement(r)
        except InvalidRequirement as exc:
            deps.append({"name": r, "spec": "", "status": "invalid", "detail": str(exc)})
            continue
        if req.marker and not req.marker.evaluate():
            continue
        inst = _installed_py(req.name)
        if inst is None:
            st, detail = "missing", "not installed"
        elif req.specifier and not req.specifier.contains(Version(inst), prereleases=True):
            st, detail = "incompatible", f"installed {inst} does not satisfy {req.specifier}"
        else:
            ok, why = _verify_py(req.name)
            st, detail = ("verified", f"{inst} – {why}") if ok else ("unverified", f"{inst} installed but {why}")
        deps.append({"name": req.name, "spec": str(req.specifier), "requirement": r, "installed": inst, "status": st, "detail": detail})
    out = {"deps": deps}
    if requires_python:
        from packaging.specifiers import SpecifierSet
        ok = Version(f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}") in SpecifierSet(requires_python)
        out["python"] = {"required": requires_python, "running": sys.version.split()[0], "compatible": ok}
    return out


def _check_npm(path: Path) -> dict:
    d = path.parent
    pkg = json.loads(path.read_text())
    deps = []
    scripts_pkgs = []
    for section in ("dependencies", "devDependencies"):
        for name, spec in (pkg.get(section) or {}).items():
            pj = d / "node_modules" / name / "package.json"
            if not pj.exists():
                deps.append({"name": name, "spec": spec, "dev": section == "devDependencies", "status": "missing", "detail": "not installed"})
                continue
            meta = json.loads(pj.read_text())
            r = subprocess.run(["node", "-e", f"require.resolve({name!r}, {{paths:[process.cwd()]}})"], cwd=d, capture_output=True, text=True, timeout=60)
            if (meta.get("scripts") or {}).keys() & {"preinstall", "install", "postinstall"}:
                scripts_pkgs.append(name)
            deps.append({"name": name, "spec": spec, "dev": section == "devDependencies", "installed": meta.get("version"),
                         "status": "verified" if r.returncode == 0 else "unverified",
                         "detail": f"{meta.get('version')} resolves" if r.returncode == 0 else (r.stderr.strip().splitlines() or ["cannot resolve"])[-1]})
    return {"deps": deps, "has_lockfile": (d / "package-lock.json").exists(), "packages_with_install_scripts": scripts_pkgs}


def scan() -> dict:
    """Every manifest in the tree with a real status for each dependency, plus adapters/extensions/install scripts."""
    manifests = []
    for p in _manifests():
        rel = str(p.relative_to(ROOT_DIR))
        try:
            eco, res = ("npm", _check_npm(p)) if p.name == "package.json" else ("python", _check_py(p))
        except Exception as exc:                       # never hide a broken manifest
            manifests.append({"path": rel, "ecosystem": "?", "error": f"{type(exc).__name__}: {exc}", "deps": [], "summary": {}})
            continue
        counts: dict[str, int] = {}
        for dep in res["deps"]:
            counts[dep["status"]] = counts.get(dep["status"], 0) + 1
        manifests.append({"path": rel, "ecosystem": eco, **res, "summary": counts,
                          "ready": all(x["status"] == "verified" for x in res["deps"])})
    scripts = [str(p.relative_to(ROOT_DIR)) for p in ROOT_DIR.rglob("*") if p.name in INSTALL_SCRIPTS
               and not any(x in SKIP for x in p.relative_to(ROOT_DIR).parts)]
    from modules.manager import manager
    adapters = [{"id": mid, "name": m.name, "enabled": m.enabled, "status": (manager._health.get(mid) or {}).get("status", "unchecked"),
                 "installable": m.install_plan().get("supported", False)} for mid, m in manager.modules.items()]
    ext = []
    for e in (ROOT_DIR / "extensions").rglob("extension.json"):
        try:
            ext.append({"path": str(e.parent.relative_to(ROOT_DIR)), **{k: json.loads(e.read_text()).get(k) for k in ("id", "name", "version")}})
        except ValueError:
            ext.append({"path": str(e.parent.relative_to(ROOT_DIR)), "error": "extension.json is not valid JSON"})
    return {"scanned_at": time.time(), "manifests": manifests, "adapters": adapters, "extensions": ext,
            "install_scripts_found": scripts,
            "install_scripts_note": "Module install scripts are listed for you to read; JARVIS never runs them automatically.",
            "python": sys.version.split()[0]}


def read_script(rel: str) -> str:
    p = (ROOT_DIR / rel).resolve()
    if ROOT_DIR not in p.parents or p.name not in INSTALL_SCRIPTS:
        raise ValueError("Only listed install scripts can be viewed.")
    return p.read_text(errors="replace")[:20000]


# ------------------------------------------------------------------ install / rollback
def _run_job(manifest: str, action: str, worker) -> dict:
    jid = uuid.uuid4().hex[:10]
    job = {"id": jid, "manifest": manifest, "action": action, "status": "running", "log": [], "started": time.time()}
    JOBS[jid] = job

    def progress(line: str) -> None:
        job["log"] = (job["log"] + [line])[-500:]
        bus.publish("discovery.job", {"id": jid, "manifest": manifest, "line": line})

    def run():
        try:
            job["result"] = worker(progress)
            job["status"] = "done" if job["result"].get("ok", True) else "failed"
            job["error"] = job["result"].get("error")
        except Exception as exc:                        # reported with the real error, never swallowed
            job["status"], job["error"] = "failed", f"{type(exc).__name__}: {exc}"
            progress(f"FAILED: {job['error']}")
        job["finished"] = time.time()
        bus.publish("discovery.job", {"id": jid, "manifest": manifest, "status": job["status"], "error": job.get("error")})
    threading.Thread(target=run, name=f"discovery-{jid}", daemon=True).start()
    return {"job_id": jid}


def _stream(argv: list[str], progress, cwd: Path | None = None, timeout: int = 1800) -> tuple[int, str]:
    progress("$ " + " ".join(argv))
    p = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    tail: list[str] = []
    t0 = time.time()
    for line in p.stdout:                               # type: ignore[union-attr]
        line = line.rstrip()
        tail = (tail + [line])[-30:]
        if line:
            progress(line[:300])
        if time.time() - t0 > timeout:
            p.kill()
            return 124, f"timed out after {timeout}s"
    return p.wait(), "\n".join(tail)


def install(manifest_rel: str, only: list[str] | None = None) -> dict:
    """Install the missing/incompatible dependencies of one manifest, verify each, record history + rollback data."""
    _schema()
    path = (ROOT_DIR / manifest_rel).resolve()
    if ROOT_DIR not in path.parents or path not in _manifests():
        raise ValueError("That is not a discovered manifest.")
    return _run_job(manifest_rel, "install", lambda progress: _install_worker(path, manifest_rel, only, progress))


def _install_worker(path: Path, rel: str, only, progress_out) -> dict:
    lines: list[str] = []

    def progress(line: str) -> None:
        lines.append(line)
        progress_out(line)
    eco = "npm" if path.name == "package.json" else "python"
    if eco == "python":
        res = _check_py(path)
        todo = [d for d in res["deps"] if d["status"] in ("missing", "incompatible") and (not only or d["name"] in only)]
        if not todo:
            progress("Nothing to install: every dependency is present.")
            return {"ok": True, "installed": [], "verified": []}
        snapshot = {d["name"]: _installed_py(d["name"]) for d in todo}          # state before, for rollback
        progress(f"Installing {len(todo)} package(s): {', '.join(d['name'] for d in todo)}")
        rc, tail = _stream([sys.executable, "-m", "pip", "install", "--prefer-binary", *[d["requirement"] for d in todo]], progress)
        _invalidate_metadata()
        verified, failed = [], []
        for d in todo:
            ok, why = _verify_py(d["name"]) if rc == 0 else (False, "install step failed")
            (verified if ok else failed).append({"name": d["name"], "detail": why})
            progress(f"{'verified' if ok else 'NOT verified'}: {d['name']} – {why}")
        ok = rc == 0 and not failed
        err = None if ok else (tail if rc else "; ".join(f"{f['name']}: {f['detail']}" for f in failed))
        _record(rel, eco, "install", [d["name"] for d in todo], ok, not failed and rc == 0, "\n".join(lines), snapshot)
        return {"ok": ok, "installed": [d["name"] for d in todo], "verified": verified, "failed": failed, "error": err,
                "rollback_available": True}
    # npm
    d = path.parent
    backup = {f: (d / f).read_text() for f in ("package.json", "package-lock.json") if (d / f).exists()}
    res = _check_npm(path)
    todo = [x for x in res["deps"] if x["status"] == "missing"]
    if not todo:
        progress("Nothing to install: every dependency resolves.")
        return {"ok": True, "installed": [], "verified": []}
    if res["packages_with_install_scripts"]:
        progress("Note: install scripts are NOT run (--ignore-scripts): " + ", ".join(res["packages_with_install_scripts"]))
    rc, tail = _stream(["npm", "install", "--ignore-scripts", "--no-audit", "--no-fund"], progress, cwd=d)
    after = _check_npm(path)
    verified = [x["name"] for x in after["deps"] if x["name"] in {t["name"] for t in todo} and x["status"] == "verified"]
    failed = [t["name"] for t in todo if t["name"] not in verified]
    ok = rc == 0 and not failed
    _record(rel, eco, "install", [t["name"] for t in todo], ok, ok, "\n".join(lines), backup)
    return {"ok": ok, "installed": [t["name"] for t in todo], "verified": verified, "failed": failed,
            "error": None if ok else (tail if rc else f"installed but could not resolve: {', '.join(failed)}"), "rollback_available": True}


def _invalidate_metadata() -> None:
    import importlib
    importlib.invalidate_caches()


def _record(manifest, eco, action, pkgs, ok, verified, log, snapshot) -> int:
    _schema()
    return db.insert("module_installs", manifest=manifest, ecosystem=eco, action=action, packages=json.dumps(pkgs), ok=int(ok),
                     verified=int(bool(verified)), log=log[-6000:], snapshot=json.dumps(snapshot), at=now())


def history(limit: int = 50) -> list[dict]:
    _schema()
    rows = db.query("SELECT id, manifest, ecosystem, action, packages, ok, verified, rolled_back, at FROM module_installs ORDER BY id DESC LIMIT ?", (min(limit, 200),))
    for r in rows:
        r["packages"] = json.loads(r["packages"] or "[]")
    return rows


def rollback(install_id: int) -> dict:
    _schema()
    row = db.one("SELECT * FROM module_installs WHERE id=?", (install_id,))
    if not row:
        raise ValueError(f"No install #{install_id}")
    if row["rolled_back"]:
        raise ValueError("Already rolled back.")
    snap = json.loads(row["snapshot"] or "{}")
    path = ROOT_DIR / row["manifest"]

    def worker(progress):
        if row["ecosystem"] == "python":
            remove = [n for n, v in snap.items() if v is None]
            restore = [f"{n}=={v}" for n, v in snap.items() if v]
            if remove:
                rc, tail = _stream([sys.executable, "-m", "pip", "uninstall", "-y", *remove], progress)
                if rc:
                    return {"ok": False, "error": tail}
            if restore:
                rc, tail = _stream([sys.executable, "-m", "pip", "install", *restore], progress)
                if rc:
                    return {"ok": False, "error": tail}
        else:
            for f, text in snap.items():
                (path.parent / f).write_text(text)
            rc, tail = _stream(["npm", "install", "--ignore-scripts", "--no-audit", "--no-fund"], progress, cwd=path.parent)
            if rc:
                return {"ok": False, "error": tail}
        _invalidate_metadata()
        db.execute("UPDATE module_installs SET rolled_back=1 WHERE id=?", (install_id,))
        return {"ok": True, "rolled_back": install_id}
    return _run_job(row["manifest"], "rollback", worker)
