"""The device companion script (companion/jarvis_companion.py): OS-aware command execution (PowerShell on
Windows, not cmd.exe), a timeout that kills the whole process tree rather than leaving an orphan running,
and live progress reporting while a job is still in flight."""
import subprocess
import sys
import time
from unittest import mock

import pytest

from companion import jarvis_companion as c


def test_argv_for_shell_uses_powershell_on_windows(monkeypatch):
    monkeypatch.setattr(c.platform, "system", lambda: "Windows")
    argv, use_shell = c._argv_for("shell", "Get-Process")
    assert use_shell is False
    assert argv[0] == "powershell" and "Get-Process" in argv


def test_argv_for_shell_uses_the_system_shell_elsewhere(monkeypatch):
    monkeypatch.setattr(c.platform, "system", lambda: "Linux")
    argv, use_shell = c._argv_for("shell", "echo hi")
    assert use_shell is True and argv == "echo hi"


def test_argv_for_python_never_uses_a_shell(monkeypatch):
    monkeypatch.setattr(c.platform, "system", lambda: "Linux")
    argv, use_shell = c._argv_for("python", "print(1)")
    assert use_shell is False and argv[0] == sys.executable and argv[-1] == "print(1)"


def test_run_job_captures_stdout_and_stderr_separately():
    r = c.run_job("http://127.0.0.1:1", "dev", "tok", {"id": 1, "kind": "shell", "script": "echo out; echo err 1>&2", "timeout": 5})
    assert r["result"]["stdout"] == "out\n" and r["result"]["stderr"] == "err\n" and r["result"]["exit_code"] == 0


def test_run_job_python_kind():
    r = c.run_job("http://127.0.0.1:1", "dev", "tok", {"id": 2, "kind": "python", "script": "print(1+1)", "timeout": 5})
    assert r["result"]["stdout"] == "2\n" and r["result"]["exit_code"] == 0


@pytest.mark.skipif(sys.platform == "win32", reason="process-group kill is POSIX-specific here")
def test_timeout_kills_the_whole_process_tree_not_just_the_shell():
    start = time.time()
    r = c.run_job("http://127.0.0.1:1", "dev", "tok", {"id": 3, "kind": "shell", "script": "sleep 5", "timeout": 1})
    elapsed = time.time() - start
    assert r["error"] == "timed out after 1s" and r["result"]["exit_code"] is None
    assert elapsed < 3  # would be ~5s if the orphaned `sleep` kept the pipe open after a shallow kill
    time.sleep(0.3)
    assert "sleep 5" not in subprocess.run(["pgrep", "-af", "^sleep 5$"], capture_output=True, text=True).stdout


def test_progress_is_reported_while_the_job_runs():
    calls = []
    with mock.patch.object(c, "_post", lambda server, path, body, token: calls.append((path, body)) or {}):
        c.run_job("http://127.0.0.1:1", "dev", "tok", {"id": 4, "kind": "shell",
                   "script": "for i in 1 2 3; do echo line$i; sleep 1; done", "timeout": 5})
    assert calls, "expected at least one progress ping for a multi-second job"
    assert all("/progress?device_id=dev" in p for p, _ in calls)
    assert any("line" in b.get("stdout", "") for _, b in calls)


def test_a_broken_command_reports_a_real_error_not_a_hang():
    r = c.run_job("http://127.0.0.1:1", "dev", "tok", {"id": 5, "kind": "shell", "script": "exit 7", "timeout": 5})
    assert r["result"]["exit_code"] == 7 and r["error"] is None
