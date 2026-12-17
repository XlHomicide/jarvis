#!/usr/bin/env python3
"""JARVIS universal command-execution companion.

Run this on any device you own and want JARVIS to be able to run commands on (today: tested only on this
same Kali laptop, against a server bound to loopback or reachable over your own Tailscale tailnet — JARVIS
never opens a public port, and this script doesn't either). It:

  1. Generates its own secret token the first time it runs (never typed in, never sent to JARVIS in the
     clear — only its SHA-256 hash is). Stores it next to this script so restarts reuse the same identity.
  2. Asks JARVIS to pair, reporting its *real* detected OS/architecture/Python version.
  3. Waits for the owner to approve pairing from the JARVIS desktop app or with Face ID — the same approval
     floor every other dangerous JARVIS action goes through. Nothing runs before that.
  4. Once active, polls for jobs and runs them: "shell" through PowerShell on Windows (the system shell –
     sh/bash – everywhere else, since cmd.exe isn't what anyone means by "run a shell command" today),
     "python" as a fresh `python3 -c <script>` subprocess. While a job runs, output is streamed back to
     JARVIS incrementally (every ~0.75s) so it can be shown live instead of only once the job finishes.
     Reports real stdout/stderr/exit code back, nothing invented.

Stdlib only (urllib, subprocess, platform, threading) so it needs no extra install on any platform with
Python 3.8+.

Usage:  python3 jarvis_companion.py --server http://127.0.0.1:8777 --name "my-laptop"
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import platform
import secrets
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

TOKEN_FILE = pathlib.Path(__file__).with_name(".jarvis_companion_token")
POLL_INTERVAL_S = 2.0
PAIR_POLL_INTERVAL_S = 3.0


def _token() -> str:
    if TOKEN_FILE.exists():
        return TOKEN_FILE.read_text().strip()
    tok = secrets.token_urlsafe(32)
    TOKEN_FILE.write_text(tok)
    try:
        TOKEN_FILE.chmod(0o600)
    except OSError:
        pass  # best-effort on platforms without POSIX permissions (e.g. some Windows filesystems)
    return tok


def _post(server: str, path: str, body: dict, token: str | None = None) -> dict:
    req = urllib.request.Request(server + path, data=json.dumps(body).encode(), method="POST",
                                  headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"{path} -> HTTP {exc.code}: {exc.read().decode(errors='replace')[:300]}")


def _get(server: str, path: str, token: str | None = None) -> dict:
    req = urllib.request.Request(server + path, headers=({"Authorization": f"Bearer {token}"} if token else {}))
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"{path} -> HTTP {exc.code}: {exc.read().decode(errors='replace')[:300]}")


def pair(server: str, name: str, token: str) -> str:
    body = {"name": name, "os": platform.system(), "arch": platform.machine(), "python_version": platform.python_version(),
            "token_hash": hashlib.sha256(token.encode()).hexdigest()}
    r = _post(server, "/api/devices/pair/start", body)
    device_id = r["device_id"]
    print(f"Pairing requested (device_id={device_id}). Approve it on the JARVIS desktop app or with Face ID...")
    while True:
        status = _get(server, f"/api/devices/pair/{device_id}/status")["status"]
        if status == "active":
            print("Paired.")
            return device_id
        if status == "revoked":
            raise SystemExit("Pairing was rejected or revoked.")
        time.sleep(PAIR_POLL_INTERVAL_S)


def _argv_for(kind: str, script: str) -> tuple[list[str] | str, bool]:
    """(args, use_shell) for subprocess.Popen. Shell commands run through PowerShell on Windows (not
    cmd.exe – that's not what "run a shell command" means to anyone targeting Windows today) and through
    the system shell everywhere else. Python always runs as its own interpreter, no shell involved."""
    if kind == "shell":
        if platform.system() == "Windows":
            return ["powershell", "-NoProfile", "-NonInteractive", "-Command", script], False
        return script, True
    return [sys.executable, "-u", "-c", script], False


def _report_progress(server: str, device_id: str, job_id: int, token: str, stdout: str, stderr: str) -> None:
    try:
        _post(server, f"/api/devices/jobs/{job_id}/progress?device_id={device_id}", {"stdout": stdout, "stderr": stderr}, token)
    except Exception:
        pass  # best-effort live update; a missed one doesn't affect the job's real result


def _kill_tree(proc: subprocess.Popen) -> None:
    """A plain proc.kill() under shell=True only kills the shell, not what it spawned – an orphaned child
    can then keep the output pipes open and the job looks hung well past its timeout. Kill the whole
    process group/tree instead."""
    try:
        if platform.system() == "Windows":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=10)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        pass
    try:
        proc.kill()  # belt and braces if the group/tree kill above didn't reach the top process itself
    except Exception:
        pass


def run_job(server: str, device_id: str, token: str, job: dict) -> dict:
    kind, script, timeout = job["kind"], job["script"], job.get("timeout") or 60
    start = time.time()
    argv, use_shell = _argv_for(kind, script)
    popen_kwargs = {"shell": use_shell, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True, "bufsize": 1}
    if platform.system() == "Windows":
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        popen_kwargs["start_new_session"] = True  # own process group, so a timeout can kill the whole tree
    try:
        proc = subprocess.Popen(argv, **popen_kwargs)
    except Exception as exc:
        return {"result": None, "error": f"{type(exc).__name__}: {exc}"}

    buf = {"stdout": [], "stderr": []}
    lock = threading.Lock()
    last_sent = [0.0]

    def pump(stream, key) -> None:
        for line in iter(stream.readline, ""):
            with lock:
                buf[key].append(line)
                now = time.time()
                if now - last_sent[0] >= 0.75:
                    _report_progress(server, device_id, job["id"], token, "".join(buf["stdout"])[-20000:], "".join(buf["stderr"])[-20000:])
                    last_sent[0] = now
        stream.close()

    threads = [threading.Thread(target=pump, args=(proc.stdout, "stdout"), daemon=True),
               threading.Thread(target=pump, args=(proc.stderr, "stderr"), daemon=True)]
    for t in threads:
        t.start()
    try:
        proc.wait(timeout=timeout)
        timed_out = False
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        proc.wait()
        timed_out = True
    for t in threads:
        t.join(timeout=5)
    with lock:
        out, err = "".join(buf["stdout"])[-20000:], "".join(buf["stderr"])[-20000:]
    if timed_out:
        return {"result": {"stdout": out, "stderr": err, "exit_code": None, "duration_s": round(time.time() - start, 2)},
                "error": f"timed out after {timeout}s"}
    return {"result": {"stdout": out, "stderr": err, "exit_code": proc.returncode, "duration_s": round(time.time() - start, 2)}, "error": None}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--server", required=True, help="JARVIS base URL, e.g. http://127.0.0.1:8777 or your tailnet address")
    ap.add_argument("--name", default=platform.node(), help="Name to show in the JARVIS Devices panel (default: this hostname)")
    args = ap.parse_args()

    token = _token()
    device_id = pair(args.server, args.name, token)
    print(f"Listening for jobs on behalf of {args.name} ({platform.system()} {platform.machine()})...")
    while True:
        try:
            job = _get(args.server, f"/api/devices/jobs?device_id={device_id}", token)
        except RuntimeError as exc:
            print(f"poll error: {exc}", file=sys.stderr)
            time.sleep(POLL_INTERVAL_S)
            continue
        if not job:
            time.sleep(POLL_INTERVAL_S)
            continue
        print(f"Running job #{job['id']} ({job['kind']})...")
        outcome = run_job(args.server, device_id, token, job)
        _post(args.server, f"/api/devices/jobs/{job['id']}/complete?device_id={device_id}", outcome, token)


if __name__ == "__main__":
    main()
