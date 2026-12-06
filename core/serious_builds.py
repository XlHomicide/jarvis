"""Serious Mode build missions – "JARVIS, Serious Mode. Build us a complete application tonight."

A mission builds a NEW standalone project in its own folder (~/JARVIS-Projects/<name>-<id>, a fresh git repository) –
never inside JARVIS or an existing project – and always in the Serious configuration (serious_mode.forced), even if
the owner returns to Normal Mode meanwhile:

  plan       specialist team (planner, researcher, architect, security, QA, reviewer) → agreed plan → file-level spec
  implement  the strongest code model writes every file, including tests                       → checkpoint commit
  test       the project's tests run in the bubblewrap sandbox (no network, read-only system, keys and JARVIS data
             hidden); failures go to the debugger model, repeated identical failures escalate to the reasoning model
  review     independent security and QA reviewers (different models where available); blocking issues are fixed and
             the whole test suite runs again (regression)                                   → checkpoint commit
  docs       README + REPORT.md (models, iterations, test results, reviews, cost, limitations) → final commit

Limits that are never exceeded: the mission budget (and the owner's hard monthly limit, core/ai_usage.py), the mission
deadline, the iteration cap. One mission at a time. State is in the database, so a mission carries on after a restart
(overnight). Generated code is only *run* inside the sandbox and never installed anywhere; dependencies can't be
downloaded (no network), so projects use the Python standard library + pytest or plain Node.js / web code."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from core.events import bus
from database.db import db, now

PROJECTS = Path.home() / "JARVIS-Projects"
HIDE = [".ssh", ".gnupg", ".config", ".local/share", ".mozilla", ".password-store", ".aws", ".kube", ".docker", ".cache",
        "Desktop/JARVIS/secrets", ".pki"]
ALLOWED_TEST = {("python3", "-m", "pytest"), ("node", "--test")}
MAX_FILES = 40
MAX_FILE_CHARS = 120_000
PHASES = ("plan", "implement", "test", "review", "docs", "done")
_threads: dict[int, threading.Thread] = {}
_lock = threading.Lock()


class MissionError(Exception):
    pass


class _Stop(Exception):
    pass


# ------------------------------------------------------------------ records
def get(mid: int) -> dict | None:
    r = db.one("SELECT * FROM serious_missions WHERE id=?", (mid,))
    if r:
        r["spec"] = json.loads(r["spec"]) if r.get("spec") else None
        r["cost_usd"] = round(cost(mid), 4)
    return r


def listing(limit: int = 20) -> list[dict]:
    rows = db.query("SELECT id, title, status, phase, iteration, path, budget_usd, tests_passed, created_at, updated_at, finished_at "
                    "FROM serious_missions ORDER BY id DESC LIMIT ?", (limit,))
    for r in rows:
        r["cost_usd"] = round(cost(r["id"]), 4)
    return rows


def running() -> dict | None:
    r = db.one("SELECT id, title, status, phase, iteration, path FROM serious_missions WHERE status IN ('running','stopping') "
               "ORDER BY id DESC LIMIT 1")
    return r


def cost(mid: int) -> float:
    from core import ai_usage
    total = 0.0
    for r in db.query("SELECT provider, model, prompt_tokens AS p, completion_tokens AS c, COALESCE(cached_tokens,0) AS k "
                      "FROM api_usage WHERE purpose LIKE ?", (f"mission:{mid}|%",)):
        total += ai_usage.cost(r["provider"], r["model"], r["p"] or 0, r["c"] or 0, r["k"] or 0) or 0.0
    return total


def log(mid: int, line: str) -> None:
    row = db.one("SELECT log FROM serious_missions WHERE id=?", (mid,))
    text = ((row["log"] if row else "") + f"[{time.strftime('%H:%M:%S')}] {line}\n")[-60000:]
    db.execute("UPDATE serious_missions SET log=?, updated_at=? WHERE id=?", (text, now(), mid))
    bus.publish("serious.mission", {"id": mid, "line": line})


def _update(mid: int, **f) -> None:
    f["updated_at"] = now()
    db.update("serious_missions", mid, **f)


def _slug(text: str) -> str:
    return (re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "project")


# ------------------------------------------------------------------ start / stop / resume
def start(goal: str, title: str | None, requested_by: str = "owner", source: str = "desktop") -> dict:
    from core import serious_mode
    goal = (goal or "").strip()
    if len(goal) < 10:
        raise MissionError("Describe the application to build in a sentence or more.")
    with _lock:
        cur = running()
        if cur:
            raise MissionError(f"Build mission #{cur['id']} ({cur['title']}) is still {cur['status']} – one mission at a time.")
        st = serious_mode.settings()
        t = now()
        title = (title or goal.split(".")[0])[:80].strip()
        mid = db.insert("serious_missions", title=title, goal=goal[:8000], status="running", phase="plan", budget_usd=st["mission_budget_usd"],
                        deadline=t + st["mission_hours"] * 3600, requested_by=requested_by, source=source, created_at=t, updated_at=t)
    path = PROJECTS / f"{_slug(title)}-{mid}"
    if path.exists():
        _update(mid, status="failed", finished_at=now())
        raise MissionError(f"{path} already exists – I never build into an existing folder.")
    path.mkdir(parents=True)
    path.chmod(0o700)
    _git(path, "init", "-q")
    _git(path, "config", "user.name", "JARVIS")
    _git(path, "config", "user.email", "jarvis@localhost")
    _update(mid, path=str(path))
    serious_mode.activate(requested_by, source if source in ("desktop", "remote") else "system")
    log(mid, f"Mission started: {title} → {path}. Budget ${st['mission_budget_usd']:.2f}, deadline {st['mission_hours']} h, "
             f"up to {st['max_iterations']} test/fix iterations.")
    try:
        from core import devstudio
        devstudio.remember_project(str(path))
    except Exception:
        pass
    _spawn(mid)
    return get(mid)


def stop(mid: int) -> dict:
    r = get(mid)
    if not r:
        raise MissionError("No such mission")
    if r["status"] not in ("running", "stopping"):
        return r
    _update(mid, status="stopping")
    log(mid, "Stop requested – finishing the current step, then saving a checkpoint.")
    if mid not in _threads or not _threads[mid].is_alive():
        _finish(mid, "stopped", "Stopped by the owner.")
    return get(mid)


def resume_all() -> list[int]:
    """At startup: missions that were running when JARVIS stopped carry on from their saved phase."""
    out = []
    for r in db.query("SELECT id, status FROM serious_missions WHERE status IN ('running','stopping')"):
        if r["status"] == "stopping":
            _finish(r["id"], "stopped", "Stopped (JARVIS restarted while stopping).")
            continue
        log(r["id"], "JARVIS restarted – resuming the mission from its last checkpoint.")
        _spawn(r["id"])
        out.append(r["id"])
    return out


def _spawn(mid: int) -> None:
    th = threading.Thread(target=_run, args=(mid,), daemon=True, name=f"mission-{mid}")
    _threads[mid] = th
    th.start()


# ------------------------------------------------------------------ the mission
def _run(mid: int) -> None:
    from core import ai_usage, serious_mode
    from core.intelligence import providers
    m = get(mid)
    if not m:
        return
    with serious_mode.forced():
        tag = ai_usage.usage_tag.set(f"mission:{mid}")
        sc = ai_usage.scope.set(lambda: (cost(mid), m["budget_usd"]))
        try:
            while True:
                m = get(mid)
                if m["status"] == "stopping":
                    raise _Stop("Stopped by the owner.")
                if time.time() > m["deadline"]:
                    raise _Stop("Deadline reached.")
                phase = m["phase"]
                if phase == "done":
                    break
                {"plan": _plan, "implement": _implement, "test": _test, "review": _review, "docs": _docs}[phase](m)
            _finish(mid, "done", None)
        except _Stop as exc:
            _checkpoint(mid, f"checkpoint: {exc}")
            _finish(mid, "stopped" if "owner" in str(exc) else "incomplete", str(exc))
        except providers.ProviderError as exc:
            _checkpoint(mid, "checkpoint: AI unavailable")
            _finish(mid, "budget" if exc.kind == "budget" else "failed", str(exc))
        except Exception as exc:
            _checkpoint(mid, "checkpoint: error")
            _finish(mid, "failed", f"{type(exc).__name__}: {providers.redact(str(exc))[:500]}")
        finally:
            ai_usage.scope.reset(sc)
            ai_usage.usage_tag.reset(tag)


def _finish(mid: int, status: str, why: str | None) -> None:
    m = get(mid)
    _update(mid, status=status, finished_at=now())
    if why:
        log(mid, f"Mission ended ({status}): {why}")
    if not m.get("report") and m.get("path"):
        try:
            _write_report(get(mid), why)
        except Exception:
            pass
    from backend.services.notifications import notify
    notify(f"Build mission #{mid} {'finished' if status == 'done' else status}",
           f"{m['title']}: " + ("tests pass, reviewed, report written." if status == "done" and get(mid)["tests_passed"] else (why or status))
           + f" Cost ≈ ${cost(mid):.2f}. Folder: {m.get('path')}", level="info" if status == "done" else "warning", category="serious")


def _ai(m: dict, kind: str, system: str, prompt: str, purpose: str, max_tokens: int = 16000, escalate: bool = False) -> dict:
    from core.intelligence import router
    from evolution.development import call_json
    cands = router.candidates("reasoning" if escalate else kind)
    if not cands:
        from core.intelligence.providers import ProviderError
        raise ProviderError("No AI provider is configured.", "not_configured")
    pid, model = cands[0]
    return call_json(pid, model, prompt, system, purpose, max_tokens)


def _plan(m: dict) -> None:
    from core import serious_team
    mid = m["id"]
    log(mid, "Planning with the specialist team…")
    team = serious_team.collaborate(
        m["goal"], context=("Constraints: a NEW standalone project built and tested on Kali Linux with NO network access during "
                            "tests and NO package installs: use the Python 3 standard library + pytest, or plain Node.js "
                            "(node --test) / static HTML+CSS+JS. Must be completable by an AI in one night, with automated tests."),
        roles=["planner", "researcher", "architect", "security", "qa", "reviewer"])
    log(mid, "Team: " + ", ".join(f"{r}={s}" for r, s in team["team"].items()) + f"; synthesis {team['synthesis_model']}.")
    spec = _ai(m, "reasoning", "You turn an agreed plan into a precise build spec. Reply with one JSON object only.",
               f"Goal:\n{m['goal']}\n\nAgreed plan:\n{team['final'][:30000]}\n\n"
               'Return {"name": str, "summary": str, "stack": "python" | "node", '
               '"files": [{"path": relative path, "purpose": str}] (at most 40, include tests and README.md), '
               '"test_command": ["python3","-m","pytest","-q"] or ["node","--test"], "run_instructions": str, '
               '"acceptance": [testable criteria]}', "plan-spec", 8000)
    files = [f for f in (spec.get("files") or []) if _safe_rel(f.get("path", ""))][:MAX_FILES]
    cmd = tuple((spec.get("test_command") or [])[:3])
    if cmd[:3] not in ALLOWED_TEST and cmd[:2] not in ALLOWED_TEST:     # only the two sandboxed test runners
        spec["test_command"] = ["python3", "-m", "pytest", "-q"] if spec.get("stack") != "node" else ["node", "--test"]
    if not files:
        raise MissionError("The plan produced no usable file list.")
    spec["files"] = files
    spec["plan"] = team["final"]
    spec["team"] = team["team"]
    (Path(m["path"]) / "PLAN.md").write_text(f"# {spec.get('name') or m['title']}\n\n{team['final']}\n")
    _update(mid, spec=json.dumps(spec), phase="implement")
    _checkpoint(mid, "plan")
    log(mid, f"Plan ready: {len(files)} files, tests: {' '.join(spec['test_command'])}.")


def _safe_rel(p: str) -> bool:
    return bool(p) and not p.startswith(("/", "~")) and ".." not in Path(p).parts and not p.startswith(".git") and len(p) < 200


def _write_files(m: dict, files: dict) -> list[str]:
    root = Path(m["path"]).resolve()
    out = []
    for rel, content in list(files.items())[:MAX_FILES]:
        if not _safe_rel(rel) or not isinstance(content, str) or len(content) > MAX_FILE_CHARS:
            continue
        dst = (root / rel).resolve()
        if root not in dst.parents:
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(content)
        out.append(rel)
    return out


def _snapshot(m: dict, limit: int = 90_000, prefer: list[str] | None = None) -> str:
    root = Path(m["path"])
    files = sorted(p for p in root.rglob("*") if p.is_file() and ".git" not in p.parts and p.stat().st_size < MAX_FILE_CHARS)
    prefer = prefer or []
    files.sort(key=lambda p: (0 if any(x in str(p) for x in prefer) else 1, str(p)))
    out, used = [], 0
    for p in files:
        rel = str(p.relative_to(root))
        try:
            text = p.read_text(errors="replace")
        except OSError:
            continue
        if used + len(text) > limit:
            out.append(f"### {rel} (omitted, {len(text)} chars)")
            continue
        out.append(f"### {rel}\n{text}")
        used += len(text)
    return "\n\n".join(out)


def _implement(m: dict) -> None:
    mid, spec = m["id"], m["spec"]
    written = {str(p.relative_to(m["path"])) for p in Path(m["path"]).rglob("*") if p.is_file() and ".git" not in p.parts}
    todo = [f for f in spec["files"] if f["path"] not in written]
    system = ("You are the programmer in JARVIS's Serious Mode build team. Write complete, production-quality files – no "
              "placeholders, no TODOs. Standard library only (plus pytest for tests) or plain Node.js. Reply with one JSON object.")
    for f in todo:
        if get(mid)["status"] == "stopping":
            raise _Stop("Stopped by the owner.")
        out = _ai(m, "code", system, f"Project spec:\n{json.dumps({k: spec[k] for k in ('name', 'summary', 'stack', 'files', 'test_command', 'acceptance') if k in spec})}\n\n"
                  f"Plan:\n{spec.get('plan', '')[:12000]}\n\nFiles written so far:\n{_snapshot(m, 40000)}\n\n"
                  f'Write the file {f["path"]} ({f.get("purpose", "")}). Return {{"path": "{f["path"]}", "content": str}}',
                  "implement", 16000)
        done = _write_files(m, {f["path"]: out.get("content", "")})
        log(mid, f"Wrote {f['path']}" if done else f"Could not write {f['path']}")
    _update(mid, phase="test")
    _checkpoint(mid, "implementation")


def _run_tests(m: dict) -> tuple[bool, str]:
    from evolution import sandbox
    cmd = m["spec"]["test_command"]
    try:
        p = sandbox.run(list(cmd), Path(m["path"]), timeout=600, hide=[Path.home() / h for h in HIDE])
    except subprocess.TimeoutExpired:
        return False, "Tests timed out after 10 minutes."
    out = (p.stdout + "\n" + p.stderr).strip()
    return p.returncode == 0, out[-14000:]


def _test(m: dict) -> None:
    from evolution.development import failure_signature
    from core import serious_mode
    mid = m["id"]
    cap = serious_mode.settings()["max_iterations"]
    failures: list[str] = []
    while True:
        m = get(mid)
        if m["status"] == "stopping":
            raise _Stop("Stopped by the owner.")
        ok, out = _run_tests(m)
        if ok:
            log(mid, f"Tests pass (iteration {m['iteration']}).")
            _update(mid, tests_passed=1, phase="review" if not (m["spec"] or {}).get("reviewed") else "docs")
            _checkpoint(mid, "tests pass")
            return
        _update(mid, tests_passed=0)
        if m["iteration"] >= cap:
            raise _Stop(f"Tests still failing after {cap} fix iterations.")
        failures.append(out)
        same = len(failures) > 1 and failure_signature(failures[-1]) and failure_signature(failures[-1]) == failure_signature(failures[-2])
        log(mid, f"Tests fail – debugging (iteration {m['iteration'] + 1}{', escalating to the reasoning model' if same else ''}).")
        fix = _ai(m, "code", "You are the debugger in JARVIS's Serious Mode build team. Find the root cause of the failing tests "
                  "and fix it properly (do not weaken or delete valid tests). Reply with one JSON object only.",
                  f"Spec:\n{json.dumps({k: m['spec'][k] for k in ('name', 'summary', 'acceptance') if k in m['spec']})}\n\n"
                  f"Test output:\n{out}\n\nProject files:\n{_snapshot(m, 80000, prefer=re.findall(r'[\\w/.-]+\\.(?:py|js)', out))}\n\n"
                  + ("IMPORTANT: your previous fix produced exactly the same failure – rethink the cause.\n" if same else "")
                  + 'Return {"cause": str, "files": {relative path: full new content}}', "debug", 24000, escalate=same)
        changed = _write_files(m, fix.get("files") or {})
        log(mid, f"Cause: {str(fix.get('cause', ''))[:300]} – changed {', '.join(changed) or 'nothing'}.")
        _update(mid, iteration=m["iteration"] + 1)
        _checkpoint(mid, f"fix iteration {m['iteration'] + 1}")


def _review(m: dict) -> None:
    from core import serious_team
    mid = m["id"]
    team = serious_team.assignments(["programmer", "security", "qa"])
    issues: list[str] = []
    verdicts = {}
    for role in ("security", "qa"):
        spec = team.get(role)
        if not spec:
            continue
        from core.intelligence import providers
        from evolution.development import call_json
        pid, model = providers.parse(spec)
        out = call_json(pid, model, f"Goal:\n{m['goal']}\n\nProject:\n{_snapshot(m, 90000)}",
                        f"You are the independent {'security auditor' if role == 'security' else 'QA reviewer'} of a project built by "
                        "other AI models. Report only real, blocking problems (bugs, security holes, missing required features, "
                        'untested critical paths). Reply with one JSON object: {"verdict": "approve" | "changes_required", '
                        '"blocking_issues": [str], "notes": str}', f"review-{role}", 6000)
        found = [str(i)[:500] for i in (out.get("blocking_issues") or [])][:8] if out.get("verdict") == "changes_required" else []
        verdicts[role] = {"model": spec, "verdict": "changes_required" if found else "approve", "issues": found, "notes": str(out.get("notes", ""))[:800]}
        issues += [f"[{role}] {i}" for i in found]
        log(mid, f"{role} review by {spec}: {'approve' if not found else f'{len(found)} blocking issue(s)'}.")
    spec = m["spec"]
    spec.setdefault("reviews", []).append(verdicts)
    rounds = len(spec["reviews"])
    if issues and rounds <= 2:
        fix = _ai(m, "code", "You are the programmer in JARVIS's Serious Mode build team. Fix every valid review issue properly and add "
                  "tests for it. Reply with one JSON object only.",
                  f"Review issues:\n{json.dumps(issues, indent=1)}\n\nProject:\n{_snapshot(m, 90000)}\n\n"
                  'Return {"files": {relative path: full new content}, "notes": str}', "review-fix", 24000)
        changed = _write_files(m, fix.get("files") or {})
        log(mid, f"Fixed review issues in {', '.join(changed) or 'nothing'} – re-running all tests (regression).")
        _update(mid, spec=json.dumps(spec), phase="test")
        _checkpoint(mid, f"review fixes round {rounds}")
        return
    spec["reviewed"] = True
    spec["open_issues"] = issues
    _update(mid, spec=json.dumps(spec), phase="docs")
    _checkpoint(mid, "reviewed")


def _docs(m: dict) -> None:
    mid = m["id"]
    root = Path(m["path"])
    if not (root / "README.md").exists() or (root / "README.md").stat().st_size < 200:
        out = _ai(m, "code", "Write the README for this project. Reply with one JSON object only.",
                  f"Project:\n{_snapshot(m, 60000)}\n\nReturn {{\"content\": markdown}}", "docs", 6000)
        _write_files(m, {"README.md": out.get("content", "")})
    _update(mid, phase="done")
    _write_report(get(mid), None)
    _checkpoint(mid, "final build and report")


def _write_report(m: dict, why: str | None) -> None:
    spec = m.get("spec") or {}
    reviews = spec.get("reviews") or []
    rev_lines = []
    for i, rnd in enumerate(reviews, 1):
        for role, v in rnd.items():
            rev_lines.append(f"- Round {i}, {role} ({v['model']}): {v['verdict']}" + (f" – {'; '.join(v['issues'])}" if v["issues"] else ""))
    ok, out = (False, "not run")
    if m.get("path") and spec.get("test_command") and Path(m["path"]).exists():
        try:
            ok, out = _run_tests(m)
        except Exception as exc:
            out = f"could not run: {exc}"
    text = f"""# Build report – {spec.get('name') or m['title']}

**Mission #{m['id']}** · status **{m['status'] if m['status'] != 'running' else 'done'}** · {time.strftime('%Y-%m-%d %H:%M')}

## Goal
{m['goal']}

## Result
- Tests (final run, sandboxed): **{'PASS' if ok else 'FAIL'}** – `{' '.join(spec.get('test_command') or [])}`
- Fix iterations: {m['iteration']}
- Estimated AI cost: ${cost(m['id']):.2f} of a ${m['budget_usd']:.2f} mission budget
{f'- Ended early: {why}' if why else ''}

## Models
- Specialist team: {', '.join(f'{r}: {s}' for r, s in (spec.get('team') or {}).items()) or '–'}

## Independent reviews
{chr(10).join(rev_lines) or '- none completed'}
{('Open issues after the last review round:' + chr(10) + chr(10).join('- ' + i for i in spec.get('open_issues', []))) if spec.get('open_issues') else ''}

## How to run
{spec.get('run_instructions') or 'See README.md.'}

## Limitations
- Built and tested offline in a sandbox: only the Python standard library + pytest or plain Node.js were available.
- Reviews were done by AI models; read the code before relying on it for anything important.

## Last test output
```
{out[-4000:]}
```
"""
    Path(m["path"], "REPORT.md").write_text(text)
    _update(m["id"], report=text, tests_passed=1 if ok else 0)


def _git(path: Path, *args: str) -> tuple[int, str]:
    if not shutil.which("git"):
        return 1, "git missing"
    p = subprocess.run(["git", *args], cwd=path, capture_output=True, text=True, timeout=60)
    return p.returncode, (p.stdout + p.stderr).strip()


def _checkpoint(mid: int, message: str) -> None:
    m = db.one("SELECT path FROM serious_missions WHERE id=?", (mid,))
    if not m or not m["path"] or not Path(m["path"]).exists():
        return
    path = Path(m["path"])
    _git(path, "add", "-A")
    rc, out = _git(path, "commit", "-q", "-m", f"JARVIS mission #{mid}: {message}")
    if rc == 0:
        log(mid, f"Checkpoint saved: {message}")
