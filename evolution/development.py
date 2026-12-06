"""Autonomous software development engine (OpenAI-powered).

All code changes happen in an isolated git worktree on a ``dev/<task>-<slug>`` branch
under <data>/workspaces – never in the running application. Each task:

  1. selects relevant files (AI + source search)
  2. generates complete new file contents + tests (OpenAI, structured JSON)
  3. writes them into the worktree (paths confined to the repository)
  4. validates (syntax + full regression suite in the sandbox)
  5. on failure feeds the exact failures back and retries with a *different* change
     (fingerprints of failed attempts are remembered and never re-applied)
  6. commits on the branch → ready for the validated deployment pipeline (approval)
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

from core.config import ROOT_DIR, settings
from core.events import bus
from database.db import db, now
from evolution import autonomy, history, testing

WORKSPACES = settings.data_dir / "workspaces"
WORKSPACES.mkdir(parents=True, exist_ok=True)
MAX_ATTEMPTS = 4
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", "dist", ".jarvis-test-data"}


def dev_selection(escalate: bool = False) -> tuple[str, str]:
    """(provider, model) that writes code. An owner-assigned model for the evolution agent, or Auto's best code model
    when the default is Auto (any configured provider); otherwise the OpenAI dev models as before. ``escalate``
    switches to a stronger reasoning model after repeated identical failures."""
    from backend.services import kv
    from core import serious_mode
    from core.intelligence import providers, router
    if serious_mode.active():          # Serious Mode: strongest code model, strongest reasoning model on escalation
        cands = router.candidates("reasoning" if escalate else "code")
        if cands:
            return cands[0]
    own = providers.parse((kv.get("agent_models", {}) or {}).get("evolution"))
    if own and not escalate:
        return own
    if own or kv.get("ai_provider", "openai") == "auto":
        cands = router.candidates("reasoning" if escalate else "code")
        if cands:
            return cands[0]
    if escalate:
        return "openai", kv.get("openai_dev_model_escalation", "gpt-5") or "gpt-5"
    return "openai", kv.get("openai_dev_model", "gpt-4.1") or "gpt-4.1"


def dev_model(escalate: bool = False) -> str:
    pid, model = dev_selection(escalate)
    return model if pid == "openai" else f"{pid}:{model}"


def _parse_json(text: str) -> dict:
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\n?|```\s*$", "", t).strip()
    try:
        return json.loads(t)
    except ValueError:
        a, b = t.find("{"), t.rfind("}")
        if a >= 0 and b > a:
            try:
                return json.loads(t[a:b + 1])
            except ValueError as exc:
                raise RuntimeError(f"Model returned invalid JSON: {exc}") from exc
        raise RuntimeError("Model returned no JSON object")


def call_json(pid: str, model: str, prompt: str, system: str, purpose: str, max_tokens: int = 16000) -> dict:
    """One JSON-only completion from any configured provider (no tools)."""
    from core.intelligence import providers
    if pid == "openai":
        from core import serious_mode
        from core.intelligence.engine import client, record_usage
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        providers.spend_guard(pid, model, msgs, None, max_tokens)
        extra = {"reasoning_effort": serious_mode.effort(pid, model)} if serious_mode.active() and re.match(r"(gpt-5|o\d)", model) else {}
        resp = client().chat.completions.create(model=model, response_format={"type": "json_object"}, max_completion_tokens=max_tokens,
                                                messages=msgs, **extra)
        record_usage(resp.usage, model, purpose)
        return _parse_json(resp.choices[0].message.content or "{}")
    r = providers.get(pid).round(model, [{"role": "system", "content": system + "\nReply with one JSON object only."},
                                        {"role": "user", "content": prompt}], [], max_tokens=max_tokens, purpose=purpose)
    return _parse_json(r.content)


def failure_signature(text: str) -> str:
    """The essential assertion/error lines of a test failure (used to detect a repeated identical failure)."""
    lines = [l.strip() for l in text.splitlines() if l.startswith(("E ", ">")) or l.startswith("FAILED ")]
    return "\n".join(lines)[:2000]


def retry_guidance(failures: list[str]) -> tuple[str, bool]:
    """Extra instructions + whether to escalate the model, based on the failure history."""
    if len(failures) < 2:
        return "", False
    same = failure_signature(failures[-1]) and failure_signature(failures[-1]) == failure_signature(failures[-2])
    if not same:
        return "", len(failures) >= 3
    return ("\nIMPORTANT: your last fix produced EXACTLY THE SAME failure:\n" + failure_signature(failures[-1]) +
            "\nYour change did not affect the failing behaviour. Re-read the failing assertion literally, compute the expected "
            "value by hand, and change either the implementation or that expected value so they agree.\n"), True


def ai_json(prompt: str, system: str, purpose: str, max_tokens: int = 16000, escalate: bool = False) -> dict:
    pid, model = dev_selection(escalate)
    return call_json(pid, model, prompt, system, purpose, max_tokens)


REVIEW_SYSTEM = ("You are a strict senior reviewer of changes to JARVIS, a personal assistant that controls the owner's computer. "
                 "The change already passed the full test suite. Look for real defects only: bugs, security problems (secrets "
                 "exposed, approval or permission checks weakened, remote clients gaining desktop-only powers, injection), data "
                 "loss, behaviour that does not match the goal, features claimed but not implemented. Ignore style. "
                 'Return {"verdict": "approve" | "changes_required", "blocking_issues": [str], "notes": str}.')


def reviewer_for(author: tuple[str, str]) -> tuple[str, str] | None:
    """A different AI than the author: another provider if one is configured, else another model, else None."""
    from core.intelligence import router
    cands = [c for c in router.candidates("code") + router.candidates("reasoning") if c != author]
    other = [c for c in cands if c[0] != author[0]]
    return (other or cands or [None])[0]


def review_change(goal: str, diff: str, author: tuple[str, str]) -> dict:
    """Independent review of a validated change by a second AI. Never approves on error: reports 'unavailable'."""
    from backend.services import kv
    if not kv.get("dev_review", True):
        return {"verdict": "skipped", "reviewer": None, "blocking_issues": [], "notes": "review turned off in settings"}
    rev = reviewer_for(author)
    if not rev:
        return {"verdict": "unavailable", "reviewer": None, "blocking_issues": [], "notes": "no second AI model is configured"}
    try:
        out = call_json(rev[0], rev[1], f"Goal: {goal}\n\nDiff:\n{diff[-60000:]}", REVIEW_SYSTEM, "dev-review", 6000)
    except Exception as exc:
        from core.intelligence.providers import redact
        return {"verdict": "unavailable", "reviewer": f"{rev[0]}:{rev[1]}", "blocking_issues": [], "notes": redact(str(exc))[:300]}
    issues = [str(i)[:500] for i in (out.get("blocking_issues") or [])][:10]
    verdict = "changes_required" if out.get("verdict") == "changes_required" and issues else "approve"
    return {"verdict": verdict, "reviewer": f"{rev[0]}:{rev[1]}", "blocking_issues": issues, "notes": str(out.get("notes", ""))[:1000]}


def git(*args: str, cwd: Path = ROOT_DIR, timeout: int = 120) -> tuple[int, str]:
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout + p.stderr).strip()


# ===================================================================== source introspection
def project_map() -> list[dict]:
    out = []
    for p in sorted(ROOT_DIR.rglob("*")):
        if p.is_dir() or any(part in SKIP_DIRS for part in p.parts) or p.suffix not in (".py", ".js", ".md", ".sh", ".json", ".css", ".html"):
            continue
        rel = str(p.relative_to(ROOT_DIR))
        if rel.startswith(("web/frontend/icons", "desktop/node_modules")):
            continue
        text = p.read_text(errors="replace")
        doc = ""
        m = re.match(r'\s*(?:"""|\'\'\'|//|#)\s*(.+)', text)
        if m:
            doc = m.group(1).strip()[:140]
        out.append({"path": rel, "lines": text.count("\n") + 1, "summary": doc})
    return out


def read_source(path: str, start: int = 1, end: int | None = None) -> dict:
    p = (ROOT_DIR / path).resolve()
    if ROOT_DIR not in p.parents or not p.is_file() or any(part in SKIP_DIRS for part in p.parts):
        raise ValueError(f"{path} is not a source file of JARVIS")
    lines = p.read_text(errors="replace").splitlines()
    end = min(end or len(lines), len(lines), start + 800)
    return {"path": path, "total_lines": len(lines), "start": start, "end": end,
            "content": "\n".join(f"{i}: {l}" for i, l in enumerate(lines[start - 1:end], start))}


def search_source(query: str, limit: int = 60) -> list[dict]:
    rc, out = git("grep", "-n", "-I", "-i", "--", query)
    hits = []
    for line in out.splitlines()[:limit]:
        parts = line.split(":", 2)
        if len(parts) == 3:
            hits.append({"path": parts[0], "line": int(parts[1]) if parts[1].isdigit() else 0, "text": parts[2].strip()[:200]})
    return hits


# ===================================================================== tasks & workspaces
def _task(kind: str, title: str, goal: str, target: str | None = None, proposal_id: int | None = None) -> int:
    tid = db.insert("dev_tasks", kind=kind, title=title[:200], goal=goal, status="created", target=target,
                    proposal_id=proposal_id, log="", created_at=now(), updated_at=now())
    bus.publish("evolution.task", {"id": tid, "status": "created", "title": title})
    return tid


def log_task(tid: int, line: str, status: str | None = None, **fields) -> None:
    row = db.one("SELECT log FROM dev_tasks WHERE id=?", (tid,))
    log = (row["log"] if row else "") + f"[{time.strftime('%H:%M:%S')}] {line}\n"
    upd = {"log": log[-20000:], "updated_at": now(), **fields}
    if status:
        upd["status"] = status
    db.update("dev_tasks", tid, **upd)
    bus.publish("evolution.task", {"id": tid, "status": status, "line": line})


def tasks(limit: int = 50) -> list[dict]:
    rows = db.query("SELECT * FROM dev_tasks ORDER BY id DESC LIMIT ?", (limit,))
    for r in rows:
        try:
            r["result"] = json.loads(r["result"]) if r["result"] else None
        except ValueError:
            pass
    return rows


def get_task(tid: int) -> dict:
    r = db.one("SELECT * FROM dev_tasks WHERE id=?", (tid,))
    if not r:
        raise KeyError(f"Development task #{tid} not found")
    if r["result"]:
        try:
            r["result"] = json.loads(r["result"])
        except ValueError:
            pass
    return r


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:40] or "change"


def create_worktree(tid: int, title: str) -> tuple[Path, str]:
    rc, dirty = git("status", "--porcelain")
    branch = f"dev/{tid}-{_slug(title)}"
    path = WORKSPACES / f"task-{tid}"
    if path.exists():
        git("worktree", "remove", "--force", str(path))
        shutil.rmtree(path, ignore_errors=True)
    git("worktree", "prune")
    rc, out = git("worktree", "add", "-b", branch, str(path), "HEAD")
    if rc:
        raise RuntimeError(f"Could not create worktree: {out}")
    return path, branch


def _safe_rel(path: str) -> str:
    rel = Path(path)
    if rel.is_absolute() or ".." in rel.parts or any(part in SKIP_DIRS for part in rel.parts):
        raise ValueError(f"Refusing to write outside the repository: {path}")
    return str(rel)


def apply_files(tree: Path, files: list[dict]) -> list[str]:
    changed = []
    for f in files:
        rel = _safe_rel(f["path"])
        dest = tree / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        content = f["content"]
        if not content.endswith("\n"):
            content += "\n"
        dest.write_text(content)
        changed.append(rel)
    return changed


def fingerprint(files: list[dict]) -> str:
    h = hashlib.sha256()
    for f in sorted(files, key=lambda x: x["path"]):
        h.update(f["path"].encode())
        h.update(re.sub(r"\s+", " ", f["content"]).encode())
    return h.hexdigest()[:24]


CODE_SYSTEM = """You are the senior software engineer inside JARVIS, a Python 3.14 FastAPI personal assistant running on Kali Linux.
You modify JARVIS's own code. Rules:
- Return ONLY JSON: {"summary": str, "files": [{"path": "relative/path.py", "content": "COMPLETE new file content"}], "tests": [{"path": "tests/test_x.py", "content": "..."}], "notes": str}
- Always return complete file contents (never diffs or ellipses). Keep unrelated code unchanged.
- Add or update pytest tests under tests/ that prove the change. Use expectations that are trivially verifiable (short inputs, obvious outputs). Tests must run offline (env JARVIS_OFFLINE_TESTS=1): no network, no OpenAI calls, no real sound/display.
- Never weaken security: do not modify security/, updater/, the permission/approval system, authentication or sandbox unless explicitly asked, and never add code that disables safeguards.
- Prefer small, safe, well-scoped changes. Follow existing style and patterns."""


def prepare_core_change(goal: str, files: list[str] | None = None, kind: str = "upgrade", proposal_id: int | None = None,
                        extra_context: str = "", task_id: int | None = None, error_ref: str | None = None) -> dict:
    """Implement ``goal`` on an isolated branch; returns branch + validation (nothing goes live)."""
    autonomy.require("develop")
    tid = task_id or _task(kind, goal[:80], goal, proposal_id=proposal_id)
    try:
        if not files:
            log_task(tid, "Selecting relevant files", "planning")
            pmap = "\n".join(f"{m['path']} ({m['lines']} lines) – {m['summary']}" for m in project_map())
            sel = ai_json(f"Goal: {goal}\n{extra_context}\n\nProject files:\n{pmap}\n\nReturn {{\"files\": [up to 6 existing paths most relevant to change], \"reason\": str}}",
                          "You are a precise software architect. Return JSON only.", "dev-plan", 2000)
            files = [f for f in sel.get("files", []) if (ROOT_DIR / f).is_file()][:6]
        tree, branch = create_worktree(tid, goal)
        log_task(tid, f"Workspace {tree} on branch {branch}; context files: {files}", "developing", branch=branch, workspace=str(tree))
        sources = "\n\n".join(f"=== {f} ===\n{(ROOT_DIR / f).read_text()[:40000]}" for f in files)
        failures: list[str] = []
        last_changes: list[dict] = []
        tried = set(history.failed_approaches(error_ref or f"task:{tid}"))
        for attempt in range(1, MAX_ATTEMPTS + 1):
            db.update("dev_tasks", tid, attempts=attempt)
            prompt = (f"Goal: {goal}\n{extra_context}\n\nCurrent files:\n{sources}\n\n"
                      + (("Your previous attempt FAILED validation. Your previous changes:\n"
                          + "\n".join(f"=== {c['path']} ===\n{c['content'][:30000]}" for c in last_changes)
                          + "\n\nFailures:\n" + failures[-1]
                          + "\n\nFix with minimal changes: decide for each failure whether the code or the test expectation is wrong "
                            "(reason step by step), correct it, keep what passed. Return ALL changed files again.")
                         if failures and last_changes else (f"Previous attempt failed:\n{failures[-1]}" if failures else "")))
            guidance, escalate = retry_guidance(failures)
            log_task(tid, f"Attempt {attempt}: generating code with {dev_model(escalate)}"
                          + (" – repeated identical failure, escalating" if guidance else ""))
            out = ai_json(prompt + guidance, CODE_SYSTEM, "dev-code", 32000 if escalate else 16000, escalate=escalate)
            changes = (out.get("files") or []) + (out.get("tests") or [])
            if not changes:
                failures.append("Model returned no file changes.")
                continue
            fp = fingerprint(changes)
            if fp in tried:
                failures.append("Generated an identical change to a previously failed attempt; must differ.")
                log_task(tid, "Identical to a failed attempt – rejected without testing")
                continue
            last_changes = changes
            git("checkout", "--", ".", cwd=tree)
            git("clean", "-fdq", cwd=tree)
            changed = apply_files(tree, changes)
            protected = autonomy.touches_protected(changed)
            log_task(tid, f"Wrote {len(changed)} file(s): {changed}" + (f" – PROTECTED paths touched: {protected}" if protected else ""))
            result = testing.validate_tree(tree, f"task-{tid}", changed)
            review = None
            if result["passed"]:
                git("add", "-A", cwd=tree)
                rc, staged = git("diff", "--cached", cwd=tree, timeout=60)
                review = review_change(goal, staged, dev_selection(escalate))
                log_task(tid, f"Review by {review['reviewer'] or 'nobody'}: {review['verdict']}"
                              + (f" – {'; '.join(review['blocking_issues'])[:300]}" if review["blocking_issues"] else ""))
                if review["verdict"] == "changes_required":
                    git("reset", "-q", cwd=tree)
                    failures.append("Tests passed, but an independent review found blocking issues:\n- "
                                    + "\n- ".join(review["blocking_issues"]))
                    history.record("failed_change", f"Attempt {attempt} for task #{tid} rejected in review",
                                   {"fingerprint": fp, "issues": review["blocking_issues"]}, ref=error_ref or f"task:{tid}", outcome="failed")
                    tried.add(fp)
                    continue
                git("-c", "user.name=JARVIS", "-c", "user.email=jarvis@localhost", "commit", "-q", "-m",
                    f"{kind}: {goal[:60]}\n\n{out.get('summary', '')}\n\nTask #{tid}, validation run #{result['run_id']}", cwd=tree)
                rc, diffstat = git("diff", "--stat", "HEAD~1", cwd=tree)
                rc, commit = git("rev-parse", "--short", "HEAD", cwd=tree)
                res = {"ok": True, "task_id": tid, "branch": branch, "commit": commit, "changed": changed,
                       "summary": out.get("summary"), "validation_run": result["run_id"], "diffstat": diffstat,
                       "protected_paths": protected, "requires_local_approval": bool(protected), "review": review,
                       "next": "Deploy with deploy_upgrade (approval required; staged tests, backup and automatic rollback)."}
                log_task(tid, f"Validation passed (run #{result['run_id']}); committed {commit}", "ready", result=json.dumps(res))
                history.record(kind if kind != "upgrade" else "module", f"Prepared: {goal[:120]}",
                               {"branch": branch, "changed": changed, "run": result["run_id"]}, ref=f"task:{tid}", outcome="ready")
                return res
            failures.append("\n".join(result["failed"])[:3000] + "\n" + _stage_output(result))
            history.record("failed_change", f"Attempt {attempt} for task #{tid} failed validation",
                           {"fingerprint": fp, "failed": result["failed"]}, ref=error_ref or f"task:{tid}", outcome="failed")
            tried.add(fp)
            log_task(tid, f"Attempt {attempt} failed: {'; '.join(result['failed'])[:300]}")
        res = {"ok": False, "task_id": tid, "branch": branch, "error": f"No passing change after {MAX_ATTEMPTS} attempts",
               "failures": [f[:800] for f in failures]}
        log_task(tid, res["error"], "failed", result=json.dumps(res))
        history.record("bug", f"Unresolved: {goal[:120]}", {"failures": res["failures"]}, ref=error_ref or f"task:{tid}", outcome="unresolved")
        return res
    except autonomy.NotAllowed:
        raise
    except Exception as exc:
        log_task(tid, f"Error: {exc}", "failed", result=json.dumps({"ok": False, "error": str(exc)}))
        raise


def _stage_output(result: dict) -> str:
    for s in result["stages"]:
        if not s["passed"] and isinstance(s.get("data"), dict) and s["data"].get("output"):
            return s["data"]["output"][-2500:]
    return ""


def task_diff(tid: int) -> str:
    t = get_task(tid)
    if not t.get("branch"):
        return ""
    rc, out = git("diff", f"HEAD...{t['branch']}", "--", ".", timeout=60)
    return out[-60000:]


def deploy_task(tid: int) -> dict:
    t = get_task(tid)
    if t["status"] != "ready" or not t.get("branch"):
        raise ValueError(f"Task #{tid} is not ready to deploy (status {t['status']})")
    from updater.manager import updater
    res = updater.apply(t["branch"], kind="upgrade")
    db.update("dev_tasks", tid, status="deployed" if res.get("ok") else "deploy_failed", updated_at=now())
    history.record("upgrade", f"Deploy task #{tid} ({t['title']})", {"result": res.get("error") or "applied"},
                   ref=f"task:{tid}", outcome="applied" if res.get("ok") else "failed")
    return res


def cleanup_workspace(tid: int) -> None:
    path = WORKSPACES / f"task-{tid}"
    git("worktree", "remove", "--force", str(path))
    shutil.rmtree(path, ignore_errors=True)
