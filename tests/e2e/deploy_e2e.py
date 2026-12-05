"""E2E scenario 11 – safe deployment pipeline, run in a DISPOSABLE CLONE (never the live install).

A: validated upgrade branch → staged tests → DB backup → merge → migrate → restart → post-restart verification
B: branch whose tests fail → aborted in staging, live HEAD and DB unchanged
C: post-restart health failure (fault injected: an agent missing) → automatic code + DB rollback
D: core repeatedly fails to start after an update → pre-start guard (updater/verify.py) rolls back
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[2]
# not under /tmp: the sandbox mounts a private tmpfs over /tmp, which would hide the clone's interpreter
_base = Path.home() / ".local/share/jarvis-core/e2e-work"
_base.mkdir(parents=True, exist_ok=True)
work = Path(tempfile.mkdtemp(prefix="deploy-", dir=_base))
clone, data = work / "JARVIS", work / "data"
subprocess.run(["git", "clone", "-q", str(SRC), str(clone)], check=True)
subprocess.run(["git", "checkout", "-q", subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=SRC, capture_output=True, text=True).stdout.strip()], cwd=clone, check=True)
(clone / ".venv").symlink_to(SRC / ".venv")
with open(clone / ".git/info/exclude", "a") as fh:
    fh.write("\n.venv\n")
ENV = {**os.environ, "JARVIS_DATA_DIR": str(data), "JARVIS_CONFIG_DIR": str(work / "config"), "JARVIS_RESTART_CMD": "true",
       "PYTHONPATH": str(clone), "OPENAI_API_KEY": "", "FISH_AUDIO_API_KEY": ""}
PY = str(SRC / ".venv/bin/python")
results = []


def sh(*a, cwd=clone):
    return subprocess.run(list(a), cwd=cwd, capture_output=True, text=True, env=ENV, timeout=1200)


def py(code):
    p = sh(PY, "-c", "from database.db import db; db.migrate(); import agents\n" + code)
    if p.returncode:
        raise RuntimeError(p.stderr[-3000:])
    return json.loads(p.stdout.strip().splitlines()[-1])


def head():
    return sh("git", "rev-parse", "--short", "HEAD").stdout.strip()


def git_commit(branch, path, content, msg):
    sh("git", "checkout", "-q", "-b", branch)
    (clone / path).write_text(content)
    sh("git", "add", "-A")
    sh("git", "-c", "user.name=e2e", "-c", "user.email=e2e@localhost", "commit", "-q", "-m", msg)
    sh("git", "checkout", "-q", "-")


def check(name, fn):
    try:
        d = fn()
        results.append({"case": name, "passed": True, "detail": d})
        print(f"PASS {name}: {d}")
    except Exception as exc:
        results.append({"case": name, "passed": False, "detail": f"{type(exc).__name__}: {exc}"})
        print(f"FAIL {name}: {type(exc).__name__}: {exc}")


py("db.insert('notes', title='canary', body='before', created_at=1, updated_at=1); print('{}')")
base = head()


def case_a():
    git_commit("dev/good", "tests/test_e2e_marker.py", "def test_marker():\n    assert 2 + 2 == 4\n", "good upgrade")
    r = py("from updater.manager import updater, VERIFY_MARKER; import json\n"
           "r = updater.apply('dev/good', kind='upgrade'); print(json.dumps({'ok': r['ok'], 'marker': VERIFY_MARKER.exists(), 'err': r.get('error')}))")
    assert r["ok"] and r["marker"], r
    assert head() != base and (clone / "tests/test_e2e_marker.py").exists()
    v = py("from updater.manager import updater; import json; print(json.dumps(updater.verify_after_restart()))")
    assert v["verified"], v
    st = py("import json; print(json.dumps(db.one('SELECT status, backup_path FROM updates ORDER BY id DESC LIMIT 1')))")
    assert st["status"] == "verified" and Path(st["backup_path"]).exists()
    return f"{base} → {head()}; staged tests passed; backup {Path(st['backup_path']).name}; verified after restart"


def case_b():
    before = head()
    git_commit("dev/bad", "tests/test_e2e_broken.py", "def test_broken():\n    assert False, 'deliberately failing'\n", "bad upgrade")
    r = py("from updater.manager import updater; import json\nr = updater.apply('dev/bad', kind='upgrade'); print(json.dumps({'ok': r['ok'], 'err': r.get('error')}))")
    assert not r["ok"] and "Tests failed" in r["err"], r
    assert head() == before and not (clone / "tests/test_e2e_broken.py").exists()
    return f"aborted in staging ({r['err']}); HEAD still {before}"


def case_c():
    git_commit("dev/runtime", "tests/test_e2e_marker2.py", "def test_marker2():\n    assert True\n", "upgrade that fails health check")
    before = head()
    r = py("from updater.manager import updater; import json\nr = updater.apply('dev/runtime', kind='upgrade'); print(json.dumps({'ok': r['ok']}))")
    assert r["ok"] and head() != before
    py("db.execute(\"UPDATE notes SET body='changed-by-new-version' WHERE title='canary'\"); print('{}')")
    v = py("from core.orchestration.registry import registry; registry.agents.pop('market')  # FAULT INJECTION\n"
           "from updater.manager import updater; import json; print(json.dumps(updater.verify_after_restart()))")
    assert v["verified"] is False and head() == before, (v, head())
    body = py("import json; print(json.dumps(db.one(\"SELECT body FROM notes WHERE title='canary'\")))")["body"]
    assert body == "before", body
    return f"health check failed ({v['problems']}) → code rolled back to {head()}, database restored (canary='{body}')"


def case_d():
    before = head()
    git_commit("dev/crash", "tests/test_e2e_marker3.py", "def test_marker3():\n    assert True\n", "upgrade whose core will not start")
    r = py("from updater.manager import updater; import json\nr = updater.apply('dev/crash', kind='upgrade'); print(json.dumps({'ok': r['ok']}))")
    assert r["ok"] and head() != before
    outs = [sh(PY, str(clone / "updater/verify.py")).stdout.strip() + sh(PY, str(clone / "updater/verify.py")).stderr.strip() for _ in range(2)]
    outs += [sh(PY, str(clone / "updater/verify.py")).stderr.strip() for _ in range(2)]
    assert head() == before, (head(), outs)
    assert (data / "last_auto_rollback.json").exists() and not (data / "pending_verification.json").exists()
    return f"after repeated failed starts the pre-start guard restored {before}"


for name, fn in [("A validated deploy + verification", case_a), ("B failing tests abort", case_b),
                 ("C health failure auto-rollback", case_c), ("D pre-start guard rollback", case_d)]:
    check(name, fn)
print(f"\n{sum(r['passed'] for r in results)}/{len(results)} deployment cases passed")
out = Path.home() / ".local/share/jarvis-core/e2e"
out.mkdir(parents=True, exist_ok=True)
(out / "deploy-latest.json").write_text(json.dumps(results, indent=2))
shutil.rmtree(work, ignore_errors=True)
sys.exit(0 if all(r["passed"] for r in results) else 1)
