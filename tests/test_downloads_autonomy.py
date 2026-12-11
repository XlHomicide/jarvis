"""Download manager, execution preferences (autonomy) and emergency stop."""
import threading
import time

import httpx
import pytest

from core import downloads
from security.execution_prefs import categories, classify_with_autonomy, set_auto_approved


# ------------------------------------------------------------------ downloads
class _FakeResponse:
    def __init__(self, data: bytes, status=200, headers=None):
        self._data = data
        self.status_code = status
        self.headers = headers or {"content-length": str(len(data))}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("boom", request=None, response=self)

    def iter_bytes(self, n):
        for i in range(0, len(self._data), n):
            yield self._data[i:i + n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _wait(did, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        row = downloads.get(did)
        if row["status"] not in ("queued", "downloading"):
            return row
        time.sleep(0.05)
    return downloads.get(did)


def test_download_completes(monkeypatch, tmp_path):
    payload = b"hello world" * 1000
    monkeypatch.setattr(httpx, "stream", lambda *a, **kw: _FakeResponse(payload))
    r = downloads.start("https://example.com/file.bin", dest_dir=str(tmp_path))
    row = _wait(r["download_id"])
    assert row["status"] == "completed"
    assert row["downloaded_bytes"] == len(payload)
    assert (tmp_path / row["filename"]).read_bytes() == payload


def test_download_rejects_non_http(tmp_path):
    with pytest.raises(ValueError):
        downloads.start("ftp://example.com/file", dest_dir=str(tmp_path))


def test_download_checksum_mismatch(monkeypatch, tmp_path):
    payload = b"some bytes"
    monkeypatch.setattr(httpx, "stream", lambda *a, **kw: _FakeResponse(payload))
    r = downloads.start("https://example.com/file2.bin", dest_dir=str(tmp_path), sha256="0" * 64)
    row = _wait(r["download_id"])
    assert row["status"] == "failed"
    assert "Checksum mismatch" in row["error"]
    assert not (tmp_path / row["filename"]).exists()


def test_download_checksum_verified(monkeypatch, tmp_path):
    import hashlib
    payload = b"verified bytes"
    digest = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(httpx, "stream", lambda *a, **kw: _FakeResponse(payload))
    r = downloads.start("https://example.com/file3.bin", dest_dir=str(tmp_path), sha256=digest)
    row = _wait(r["download_id"])
    assert row["status"] == "completed"
    assert row["verified"] == 1


def test_download_http_error(monkeypatch, tmp_path):
    monkeypatch.setattr(httpx, "stream", lambda *a, **kw: _FakeResponse(b"", status=404))
    r = downloads.start("https://example.com/missing.bin", dest_dir=str(tmp_path))
    row = _wait(r["download_id"])
    assert row["status"] == "failed"
    assert row["error"]


def test_cancel_queued_download(tmp_path):
    ev = threading.Event()

    def blocking_stream(*a, **kw):
        ev.wait(5)
        return _FakeResponse(b"x" * 10)
    import httpx as _h
    orig = _h.stream
    try:
        _h.stream = blocking_stream
        r = downloads.start("https://example.com/slow.bin", dest_dir=str(tmp_path))
        out = downloads.cancel(r["download_id"])
        assert out["cancelled"] or downloads.get(r["download_id"])["status"] in ("cancelled", "downloading")
    finally:
        ev.set()
        _h.stream = orig


def test_unknown_download_raises():
    with pytest.raises(KeyError):
        downloads.get(999999)


# ------------------------------------------------------------------ autonomy / execution preferences
def test_categories_cover_mutating_subcommands():
    cats = categories()
    keys = {c["key"] for c in cats}
    assert "git:push" in keys
    assert "npm:install" in keys
    assert all(c["auto_approved"] is False for c in cats)   # nothing pre-approved by default


def test_set_auto_approved_downgrades_risk():
    risk, _ = classify_with_autonomy("git push origin main")
    assert risk == "dangerous"
    set_auto_approved("git:push", True)
    try:
        risk, reason = classify_with_autonomy("git push origin main")
        assert risk == "moderate"
        assert "auto-approved" in reason.lower()
    finally:
        set_auto_approved("git:push", False)


def test_autonomy_never_relaxes_forbidden_or_sudo():
    set_auto_approved("git:push", True)
    try:
        assert classify_with_autonomy("rm -rf /")[0] == "forbidden"
        assert classify_with_autonomy("sudo apt install x")[0] == "dangerous"
        assert classify_with_autonomy("echo hi > /etc/x")[0] == "dangerous"   # shell metacharacters
    finally:
        set_auto_approved("git:push", False)


def test_set_auto_approved_rejects_unknown_key():
    with pytest.raises(ValueError):
        set_auto_approved("not:a-real-category", True)


# ------------------------------------------------------------------ emergency stop (background jobs)
def test_jobs_stop_all(monkeypatch):
    from core.computer_control import jobs

    calls = []
    monkeypatch.setattr(jobs, "_alive", lambda pid, jid: True)
    monkeypatch.setattr(jobs, "stop", lambda jid: calls.append(jid) or {"stopped": True})
    monkeypatch.setattr(jobs.db, "query", lambda *a, **kw: [{"id": 1, "pid": 111}, {"id": 2, "pid": 222}])
    n = jobs.stop_all()
    assert n == 2
    assert calls == [1, 2]


# ------------------------------------------------------------------ real pause/resume against a Range-capable server
def test_pause_resume_real_server(tmp_path):
    import hashlib
    import http.server
    import os
    data = os.urandom(1_500_000)

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            rng = self.headers.get("Range")
            start = int(rng.split("=")[1].split("-")[0]) if rng else 0
            body = data[start:]
            self.send_response(206 if rng else 200)
            if rng:
                self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                for i in range(0, len(body), 65536):
                    self.wfile.write(body[i:i + 65536])
                    time.sleep(0.02)
            except OSError:
                pass

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        did = downloads.start(f"http://127.0.0.1:{srv.server_port}/f.bin", dest_dir=str(tmp_path),
                              sha256=hashlib.sha256(data).hexdigest())["download_id"]
        time.sleep(0.3)
        assert downloads.pause(did)["paused"]
        time.sleep(0.6)
        row = downloads.get(did)
        assert row["status"] == "paused"
        part = next(tmp_path.glob("*.part"))
        assert row["downloaded_bytes"] == part.stat().st_size          # DB matches what is really on disk
        assert downloads.resume(did)["resumed"]
        assert downloads.get(did)["status"] == "queued"                # never shows stale "paused" after resume
        row = _wait(did, 15)
        assert row["status"] == "completed" and row["verified"] == 1
        assert (tmp_path / row["filename"]).read_bytes() == data
    finally:
        srv.shutdown()


# ------------------------------------------------------------------ command chaining
@pytest.mark.parametrize("cmd", ["ls && pwd", "cd /tmp && ls -la | grep x", "git status; git diff", "uname -a || echo failed"])
def test_read_only_chains_run_freely(cmd):
    assert classify_with_autonomy(cmd)[0] == "safe"


@pytest.mark.parametrize("cmd", ["ls > out.txt", "echo `id`", "cat a | sh", "ls && sudo rm x", "ls &", "ls; rm file", "cd /x; git push",
                                 "echo $(whoami)", "ls <<EOF"])
def test_risky_chains_still_need_approval(cmd):
    assert classify_with_autonomy(cmd)[0] == "dangerous"


def test_forbidden_anywhere_in_chain_is_forbidden():
    assert classify_with_autonomy("ls && rm -rf /")[0] == "forbidden"
    assert classify_with_autonomy("mkfs.ext4 /dev/sda1; ls")[0] == "forbidden"


def test_development_preset_and_its_limits():
    from security.execution_prefs import apply_preset
    apply_preset("development", True)
    try:
        assert classify_with_autonomy("npm install && npm run build")[0] == "moderate"
        assert classify_with_autonomy("git commit -m x; git pull")[0] == "moderate"
        for never in ("git push", "git reset --hard", "git clean -fd", "npm publish", "sudo npm install -g x", "npm install > /etc/x"):
            assert classify_with_autonomy(never)[0] == "dangerous", never
    finally:
        apply_preset("development", False)
    assert classify_with_autonomy("npm install")[0] == "dangerous"


def test_preapproved_category_never_waives_other_reasons():
    """Regression: with npm:install pre-approved, 'npm install > /etc/x' used to be downgraded to moderate."""
    from security.execution_prefs import apply_preset
    apply_preset("development", True)
    try:
        for cmd in ("npm install > /etc/x", "npm install $(whoami)", "npm install `id`", "sudo npm install", "npm install < /dev/null"):
            assert classify_with_autonomy(cmd)[0] == "dangerous", cmd
    finally:
        apply_preset("development", False)
