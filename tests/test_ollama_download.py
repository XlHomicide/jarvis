"""The Ollama download resumes after a stalled connection instead of hanging, and still verifies SHA-256."""
import contextlib
import hashlib

import httpx
import pytest

from modules import ollama

DATA = bytes(range(256)) * 8192          # 2 MiB


class Resp:
    def __init__(self, start, fail_at=None):
        self.status_code = 206 if start else 200
        self.start, self.fail_at = start, fail_at

    def raise_for_status(self):
        pass

    def iter_bytes(self, n):
        pos = self.start
        while pos < len(DATA):
            if self.fail_at is not None and pos >= self.fail_at:
                raise httpx.ReadTimeout("stalled")
            yield DATA[pos:pos + n]
            pos += n


def _run(monkeypatch, tmp_path, digest):
    calls = []

    @contextlib.contextmanager
    def stream(method, url, headers=None, **kw):
        start = int(headers["Range"][6:-1]) if headers else 0
        calls.append(start)
        yield Resp(start, fail_at=1 << 20 if not headers else None)
    monkeypatch.setattr(ollama, "HOME", tmp_path)
    monkeypatch.setattr(ollama.time, "sleep", lambda s: None)
    monkeypatch.setattr(ollama.httpx, "get", lambda *a, **k: type("R", (), {"json": lambda self: {
        "tag_name": "v9", "assets": [{"name": "ollama-linux-amd64.tar.zst", "size": len(DATA), "digest": "sha256:" + digest,
                                      "browser_download_url": "https://x"}]}})())
    monkeypatch.setattr(ollama.httpx, "stream", stream)
    monkeypatch.setattr(ollama, "run_logged", lambda *a, **k: (_ for _ in ()).throw(SystemExit("extract reached")))
    log = []
    with pytest.raises(SystemExit, match="extract reached"):
        ollama.Ollama().install(log.append) if hasattr(ollama, "Ollama") else ollama.ollama.install(log.append)
    return calls, log


def test_resumes_after_stall(monkeypatch, tmp_path):
    calls, log = _run(monkeypatch, tmp_path, hashlib.sha256(DATA).hexdigest())
    assert calls == [0, 1 << 20] and "SHA-256 verified" in log and any("resuming" in l for l in log)


def test_bad_digest_still_aborts(monkeypatch, tmp_path):
    with pytest.raises(ollama.ModuleError, match="SHA-256 mismatch"):
        _run(monkeypatch, tmp_path, "0" * 64)
