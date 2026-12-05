"""Agent Factory & Extension Factory.

Both produce *extensions* (agents are extensions in category ``agent`` that call
``api.agent(...)``), so every generated capability goes through the same pipeline:
generate in an isolated workspace → sandboxed validation → approval → install →
capability registry → versioned updates / rollback / removal.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from core.config import ROOT_DIR, VERSION
from core.orchestration.registry import registry
from database.db import db, now
from evolution import autonomy, history, testing
from evolution.development import WORKSPACES, _task, ai_json, dev_model, fingerprint, get_task, log_task, retry_guidance

SDK_DOC = (ROOT_DIR / "evolution" / "sdk" / "jarvis_ext.py").read_text()
EXAMPLE = ROOT_DIR / "extensions" / "library" / "system-uptime"

EXT_SYSTEM = f"""You build extensions for JARVIS (Python 3.14, Kali Linux). An extension is a folder:
  extension.json  – manifest
  main.py         – def register(api): ... (uses ONLY the api object; no JARVIS imports)
  test_main.py    – pytest tests using jarvis_ext.TestAPI with scripted responses (offline, no network)
  README.md       – what it does, permissions, usage

Manifest fields (all required): id (lowercase-dashes, 3-41 chars), name, description, version (semver), author ("JARVIS Agent Factory"),
category (one of: ai-tool, voice, computer-control, research, files, developer, monitoring, automation, dashboard-widget, integration, agent),
permissions (subset of: {", ".join(testing.KNOWN_PERMISSIONS)}), entry ("main.py"),
dependencies {{"python": [], "extensions": []}}, compatibility {{"jarvis": ">={VERSION}", "python": ">=3.11", "os": "linux"}},
tools [{{"name","description"}}], install ("instructions"), security ("what it accesses and why").

Hard rules (validator enforces them; violations fail validation):
- Never import subprocess, os.system, socket, ctypes, pickle, requests/httpx/urllib, security, database, core, updater or evolution.
- Do not use eval/exec/compile/__import__/open. File access only via api.read_file/api.list_dir/api.write_file; network only via api.http_get;
  shell only via api.run_command (owner approval applies); other tools only via api.call_tool.
- Request the minimum permissions. Tool risk: "safe" for read-only, "moderate" for reversible changes, "dangerous" for destructive/external effects.
- Tool parameter schemas: top-level {{"type": "object", "properties": {{...}}, "required": [...]}}; never put oneOf/anyOf/allOf/enum at the top level (use them inside properties).
- Tools receive one dict argument and return JSON-serialisable data. Handle errors gracefully with clear messages.
- Tests: from jarvis_ext import TestAPI; import main; api = TestAPI(permissions=[...], responses={{...}}); main.register(api); api.invoke("tool", {{...}}).
  Cover success and failure paths. At least 3 tests.
  Test expectations must be trivially verifiable: use short inputs whose expected values are obvious
  (e.g. "one two three" -> 3 words) instead of hand-counted long strings. Never guess counts.

The SDK source (authoritative API):
```python
{SDK_DOC}
```
Return ONLY JSON: {{"files": [{{"path": "extension.json", "content": "..."}}, {{"path": "main.py", ...}}, {{"path": "test_main.py", ...}}, {{"path": "README.md", ...}}], "summary": str}}"""


def _example_text() -> str:
    if not EXAMPLE.exists():
        return ""
    return "\n\n".join(f"=== example {p.name} ===\n{p.read_text()}" for p in sorted(EXAMPLE.iterdir()) if p.is_file())


def _write(folder: Path, files: list[dict]) -> None:
    for f in files:
        rel = Path(f["path"])
        if rel.is_absolute() or ".." in rel.parts or len(rel.parts) > 2:
            raise ValueError(f"Invalid path from generator: {f['path']}")
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / rel).write_text(f["content"] if f["content"].endswith("\n") else f["content"] + "\n")


def build_extension(request: str, category: str | None = None, spec: dict | None = None, kind: str = "extension",
                    proposal_id: int | None = None) -> dict:
    """Generate → validate → iterate (max 3) an extension in an isolated workspace."""
    autonomy.require("develop")
    tid = _task(kind, request[:80], request, proposal_id=proposal_id)
    folder = WORKSPACES / f"task-{tid}" / "extension"
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    log_task(tid, f"Extension workspace: {folder}", "developing", workspace=str(folder))
    existing_tools = ", ".join(sorted(registry.tools))
    failures, tried, last_files = [], set(), []
    for attempt in range(1, 5):
        db.update("dev_tasks", tid, attempts=attempt)
        prompt = (f"Request: {request}\n" + (f"Category: {category}\n" if category else "")
                  + (f"Agent specification (implement exactly):\n{json.dumps(spec, indent=2)}\n" if spec else "")
                  + f"Existing JARVIS tool names (do not reuse these names for new tools; agents may list them in api.agent(tools=[...]) to use them): {existing_tools}\n\n"
                  + f"Reference extension:\n{_example_text()}\n"
                  + (("\nYour previous attempt FAILED validation. Previous files:\n"
                      + "\n".join(f"=== {f['path']} ===\n{f['content']}" for f in last_files)
                      + "\n\nFailures:\n" + failures[-1]
                      + "\n\nFix it with minimal changes: for each failure decide whether the CODE or the TEST EXPECTATION is wrong "
                        "(reason it through step by step), correct that side, keep everything that passed. Return ALL files.")
                     if failures and last_files else
                     ("\nPrevious attempt failed:\n" + failures[-1] if failures else "")))
        guidance, escalate = retry_guidance(failures)
        log_task(tid, f"Attempt {attempt}: generating extension with OpenAI ({dev_model(escalate)})")
        out = ai_json(prompt + guidance, EXT_SYSTEM, f"factory-{kind}", 32000 if escalate else 16000, escalate=escalate)
        files = out.get("files") or []
        fp = fingerprint(files) if files else ""
        if not files or fp in tried:
            failures.append("No files returned" if not files else "Identical to a failed attempt – produce a different implementation")
            continue
        tried.add(fp)
        last_files = files
        for p in folder.iterdir():
            shutil.rmtree(p) if p.is_dir() else p.unlink()
        try:
            _write(folder, files)
            from evolution.extensions import load_manifest
            manifest = load_manifest(folder)
        except Exception as exc:
            failures.append(f"Manifest/structure error: {exc}")
            log_task(tid, f"Attempt {attempt}: structure error {exc}")
            continue
        db.update("dev_tasks", tid, target=manifest["id"])
        result = testing.validate_extension(folder, manifest)
        if result["passed"]:
            res = {"ok": True, "task_id": tid, "extension": manifest["id"], "version": manifest["version"],
                   "category": manifest["category"], "permissions": manifest["permissions"], "workspace": str(folder),
                   "tools": [t["name"] for t in manifest.get("tools", [])], "validation_run": result["run_id"],
                   "summary": out.get("summary"),
                   "next": "Install with install_extension (task_id) – owner approval per permissions/autonomy policy."}
            log_task(tid, f"Validation passed (run #{result['run_id']})", "ready", result=json.dumps(res))
            history.record("module" if kind == "extension" else "agent_created",
                           f"Built {manifest['id']} {manifest['version']} (validated, awaiting install)",
                           {"task": tid, "permissions": manifest["permissions"]}, ref=manifest["id"], outcome="ready")
            return res
        detail = "\n".join(result["failed"])
        unit = next((s for s in result["stages"] if s["stage"] == "unit" and not s["passed"]), None)
        if unit and isinstance(unit.get("data"), dict):
            detail += "\n" + unit["data"].get("output", "")[-2000:]
        sec = next((s for s in result["stages"] if s["stage"] == "security" and not s["passed"]), None)
        if sec:
            detail += "\nSecurity findings: " + json.dumps(sec["data"])[:1500]
        failures.append(detail[:4000])
        history.record("failed_change", f"Extension attempt {attempt} (task #{tid}) failed validation",
                       {"fingerprint": fp, "failed": result["failed"]}, ref=f"task:{tid}", outcome="failed")
        log_task(tid, f"Attempt {attempt} failed: {'; '.join(result['failed'])[:300]}")
    res = {"ok": False, "task_id": tid, "error": "Could not produce a passing extension in 4 attempts", "failures": failures}
    log_task(tid, res["error"], "failed", result=json.dumps(res, default=str))
    return res


def design_agent(request: str) -> dict:
    """Agent Factory step 1-4: objectives, tools, permissions – stored as a roadmap proposal."""
    autonomy.require("analyse")
    tools = "\n".join(f"- {n} [{t.agent}, risk {t.risk if isinstance(t.risk, str) else 'per-call'}]: {t.description[:100]}"
                      for n, t in sorted(registry.tools.items()))
    spec = ai_json(
        f"Design a JARVIS specialist agent for this responsibility: {request}\n\nExisting tools it may reuse:\n{tools}\n\n"
        "Return JSON: {\"key\": short lowercase id, \"name\": str, \"description\": str, \"objectives\": [str], "
        "\"reuse_tools\": [existing tool names], \"new_tools\": [{\"name\", \"description\", \"parameters\": JSON schema, \"risk\": safe|moderate|dangerous, \"behaviour\": str}], "
        "\"permissions\": [subset of " + ", ".join(testing.KNOWN_PERMISSIONS) + "], \"memory_access\": bool, "
        "\"system_prompt\": str, \"tests\": [str], \"limitations\": [str]}. Only propose tools that can be implemented with the SDK capabilities.",
        "You are the JARVIS Agent Factory architect. Be concrete, minimal-privilege and honest about limitations.", "factory-design", 4000)
    spec["reuse_tools"] = [t for t in spec.get("reuse_tools", []) if t in registry.tools]
    from evolution.improvement import create_proposal
    prop = create_proposal({
        "title": f"New agent: {spec.get('name', request[:40])}", "description": spec.get("description", ""),
        "reason": f"Requested: {request}", "benefit": "; ".join(spec.get("objectives", [])),
        "plan": "Agent Factory builds an agent extension with tools: " + ", ".join(t["name"] for t in spec.get("new_tools", [])) +
                (f"; reuses {', '.join(spec['reuse_tools'])}" if spec["reuse_tools"] else ""),
        "modules": ["extension (category agent)"], "permissions": spec.get("permissions", []),
        "security_impact": "Sensitive permissions: " + (", ".join(p for p in spec.get("permissions", []) if p in testing.SENSITIVE_PERMISSIONS) or "none"),
        "testing": spec.get("tests", []), "complexity": "medium" if len(spec.get("new_tools", [])) > 2 else "low",
        "risk": "medium" if set(spec.get("permissions", [])) & testing.SENSITIVE_PERMISSIONS else "low", "priority": 3,
        "evidence": {"agent_spec": spec}, "delivery": "agent"}, source="agent-factory")
    return {"proposal_id": prop["id"], "spec": spec,
            "next": "Approve the proposal, then create_agent builds, tests and presents it for activation."}


def build_agent(request: str, spec: dict | None = None, proposal_id: int | None = None) -> dict:
    if spec is None and proposal_id:
        p = db.one("SELECT evidence FROM proposals WHERE id=?", (proposal_id,))
        spec = json.loads(p["evidence"]).get("agent_spec") if p and p["evidence"] else None
    if spec is None:
        spec = design_agent(request)["spec"]
    request = (f"Build a JARVIS specialist agent extension (category 'agent'). In register(), implement the new tools and call "
               f"api.agent(key, name, description, system_prompt=..., tools=[new tool names + reuse_tools], memory_access=...). {request}")
    return build_extension(request, "agent", spec=spec, kind="agent", proposal_id=proposal_id)


def generate_tests(task_id: int) -> dict:
    """Ask OpenAI for additional tests for a workspace extension, then re-validate."""
    autonomy.require("develop")
    t = get_task(task_id)
    folder = Path(t["workspace"])
    if not (folder / "extension.json").exists():
        raise ValueError("Task has no extension workspace")
    src = "\n\n".join(f"=== {p.name} ===\n{p.read_text()}" for p in sorted(folder.iterdir()) if p.is_file())
    out = ai_json(f"Write an additional pytest file test_generated.py with thorough tests (edge cases, permission denial via "
                  f"jarvis_ext.PermissionDenied when permissions are missing, error handling) for this extension:\n{src}\n\n"
                  "Return JSON {\"files\": [{\"path\": \"test_generated.py\", \"content\": str}]}",
                  "You write precise offline pytest tests for JARVIS extensions using jarvis_ext.TestAPI.", "factory-tests", 6000)
    files = [f for f in out.get("files", []) if f["path"].startswith("test_")]
    if not files:
        raise RuntimeError("No test file generated")
    _write(folder, files)
    from evolution.extensions import load_manifest
    result = testing.validate_extension(folder, load_manifest(folder))
    if not result["passed"]:   # generated tests themselves may be wrong – keep only if they pass
        for f in files:
            (folder / f["path"]).rename(folder / (f["path"] + ".rejected"))
        result_after = testing.validate_extension(folder, load_manifest(folder))
        log_task(task_id, f"Generated tests failed ({'; '.join(result['failed'])[:200]}); set aside as .rejected")
        return {"ok": False, "added": [], "validation": result, "revalidated": result_after["passed"]}
    log_task(task_id, f"Added {len(files)} generated test file(s); validation run #{result['run_id']} passed")
    return {"ok": True, "added": [f["path"] for f in files], "validation_run": result["run_id"],
            "tests": next((s["detail"] for s in result["stages"] if s["stage"] == "unit"), "")}


def validate_task(task_id: int) -> dict:
    t = get_task(task_id)
    from evolution.extensions import load_manifest
    folder = Path(t["workspace"])
    return testing.validate_extension(folder, load_manifest(folder))


def install_task(task_id: int, principal) -> dict:
    t = get_task(task_id)
    if t["kind"] not in ("extension", "agent") or t["status"] not in ("ready", "installed"):
        raise ValueError(f"Task #{task_id} is not a validated extension (status {t['status']})")
    from evolution import extensions
    res = extensions.install_from_folder(Path(t["workspace"]), f"generated:task-{task_id}", principal)
    if res.get("ok"):
        log_task(task_id, f"Installed {res['installed']} {res['version']}", "installed")
        if t.get("proposal_id"):
            db.execute("UPDATE proposals SET status='implemented', updated_at=? WHERE id=?", (now(), t["proposal_id"]))
    return res
