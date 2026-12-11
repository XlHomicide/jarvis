"""Real restart check: starts the isolated JARVIS (port 8790, throw-away data dir), creates data, kills the process with SIGKILL while an agent task,
a workflow run and a remote command are in flight, starts it again on the SAME data directory and verifies what survived and what was marked interrupted.
Usage: .venv/bin/python tests/browser/restart_check.py   (from the repo root)"""
import json, os, shutil, signal, subprocess, sys, time, urllib.request
BASE = "http://127.0.0.1:8790"; SANDBOX = "/tmp/jarvis-restart-check"; R = []
log = lambda n, ok, d="": R.append(f"{'PASS' if ok else 'FAIL'}  {n}{'  – ' + d if d else ''}")
env = {**os.environ, "TEST_FAKE_MODEL": "1", "CITY_JOB_DELAY": "99999"}
shutil.rmtree(SANDBOX, ignore_errors=True); os.makedirs(SANDBOX)
src = open("tests/browser/harness_server.py").read().replace("/tmp/jarvis-browser-tests", SANDBOX)
open(f"{SANDBOX}/harness.py", "w").write(src)

def start():
    p = subprocess.Popen([".venv/bin/python", f"{SANDBOX}/harness.py"], env=env, stdout=open(f"{SANDBOX}/server.log", "ab"), stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(90):
        try:
            urllib.request.urlopen(BASE + "/api/health", timeout=2); return p
        except Exception: time.sleep(1)
    raise SystemExit("server did not start")
def token():
    for r, _, fs in os.walk(SANDBOX):
        if "desktop.token" in fs: return open(os.path.join(r, "desktop.token")).read().strip()
def api(path, body=None, method=None):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None, method=method or ("POST" if body is not None else "GET"), headers={"Authorization": f"Bearer {token()}", "Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=30).read() or b"{}")
def wait(fn, t=30):
    end = time.time() + t
    while time.time() < end:
        v = fn()
        if v: return v
        time.sleep(0.4)
    return None

p = start()
proj = api("/api/intel/projects", {"name": "Survivor", "description": "must survive", "context": "ctx-survives"})
api("/api/intel/decisions", {"project_id": proj["id"], "decision": "keep data across restarts"})
api("/api/intel/remember", {"content": "remember me after restart", "kind": "note", "project_id": proj["id"]})
wf = api("/api/workflows", {"name": "Survivor flow", "graph": {"nodes": [{"id": "d", "type": "delay", "params": {"seconds": 120}}], "edges": []}})
run = api(f"/api/workflows/{wf['id']}/run", {})
t1 = api("/api/agentnet/tasks", {"instruction": "slow job that will be interrupted", "role": "research"})
t2 = api("/api/agentnet/tasks", {"instruction": "second job queued behind it", "role": "research"})
cmd = api("/api/remote/commands", {"kind": "task", "command": "slow remote task"})
wait(lambda: api(f"/api/agentnet/tasks/{t1['id']}")["status"] == "running", 20)
log("before the crash: an agent task is running, one is queued, a workflow run is active", api(f"/api/agentnet/tasks/{t1['id']}")["status"] == "running" and api(f"/api/agentnet/tasks/{t2['id']}")["status"] == "queued" and api(f"/api/workflows/runs/{run['run']}")["status"] == "running")
os.killpg(p.pid, signal.SIGKILL); p.wait(); time.sleep(2)          # hard crash: no shutdown handlers run
p = start()
proj2 = api(f"/api/intel/projects/{proj['id']}")
log("project, its context, decision and memory survived the restart", proj2["context"] == "ctx-survives" and proj2["decisions"][0]["decision"] == "keep data across restarts" and proj2["memories"][0]["content"] == "remember me after restart")
log("the saved workflow survived", any(w["id"] == wf["id"] for w in api("/api/workflows")))
r2 = api(f"/api/workflows/runs/{run['run']}")
log("the workflow run that was active is marked interrupted (not silently lost or re-run)", r2["status"] == "interrupted" and "restarted" in r2["error"] and r2["finished_at"], r2["status"])
a1 = api(f"/api/agentnet/tasks/{t1['id']}")
log("the agent task that was running is marked interrupted with the reason", a1["status"] == "interrupted" and "restarted" in a1["error"], a1["status"])
log("its history/log is still there", any("interrupted" in l["message"] for l in a1["logs"]))
a2 = api(f"/api/agentnet/tasks/{t2['id']}")
log("the queued task was not lost (still queued in offline test mode; resumes in normal mode)", a2["status"] in ("queued", "running", "done"), a2["status"])
c2 = api(f"/api/remote/commands/{cmd['id']}")
log("the remote command that was in flight is marked interrupted", c2["status"] == "interrupted", c2["status"])
retry = api(f"/api/agentnet/tasks/{t1['id']}/retry", {})
log("Retry re-runs the interrupted task to completion", bool(wait(lambda: api(f"/api/agentnet/tasks/{t1['id']}")["status"] == "done", 40)))
ops = api("/api/ops")
log("the Operations Centre lists the interrupted work as failed", any(i["id"] == f"workflow:{run['run']}" and i["status"] == "failed" for i in ops["items"]))
os.killpg(p.pid, signal.SIGKILL)
print("\n".join(R)); sys.exit(1 if any(x.startswith("FAIL") for x in R) else 0)
