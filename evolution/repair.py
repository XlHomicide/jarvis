"""Self-repair: detect → collect logs → locate component → analyse → patch in isolation → test.

Never claims a fix until the regression suite passes on the patched branch. Failed
attempts are fingerprinted and never repeated; unresolved issues are reported and
recorded as known bugs.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from core.config import ROOT_DIR, settings
from database.db import db
from evolution import autonomy, history

FRAME = re.compile(r'File "([^"]+)", line (\d+), in (\S+)')


def recent_errors(limit: int = 10) -> list[dict]:
    """Tracebacks from the JARVIS log + failing operations from the audit log."""
    out = []
    f = settings.log_dir / "jarvis.log"
    if f.exists():
        text = f.read_text(errors="replace")[-400000:]
        for block in re.findall(r"(Traceback \(most recent call last\):\n(?:[ \t].*\n)+[^\n]+)", text)[-limit:]:
            out.append({"source": "log", "text": block[-4000:], "id": hashlib.sha1(block.encode()).hexdigest()[:12]})
    for r in db.query("SELECT id, action, result, created_at FROM operations WHERE status='error' ORDER BY id DESC LIMIT ?", (limit,)):
        out.append({"source": "operation", "text": f"{r['action']} failed: {r['result']}", "id": f"op{r['id']}", "ts": r["created_at"]})
    return out[-limit * 2:]


def locate(error_text: str) -> list[dict]:
    frames = []
    for path, line, fn in FRAME.findall(error_text):
        p = Path(path)
        try:
            rel = p.resolve().relative_to(ROOT_DIR)
        except ValueError:
            continue
        if ".venv" in rel.parts:
            continue
        frames.append({"path": str(rel), "line": int(line), "function": fn})
    return frames


def error_ref(error_text: str) -> str:
    """The dev_history ref self-repair uses for a given error text – same fingerprint investigate() and
    repair() already compute internally, exposed so callers (the overnight hunt) can check for an existing
    investigation/repair before re-running one."""
    return "err:" + hashlib.sha1(error_text.encode()).hexdigest()[:12]


def investigate(error_text: str) -> dict:
    """Analysis only (allowed in every autonomy mode): component, root cause, strategy."""
    autonomy.require("analyse")
    frames = locate(error_text)
    files = list(dict.fromkeys(f["path"] for f in frames))[-3:]
    snippets = []
    for fr in frames[-4:]:
        lines = (ROOT_DIR / fr["path"]).read_text().splitlines()
        lo, hi = max(0, fr["line"] - 25), min(len(lines), fr["line"] + 25)
        snippets.append(f"=== {fr['path']} lines {lo + 1}-{hi} (error at {fr['line']}) ===\n" +
                        "\n".join(f"{i + 1}: {lines[i]}" for i in range(lo, hi)))
    similar = [h["title"] for h in history.recent(200) if h["kind"] in ("bug", "repair", "failed_change")][:15]
    from evolution.development import ai_json
    out = ai_json(f"Error:\n{error_text[-6000:]}\n\nCode:\n" + "\n\n".join(snippets) +
                  f"\n\nRelated development history:\n{similar}\n\nReturn JSON {{\"component\": str, \"root_cause\": str, \"explanation\": str, "
                  "\"is_code_bug\": bool, \"fix_strategy\": str, \"files_to_change\": [paths], \"user_action\": str or null, \"confidence\": \"low|medium|high\"}",
                  "You are an expert Python/Linux debugger. Be precise; if the error is environmental (missing credentials, network, permissions) say so and set is_code_bug=false.",
                  "repair-investigate", 3000)
    out["frames"] = frames
    out["files_to_change"] = [f for f in out.get("files_to_change", []) if (ROOT_DIR / f).is_file()] or files
    history.record("analysis", f"Investigated error in {out.get('component', '?')}", {"root_cause": out.get("root_cause")},
                   ref=error_ref(error_text), outcome=out.get("confidence"))
    return out


def repair(error_text: str) -> dict:
    """Investigate then prepare a validated fix on an isolated branch (needs approval to deploy)."""
    autonomy.require("develop")
    ref = error_ref(error_text)
    diag = investigate(error_text)
    if not diag.get("is_code_bug", True):
        history.record("bug", f"Not a code defect: {diag.get('component')}", diag, ref=ref, outcome="environmental")
        return {"ok": False, "repaired": False, "reason": "Not a code defect", "investigation": diag}
    from evolution.development import prepare_core_change
    goal = (f"Fix this bug. Root cause: {diag.get('root_cause')}. Strategy: {diag.get('fix_strategy')}. "
            f"Add a regression test reproducing the failure.")
    res = prepare_core_change(goal, diag["files_to_change"], kind="repair", extra_context=f"Error:\n{error_text[-4000:]}",
                              error_ref=ref)
    res["investigation"] = {k: diag.get(k) for k in ("component", "root_cause", "explanation", "confidence")}
    if res.get("ok"):
        history.record("repair", f"Repair prepared for {diag.get('component')}", {"branch": res["branch"]}, ref=ref, outcome="validated")
        res["repaired"] = "validated on branch – deploy to apply"
    else:
        res["repaired"] = False
    return res
