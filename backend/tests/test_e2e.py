"""End-to-end: start the real server process and drive the HUD in Chromium.

Run with: JARVIS_RUN_E2E=1 pytest backend/tests/test_e2e.py
Requires Node.js with the Playwright package and its Chromium build available.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

pytestmark = pytest.mark.e2e
ROOT = Path(__file__).resolve().parents[2]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_hud_end_to_end(tmp_path):
    if not shutil.which("node"):
        pytest.skip("node not installed")
    home = tmp_path / "home"
    port = free_port()
    victim = tmp_path / "victim-dir"
    victim.mkdir()
    (victim / "important.txt").write_text("do not delete")
    env = dict(os.environ, JARVIS_HOME=str(home), PYTHONPATH=str(ROOT / "backend"), JARVIS_SERVER__OPEN_UI_ON_START="false")
    env.pop("OPENAI_API_KEY", None)
    proc = subprocess.Popen([sys.executable, "-m", "jarvis", "serve", "--port", str(port), "--no-ui", "--quiet"], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1)
                break
            except OSError:
                time.sleep(0.2)
        token = (home / "secrets" / "owner.token").read_text().strip()
        artifacts = ROOT / "test-artifacts"
        artifacts.mkdir(exist_ok=True)
        node_path = subprocess.run(["npm", "root", "-g"], capture_output=True, text=True).stdout.strip()
        r = subprocess.run(["node", str(Path(__file__).parent / "e2e" / "ui_smoke.js"), f"http://127.0.0.1:{port}", token, str(artifacts)],
                           capture_output=True, text=True, timeout=300,
                           env=dict(os.environ, NODE_PATH=node_path, E2E_VICTIM=str(victim)))
        line = (r.stdout.strip().splitlines() or ["{}"])[-1]
        data = json.loads(line)
        assert "fatal" not in data, data
        res = data["results"]
        # the only expected browser error is the 403 for the action we deliberately denied
        unexpected = [e for e in data["errors"] if "status of 403" not in e]
        assert not unexpected, unexpected
        assert sum("status of 403" in e for e in data["errors"]) <= 1
        assert res["boot_lines"] >= 10 and res["token_removed_from_url"]
        assert res["chat"] == "ok" and res["tool_chip"] >= 1
        assert res["approval_risk"].lower().startswith("high") and res["denied_in_console"]
        assert victim.exists() and (victim / "important.txt").exists()  # denial was honoured
        assert res["estop_active"] and res["estop_resumed"]
        assert res["theme_after_reload"] == "mark-vii"
        assert res["lock_screen"] and res["mobile_overflow"] is False
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
    out = proc.stdout.read().decode(errors="replace") if proc.stdout else ""
    assert "Traceback" not in out, out[-3000:]
