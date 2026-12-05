"""Local Whisper speech-to-text service (loopback only). Run with the whisper module venv's python.

POST /transcribe?language=en  (body: audio bytes, any format ffmpeg reads) → {"text", "language", "seconds"}
GET  /health → {"ok", "model", "loaded"}
The model is loaded on first use and unloaded after IDLE seconds to free memory.
"""
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

MODEL = os.environ.get("WHISPER_MODEL", "base")
ROOT = os.environ.get("WHISPER_ROOT", os.path.expanduser("~/.cache/whisper"))
PORT = int(os.environ.get("WHISPER_PORT", "8781"))
IDLE = int(os.environ.get("WHISPER_IDLE", "600"))
_model = None
_last = 0.0
_lock = threading.Lock()


def model():
    global _model, _last
    with _lock:
        if _model is None:
            import whisper
            _model = whisper.load_model(MODEL, device="cpu", download_root=ROOT)
        _last = time.time()
        return _model


def reaper():
    global _model
    while True:
        time.sleep(30)
        with _lock:
            if _model is not None and time.time() - _last > IDLE:
                _model = None
                import gc
                gc.collect()


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path.startswith("/health"):
            import importlib.metadata as md
            self._send(200, {"ok": True, "model": MODEL, "loaded": _model is not None,
                             "version": md.version("openai-whisper")})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        u = urlparse(self.path)
        if u.path != "/transcribe":
            return self._send(404, {"error": "not found"})
        n = int(self.headers.get("Content-Length", 0))
        if n <= 0 or n > 50 * 2**20:
            return self._send(400, {"error": "audio body required (max 50 MB)"})
        lang = (parse_qs(u.query).get("language") or [None])[0] or None
        data = self.rfile.read(n)
        t0 = time.time()
        with tempfile.NamedTemporaryFile(suffix=".audio") as f:
            f.write(data)
            f.flush()
            try:
                r = model().transcribe(f.name, language=lang, fp16=False)
            except Exception as exc:
                return self._send(500, {"error": f"{type(exc).__name__}: {exc}"})
        self._send(200, {"text": r.get("text", "").strip(), "language": r.get("language"),
                         "seconds": round(time.time() - t0, 2), "model": MODEL})


if __name__ == "__main__":
    threading.Thread(target=reaper, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    print(f"whisper server on 127.0.0.1:{PORT} model={MODEL}", file=sys.stderr, flush=True)
    srv.serve_forever()
