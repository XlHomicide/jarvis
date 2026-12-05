"""Local Kokoro text-to-speech service (loopback only). Run with the kokoro module venv's python (3.12).

POST /synthesize  JSON {text, voice, speed, fmt: "mp3"|"wav"} -> audio bytes
POST /warm        JSON {voice} -> load the model in the background now (202) or confirm it is loaded (200)
GET  /health      -> {ok, loaded, device, voices_cached, last_used}
One Kokoro-82M model is shared by every voice/language and loaded on first use; it is released after IDLE
seconds. Requests are synthesised one at a time (the CPU is the bottleneck; parallel runs only add RAM).

Runtimes (KOKORO_RUNTIME), both the official Kokoro-82M v1.0 model and voices:
  onnx  – the official ONNX export, int8 (kokoro-onnx). Pronunciation still comes from misaki, the G2P the official
          pipeline uses (British mode for bf_/bm_ voices), so voices sound as with PyTorch. Measured on this
          i7-7600U: real-time factor 0.76 vs 0.81, model load 0.6 s vs ~20 s, ~1 GB RAM vs ~2.3 GB.
  torch – the official PyTorch pipeline (kokoro.KPipeline).
"""
import gc
import io
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("KOKORO_PORT", "8782"))
IDLE = int(os.environ.get("KOKORO_IDLE", "1800"))
THREADS = int(os.environ.get("KOKORO_THREADS", "2"))
REPO = "hexgrad/Kokoro-82M"
ONNX_DIR = os.environ.get("KOKORO_ONNX_DIR", "")
RUNTIME = os.environ.get("KOKORO_RUNTIME", "torch")
# misaki handles English; other languages use the espeak codes kokoro-onnx knows
ESPEAK_LANG = {"e": "es", "f": "fr-fr", "h": "hi", "i": "it", "j": "ja", "p": "pt-br", "z": "cmn"}
RATE = 24000
_model = None
_pipelines: dict = {}
_last = 0.0
_lock = threading.Lock()


def _load_onnx(lang: str):
    """Shared int8 ONNX session + misaki G2P for English ('a' American, 'b' British)."""
    global _model, _last
    if _model is None:
        import onnxruntime as ort
        from kokoro_onnx import Kokoro
        so = ort.SessionOptions()
        so.intra_op_num_threads, so.inter_op_num_threads = THREADS, 1
        sess = ort.InferenceSession(os.path.join(ONNX_DIR, "kokoro-v1.0.int8.onnx"), so, providers=["CPUExecutionProvider"])
        _model = Kokoro.from_session(sess, os.path.join(ONNX_DIR, "voices-v1.0.bin"))
    if lang in ("a", "b") and lang not in _pipelines:
        from misaki import en, espeak
        _pipelines[lang] = en.G2P(trf=False, british=lang == "b", fallback=espeak.EspeakFallback(british=lang == "b"))
    _last = time.time()
    return _pipelines.get(lang)


def _synth_onnx(text: str, voice: str, speed: float):
    import numpy as np
    g2p = _load_onnx(voice[0])
    out = []
    for line in [l.strip() for l in text.splitlines() if l.strip()]:
        if g2p is not None:
            phonemes, _ = g2p(line)
            if phonemes.strip():
                audio, _sr = _model.create(phonemes, voice=voice, speed=speed, is_phonemes=True)
                out.append(np.asarray(audio))
        else:
            audio, _sr = _model.create(line, voice=voice, speed=speed, lang=ESPEAK_LANG.get(voice[0], "en-us"))
            out.append(np.asarray(audio))
    return out


def _load(lang: str):
    """Shared KModel + a G2P pipeline for the voice's language ('a' American, 'b' British, ...)."""
    global _model, _last
    import torch
    from kokoro import KModel, KPipeline
    torch.set_num_threads(THREADS)
    if _model is None:
        _model = KModel(repo_id=REPO).to("cpu").eval()
    if lang not in _pipelines:
        if len(_pipelines) >= 2:            # keep at most two language front-ends in memory
            _pipelines.pop(next(iter(_pipelines)))
        _pipelines[lang] = KPipeline(lang_code=lang, repo_id=REPO, model=_model)
    _last = time.time()
    return _pipelines[lang]


def synthesize(text: str, voice: str, speed: float, fmt: str) -> bytes:
    import numpy as np
    import soundfile as sf
    with _lock:
        if RUNTIME == "onnx":
            chunks = _synth_onnx(text, voice, speed)
        else:
            pipe = _load(voice[0])
            chunks = [r.audio.numpy() if hasattr(r.audio, "numpy") else np.asarray(r.audio)
                      for r in pipe(text, voice=voice, speed=speed, split_pattern=r"\n+") if r.audio is not None]
        global _last
        _last = time.time()
    if not chunks:
        raise ValueError("Kokoro produced no audio for this text")
    audio = np.concatenate(chunks)
    buf = io.BytesIO()
    if fmt == "mp3":
        sf.write(buf, audio, RATE, format="MP3")
    else:
        sf.write(buf, audio, RATE, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _reaper():
    global _model
    while True:
        time.sleep(30)
        with _lock:
            if _model is not None and time.time() - _last > IDLE:
                _pipelines.clear()
                _model = None
                gc.collect()
                print("kokoro: model unloaded (idle)", file=sys.stderr, flush=True)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/health":
            cached = []
            try:
                from huggingface_hub import scan_cache_dir
                for repo in scan_cache_dir().repos:
                    if repo.repo_id == REPO:
                        cached = sorted({f.file_name[:-3] for rev in repo.revisions for f in rev.files
                                         if f.file_name.endswith(".pt")})
            except Exception:
                pass
            return self._json(200, {"ok": True, "loaded": _model is not None, "device": "cpu", "runtime": RUNTIME,
                                    "voices_cached": cached, "last_used": _last})
        self._json(404, {"error": "not found"})

    def do_POST(self):
        if self.path == "/warm":           # load the model in the background; returns at once
            try:
                job = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            except ValueError:
                job = {}
            voice = str(job.get("voice", "bm_george"))
            lang = voice[0] if voice[:1].isalpha() else "b"

            def warm():
                global _last
                with _lock:
                    (_load_onnx if RUNTIME == "onnx" else _load)(lang)
                    _last = time.time()
            if _model is None or lang not in _pipelines:
                threading.Thread(target=warm, daemon=True).start()
                return self._json(202, {"loading": True})
            with _lock:
                _last = time.time()
            return self._json(200, {"loaded": True})
        if self.path != "/synthesize":
            return self._json(404, {"error": "not found"})
        try:
            job = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            text = str(job.get("text", "")).strip()[:5000]
            voice = str(job.get("voice", "bm_george"))
            if not text:
                return self._json(400, {"error": "text is empty"})
            if not voice.replace("_", "").isalnum() or len(voice) > 32:
                return self._json(400, {"error": "invalid voice name"})
            t0 = time.time()
            data = synthesize(text, voice, max(0.5, min(2.0, float(job.get("speed", 1.0)))), job.get("fmt", "mp3"))
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg" if job.get("fmt", "mp3") == "mp3" else "audio/wav")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Seconds", f"{time.time() - t0:.2f}")
            self.end_headers()
            self.wfile.write(data)
        except Exception as exc:
            self._json(500, {"error": f"{type(exc).__name__}: {exc}"})


if __name__ == "__main__":
    threading.Thread(target=_reaper, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    print(f"kokoro server on 127.0.0.1:{PORT}", file=sys.stderr, flush=True)
    srv.serve_forever()
