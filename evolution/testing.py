"""Testing & validation engine.

Every generated module, agent, extension or upgrade passes through ``validate_*``.
Stages (each recorded with pass/fail + reason):

  syntax         – every .py file compiles (ast.parse)
  dependencies   – imports resolve; declared python/extension dependencies present
  security       – static scan for dangerous constructs vs. declared permissions
  permissions    – declared permissions are known; sensitive ones flagged for approval
  compatibility  – JARVIS / Python version requirements satisfied
  unit           – the component's own tests, run in the network-less sandbox
  api            – (extensions) register() loads and exposes the declared tools
  performance    – import + test time within budget
  regression     – (upgrades) the JARVIS core test suite still passes

A failed stage blocks installation / release.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import re
import shutil
import sys
import time
from pathlib import Path

from core.config import ROOT_DIR, VERSION
from database.db import db, now
from evolution import history, sandbox

PY = str(ROOT_DIR / ".venv/bin/python") if (ROOT_DIR / ".venv/bin/python").exists() else sys.executable

KNOWN_PERMISSIONS = {
    "notify": "Send notifications",
    "memory.read": "Read JARVIS long-term memory",
    "memory.write": "Write JARVIS long-term memory",
    "files.read": "Read files inside allowed folders",
    "files.write": "Create/modify files inside allowed folders (through the file agent)",
    "network": "Make outbound HTTP requests",
    "system.read": "Read system metrics, processes and services",
    "shell": "Run shell commands (always through the approval-gated run_command tool)",
    "ai": "Call the OpenAI engine",
    "speak": "Speak through the JARVIS voice",
    "tools.invoke": "Invoke other JARVIS tools (subject to their own risk levels)",
}
SENSITIVE_PERMISSIONS = {"shell", "network", "files.write", "memory.write", "tools.invoke"}

# module / call → permission that legitimises it (None = never allowed in extensions)
IMPORT_RULES = {
    "subprocess": None, "os.system": None, "pty": None, "ctypes": None, "multiprocessing": None,
    "socket": None, "requests": "network", "httpx": "network", "urllib": "network", "aiohttp": "network",
    "shutil": "files.write", "pickle": None, "marshal": None,
    "security": None, "database": None, "core.config": None, "updater": None, "evolution": None,
    "backend.api": None, "core.orchestration": None,
}
CALL_RULES = {"eval": None, "exec": None, "compile": None, "__import__": None, "open": "files.read",
              "os.remove": None, "os.unlink": None, "os.rmdir": None, "os.chmod": None, "os.setuid": None,
              "os.popen": None, "os.execv": None, "os.fork": None}


def _stage(name: str, ok: bool, detail: str = "", data=None) -> dict:
    return {"stage": name, "passed": bool(ok), "detail": detail, "data": data}


def _py_files(root: Path) -> list[Path]:
    return [p for p in root.rglob("*.py") if "__pycache__" not in p.parts and ".venv" not in p.parts]


def check_syntax(root: Path) -> dict:
    errors = []
    for f in _py_files(root):
        try:
            ast.parse(f.read_text(), filename=str(f))
        except SyntaxError as exc:
            errors.append(f"{f.relative_to(root)}:{exc.lineno}: {exc.msg}")
    return _stage("syntax", not errors, "all files compile" if not errors else "; ".join(errors[:10]), errors)


def _imports(tree: ast.AST) -> list[str]:
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            out.append(node.module)
    return out


def check_dependencies(root: Path, manifest: dict | None = None) -> dict:
    missing, local = [], {p.stem for p in root.rglob("*.py")} | {d.name for d in root.iterdir() if d.is_dir()}
    for f in _py_files(root):
        for mod in _imports(ast.parse(f.read_text())):
            top = mod.split(".")[0]
            if top in local or top in sys.stdlib_module_names or top == "jarvis_ext":
                continue
            if importlib.util.find_spec(top) is None:
                missing.append(mod)
    declared = (manifest or {}).get("dependencies", {}) or {}
    for pkg in declared.get("python", []):
        name = re.split(r"[<>=!~\[ ]", pkg)[0].replace("-", "_")
        if importlib.util.find_spec(name) is None and importlib.util.find_spec(name.lower()) is None:
            missing.append(f"{pkg} (declared)")
    ext_missing = []
    for dep in declared.get("extensions", []):
        if not db.one("SELECT 1 FROM extensions WHERE id=? AND status='installed'", (dep,)):
            ext_missing.append(dep)
    ok = not missing and not ext_missing
    detail = "all dependencies available" if ok else f"missing python: {sorted(set(missing))}; missing extensions: {ext_missing}"
    return _stage("dependencies", ok, detail, {"missing": sorted(set(missing)), "missing_extensions": ext_missing})


def security_scan(root: Path, permissions: list[str]) -> dict:
    perms = set(permissions or [])
    findings = []
    for f in _py_files(root):
        rel = str(f.relative_to(root))
        tree = ast.parse(f.read_text())
        for mod in _imports(tree):
            for rule, needed in IMPORT_RULES.items():
                if mod == rule or mod.startswith(rule + "."):
                    if needed is None or needed not in perms:
                        findings.append({"file": rel, "issue": f"imports '{mod}'",
                                         "requires": needed or "forbidden in extensions"})
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                name = fn.id if isinstance(fn, ast.Name) else (
                    f"{fn.value.id}.{fn.attr}" if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) else None)
                if name in CALL_RULES:
                    needed = CALL_RULES[name]
                    if needed is None or needed not in perms:
                        findings.append({"file": rel, "line": node.lineno, "issue": f"calls {name}()",
                                         "requires": needed or "forbidden in extensions"})
            if isinstance(node, ast.Attribute) and node.attr in ("__subclasses__", "__globals__", "__builtins__", "__code__"):
                findings.append({"file": rel, "line": node.lineno, "issue": f"introspection '{node.attr}'",
                                 "requires": "forbidden in extensions"})
    return _stage("security", not findings, "no dangerous constructs" if not findings else f"{len(findings)} finding(s)", findings)


def check_permissions(permissions: list[str]) -> dict:
    unknown = [p for p in permissions or [] if p not in KNOWN_PERMISSIONS]
    sensitive = [p for p in permissions or [] if p in SENSITIVE_PERMISSIONS]
    return _stage("permissions", not unknown,
                  ("unknown permissions: " + ", ".join(unknown)) if unknown else
                  (f"sensitive permissions requiring approval: {', '.join(sensitive)}" if sensitive else "low-risk permissions only"),
                  {"unknown": unknown, "sensitive": sensitive})


def _ver(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) or (0,)


def version_satisfies(version: str, spec: str) -> bool:
    for part in [s.strip() for s in (spec or "").split(",") if s.strip()]:
        m = re.match(r"(>=|<=|==|>|<|~=)?\s*([\d.]+)", part)
        if not m:
            continue
        op, target = m.group(1) or ">=", _ver(m.group(2))
        cur = _ver(version)
        ok = {">=": cur >= target, "<=": cur <= target, "==": cur[:len(target)] == target, ">": cur > target,
              "<": cur < target, "~=": cur >= target and cur[:len(target) - 1] == target[:len(target) - 1]}[op]
        if not ok:
            return False
    return True


def check_compatibility(manifest: dict) -> dict:
    comp = manifest.get("compatibility", {}) or {}
    pyv = ".".join(map(str, sys.version_info[:3]))
    problems = []
    if comp.get("jarvis") and not version_satisfies(VERSION, comp["jarvis"]):
        problems.append(f"needs JARVIS {comp['jarvis']} (have {VERSION})")
    if comp.get("python") and not version_satisfies(pyv, comp["python"]):
        problems.append(f"needs Python {comp['python']} (have {pyv})")
    if comp.get("os") and comp["os"] not in ("linux", "any"):
        problems.append(f"built for {comp['os']}")
    return _stage("compatibility", not problems, "compatible" if not problems else "; ".join(problems), comp)


def run_unit_tests(root: Path, timeout: int = 300) -> dict:
    tests = [p for p in root.rglob("test_*.py")] + [p for p in root.rglob("*_test.py")]
    if not tests:
        return _stage("unit", False, "no tests found – every component must ship tests")
    t0 = time.time()
    try:
        p = sandbox.run([PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(root), str(root)],
                        root, timeout=timeout,
                        env={"PYTHONPATH": f"{root}:{ROOT_DIR / 'evolution' / 'sdk'}"})
    except Exception as exc:
        return _stage("unit", False, f"could not run tests: {exc}")
    out = (p.stdout + p.stderr)[-6000:]
    summary = next((l for l in reversed(out.splitlines()) if "passed" in l or "failed" in l or "error" in l), out[-200:])
    return _stage("unit", p.returncode == 0, summary.strip(), {"output": out, "seconds": round(time.time() - t0, 2),
                                                               "sandbox": sandbox.backend()})


FORBIDDEN_TOP_LEVEL = ("oneOf", "anyOf", "allOf", "enum", "const", "not")


def schema_problems(params) -> list[str]:
    """OpenAI function-calling rules: top-level object schema, no combinators at the top level."""
    if not isinstance(params, dict):
        return ["parameters must be a JSON object schema"]
    out = []
    if params.get("type", "object") != "object":
        out.append(f"top-level type must be 'object' (got {params.get('type')!r})")
    out += [f"top-level '{k}' is not allowed" for k in FORBIDDEN_TOP_LEVEL if k in params]
    if not isinstance(params.get("properties", {}), dict):
        out.append("'properties' must be an object")
    return out


def check_api(root: Path, manifest: dict) -> dict:
    """Load the extension in a sandboxed subprocess and confirm register() exposes the declared tools."""
    probe = (
        "import json,sys,importlib.util\n"
        f"sys.path.insert(0,{str(ROOT_DIR / 'evolution' / 'sdk')!r})\n"
        "from jarvis_ext import ProbeAPI\n"
        f"spec=importlib.util.spec_from_file_location('ext_main',{str(root / manifest.get('entry', 'main.py'))!r})\n"
        "m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)\n"
        "api=ProbeAPI();m.register(api);print(json.dumps(api.summary()))\n")
    t0 = time.time()
    try:
        p = sandbox.run([PY, "-c", probe], root, timeout=60)
    except Exception as exc:
        return _stage("api", False, f"probe failed: {exc}")
    if p.returncode != 0:
        return _stage("api", False, (p.stderr or p.stdout)[-800:])
    try:
        summary = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return _stage("api", False, "register() produced no summary")
    declared = {t["name"] for t in manifest.get("tools", [])}
    got = {t["name"] for t in summary["tools"]}
    missing = declared - got
    bad_schemas = {t["name"]: schema_problems(t.get("parameters")) for t in summary["tools"] if schema_problems(t.get("parameters"))}
    ok = bool(got or summary.get("agents")) and not missing and not bad_schemas
    return _stage("api", ok, f"registered {len(got)} tool(s)" + (f"; missing declared: {sorted(missing)}" if missing else "")
                  + (f"; invalid parameter schemas: {bad_schemas}" if bad_schemas else ""),
                  {**summary, "load_ms": int((time.time() - t0) * 1000)})


def check_performance(stages: list[dict], budget_s: float = 60) -> dict:
    unit = next((s for s in stages if s["stage"] == "unit"), None)
    api_ = next((s for s in stages if s["stage"] == "api"), None)
    secs = (unit or {}).get("data", {}) and unit["data"].get("seconds", 0) or 0
    load_ms = (api_ or {}).get("data", {}) and api_["data"].get("load_ms", 0) or 0
    ok = secs <= budget_s and load_ms <= 5000
    return _stage("performance", ok, f"tests {secs}s, load {load_ms}ms (budget {budget_s}s / 5000ms)",
                  {"test_seconds": secs, "load_ms": load_ms})


def run_core_suite(tree: Path = ROOT_DIR, timeout: int = 900) -> dict:
    """Regression: the full JARVIS test suite against ``tree`` with an isolated data dir."""
    data = tree / ".jarvis-test-data"
    shutil.rmtree(data, ignore_errors=True)  # every run starts from a clean database
    t0 = time.time()
    try:
        p = sandbox.run([PY, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "tests"], tree, timeout=timeout,
                        env={"JARVIS_DATA_DIR": str(data), "JARVIS_CONFIG_DIR": str(data / "config"),
                             "PYTHONPATH": str(tree), "JARVIS_OFFLINE_TESTS": "1"})
    except Exception as exc:
        return _stage("regression", False, f"could not run core suite: {exc}")
    out = (p.stdout + p.stderr)[-6000:]
    summary = next((l for l in reversed(out.splitlines()) if "passed" in l or "failed" in l), out[-200:])
    return _stage("regression", p.returncode == 0, summary.strip(), {"output": out, "seconds": round(time.time() - t0, 1)})


def record_run(target: str, kind: str, stages: list[dict], t0: float) -> dict:
    passed = all(s["passed"] for s in stages)
    rid = db.insert("test_runs", target=target, target_kind=kind, passed=int(passed),
                    results=json.dumps(stages, default=str)[:60000], duration_ms=int((time.time() - t0) * 1000),
                    created_at=now())
    failed = [f"{s['stage']}: {s['detail']}" for s in stages if not s["passed"]]
    history.record("test_run", f"Validated {kind} {target}: {'PASSED' if passed else 'FAILED'}",
                   {"run_id": rid, "failed": failed}, ref=target, outcome="passed" if passed else "failed")
    return {"run_id": rid, "target": target, "kind": kind, "passed": passed, "stages": stages, "failed": failed}


def validate_extension(root: Path, manifest: dict) -> dict:
    t0 = time.time()
    perms = manifest.get("permissions", [])
    stages = [check_syntax(root)]
    if not stages[0]["passed"]:
        return record_run(manifest.get("id", root.name), "extension", stages, t0)
    stages += [check_dependencies(root, manifest), security_scan(root, perms), check_permissions(perms),
               check_compatibility(manifest), check_api(root, manifest), run_unit_tests(root)]
    stages.append(check_performance(stages))
    return record_run(manifest.get("id", root.name), "extension", stages, t0)


def validate_tree(tree: Path, target: str, changed_files: list[str] | None = None) -> dict:
    """Validate a modified copy of JARVIS (dev workspace / repair / upgrade branch)."""
    t0 = time.time()
    stages = [check_syntax(tree)]
    if stages[0]["passed"]:
        stages.append(run_core_suite(tree))
    return record_run(target, "upgrade", stages, t0)


def runs(limit: int = 50, target: str | None = None) -> list[dict]:
    q = "SELECT * FROM test_runs" + (" WHERE target=?" if target else "") + " ORDER BY id DESC LIMIT ?"
    rows = db.query(q, (target, limit) if target else (limit,))
    for r in rows:
        r["results"] = json.loads(r["results"])
    return rows
