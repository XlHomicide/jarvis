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
  4. Once active, polls for jobs and runs them: "shell" through the system shell, "python" as a fresh
     `python3 -c <script>` subprocess. Reports real stdout/stderr/exit code back, nothing invented.

Stdlib only (urllib, subprocess, platform) so it needs no extra install on any platform with Python 3.8+.

Usage:  python3 jarvis_companion.py --server http://127.0.0.1:8777 --name "my-laptop"
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import platform
import secrets
import subprocess
import sys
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


def run_job(job: dict) -> dict:
    kind, script, timeout = job["kind"], job["script"], job.get("timeout") or 60
    start = time.time()
    try:
        if kind == "shell":
            p = subprocess.run(script, shell=True, capture_output=True, text=True, timeout=timeout)
        else:  # python
            p = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=timeout)
        return {"result": {"stdout": p.stdout[-20000:], "stderr": p.stderr[-20000:], "exit_code": p.returncode,
                            "duration_s": round(time.time() - start, 2)}, "error": None}
    except subprocess.TimeoutExpired:
        return {"result": None, "error": f"timed out after {timeout}s"}
    except Exception as exc:
        return {"result": None, "error": f"{type(exc).__name__}: {exc}"}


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
        outcome = run_job(job)
        _post(args.server, f"/api/devices/jobs/{job['id']}/complete?device_id={device_id}", outcome, token)


if __name__ == "__main__":
    main()
