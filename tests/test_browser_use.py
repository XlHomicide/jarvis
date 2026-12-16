"""Browser Use module: the one-retry-on-transient-timeout behaviour of check_connection()."""
import modules.browser_use as bu


class FakeResult:
    def __init__(self, returncode, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _module(monkeypatch):
    monkeypatch.setattr(bu, "_browser", lambda: "/usr/bin/chromium")
    monkeypatch.setattr(bu.BrowserUse, "_sandbox", lambda self, ws, env=None: [])
    monkeypatch.setattr(bu, "module_python", lambda mid: __import__("pathlib").Path("/usr/bin/python3"))
    monkeypatch.setattr(bu.BrowserUse, "version", lambda self: "1.0.9")
    return bu.BrowserUse()


def test_succeeds_immediately_without_retry(monkeypatch):
    m = _module(monkeypatch)
    calls = []
    monkeypatch.setattr(bu.subprocess, "run", lambda *a, **k: (calls.append(1), FakeResult(0, stdout="ok"))[1])
    ok, detail = m.check_connection()
    assert ok and "launched" in detail and len(calls) == 1


def test_retries_once_on_devtools_timeout_then_succeeds(monkeypatch):
    m = _module(monkeypatch)
    calls = []

    def fake_run(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            return FakeResult(1, stderr="RuntimeError: chromium did not open its DevTools port within 30s")
        return FakeResult(0, stdout="ok")

    monkeypatch.setattr(bu.subprocess, "run", fake_run)
    ok, detail = m.check_connection()
    assert ok and len(calls) == 2


def test_does_not_retry_a_different_failure(monkeypatch):
    m = _module(monkeypatch)
    calls = []
    monkeypatch.setattr(bu.subprocess, "run",
                         lambda *a, **k: (calls.append(1), FakeResult(1, stderr="ModuleNotFoundError: no browser_use"))[1])
    try:
        m.check_connection()
        assert False, "expected ModuleError"
    except bu.ModuleError as exc:
        assert "ModuleNotFoundError" in str(exc) and len(calls) == 1


def test_two_devtools_timeouts_in_a_row_still_raises(monkeypatch):
    m = _module(monkeypatch)
    calls = []
    monkeypatch.setattr(bu.subprocess, "run",
                         lambda *a, **k: (calls.append(1), FakeResult(1, stderr="did not open its DevTools port within 30s"))[1])
    try:
        m.check_connection()
        assert False, "expected ModuleError"
    except bu.ModuleError as exc:
        assert "DevTools" in str(exc) and len(calls) == 2
