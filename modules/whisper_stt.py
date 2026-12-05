"""Whisper – local (offline) speech-to-text, connected to the JARVIS voice system.

Install (no sudo): own virtualenv with CPU-only PyTorch + ``openai-whisper``; ffmpeg is already present. Runs as
user unit ``jarvis-mod-whisper.service`` (127.0.0.1:8781), loading the model on demand and unloading it when idle.
Voice integration: Settings → speech recognition provider ``whisper`` makes voice/fish_audio.transcribe use it
first (Fish Audio / OpenAI remain fallbacks).
"""
from __future__ import annotations

import io
import math
import pathlib
import struct
import wave

import httpx

from modules.base import (MODULES_DIR, WORKERS, Field, Module, ModuleError, ensure_venv, module_python, pkg_version,
                          run_logged, write_unit)
from modules.manager import manager

HOME = MODULES_DIR / "whisper"


class Whisper(Module):
    id = "whisper"
    name = "Whisper"
    description = "Local, offline speech-to-text for voice commands (OpenAI Whisper running on this computer)."
    homepage = "https://github.com/openai/whisper"
    kind = "local-service"
    service_unit = "jarvis-mod-whisper.service"
    heavy_mb = 1500
    memory_max = "3G"
    agent = "speech"
    update_source = ("pypi", "openai-whisper")
    requirements = "CPU PyTorch + openai-whisper (~900 MB). Model 'base' ≈ 140 MB download, ~500 MB RAM while loaded."
    fields = [
        Field("model", "Whisper model", default="base", kind="select", options=["tiny", "base", "small", "medium", "turbo"],
              help="Larger = more accurate but slower on CPU. 'base' is a good default here."),
        Field("port", "Local port", default=8781, kind="number"),
        Field("language", "Language", default="en", help="Blank = auto-detect."),
    ]

    def url(self):
        return f"http://127.0.0.1:{int(self.cfg('port'))}"

    def check_installed(self):
        v = pkg_version(module_python(self.id), "openai-whisper")
        return (True, f"openai-whisper {v}, torch {pkg_version(module_python(self.id), 'torch')}") if v else (False, "Whisper not installed")

    def version(self):
        return pkg_version(module_python(self.id), "openai-whisper")

    def check_connection(self):
        j = httpx.get(f"{self.url()}/health", timeout=5).json()
        return True, f"Whisper service ready – model {j['model']} ({'loaded' if j['loaded'] else 'loads on first use'})"

    def transcribe(self, audio: bytes, language: str | None = None) -> dict:
        lang = language if language is not None else (self.cfg("language") or None)
        r = httpx.post(f"{self.url()}/transcribe", params={"language": lang} if lang else None, content=audio, timeout=600)
        j = r.json()
        if r.status_code != 200:
            raise ModuleError(f"Whisper failed: {j.get('error')}")
        return {"text": j["text"], "language": j.get("language"), "seconds": j.get("seconds"), "provider": "whisper-local"}

    def install_plan(self):
        return {"supported": True, "needs_sudo": False, "download_mb": 900,
                "steps": [f"Virtualenv {HOME}/venv", "pip install torch (CPU-only wheel index) + openai-whisper",
                          f"User service {self.service_unit} on 127.0.0.1:{self.cfg('port')}", f"Download model '{self.cfg('model')}' on first use"],
                "notes": "Then choose Settings → Speech recognition → Whisper (local) to use it for voice."}

    def install(self, progress):
        py = ensure_venv(self.id, progress)
        run_logged([str(py), "-m", "pip", "install", "-q", "torch", "--index-url", "https://download.pytorch.org/whl/cpu"], progress, timeout=5400)
        run_logged([str(py), "-m", "pip", "install", "-q", "openai-whisper"], progress, timeout=5400)
        self._unit()
        run_logged(["systemctl", "--user", "enable", "--now", self.service_unit], progress)
        self._wait(progress)
        return {"installed": self.version()}

    def update(self, progress):
        py = module_python(self.id)
        before = self.version()
        run_logged([str(py), "-m", "pip", "install", "-q", "--upgrade", "openai-whisper"], progress, timeout=5400)
        self._unit()
        self.restart()
        self._wait(progress)
        return {"from": before, "to": self.version()}

    def _unit(self):
        (HOME / "models").mkdir(parents=True, exist_ok=True)
        write_unit(self.service_unit, "Whisper speech-to-text (managed by JARVIS)",
                   f"{module_python(self.id)} -I {WORKERS / 'whisper_server.py'}", workdir=HOME,
                   env={"WHISPER_MODEL": self.cfg("model"), "WHISPER_ROOT": str(HOME / "models"),
                        "WHISPER_PORT": str(int(self.cfg("port"))), "OMP_NUM_THREADS": "3"}, memory_max=self.memory_max)

    def set_cfg(self, values):
        super().set_cfg(values)
        if module_python(self.id).exists() and ({"model", "port"} & set(values)):
            self._unit()

    def _wait(self, progress):
        import time
        for _ in range(60):
            try:
                httpx.get(f"{self.url()}/health", timeout=2).raise_for_status()
                progress("Whisper service is up")
                return
            except Exception:
                time.sleep(1)
        raise ModuleError("Whisper service did not start – journalctl --user -u " + self.service_unit)

    def instructions(self):
        return "After install, choose Whisper (local) under Speech recognition here (or in Settings) to use it for voice commands."

    def selftest(self):
        """Transcribe real speech: synthesise a phrase with the configured TTS, then recognise it locally."""
        phrase = "turn on the kitchen lights"
        try:
            from voice import fish_audio
            audio = pathlib.Path(fish_audio.synthesize(phrase, fmt="mp3")).read_bytes()
        except Exception:
            audio = _tone_wav()
            out = self.transcribe(audio, "en")
            return {"ok": True, "detail": f"TTS unavailable; pipeline check on a tone → {out['text']!r} in {out['seconds']}s"}
        out = self.transcribe(audio, "en")
        words = set(phrase.split())
        got = set(out["text"].lower().strip(" .!").split())
        return {"ok": len(words & got) >= 4, "detail": f"said {phrase!r} → heard {out['text']!r} in {out['seconds']}s"}


def _tone_wav() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"".join(struct.pack("<h", int(3000 * math.sin(2 * math.pi * 440 * i / 16000))) for i in range(16000)))
    return buf.getvalue()


mod = manager.register(Whisper())


@manager.tool("whisper", "transcribe_audio_file", "Transcribe a local audio/video file to text with local Whisper (offline).",
              {"properties": {"path": {"type": "string"}, "language": {"type": "string"}}, "required": ["path"]})
def transcribe_audio_file(a):
    from core.computer_control.files import resolve
    p = resolve(a["path"])
    if not p.is_file():
        raise ModuleError(f"{p} is not a file")
    return {"file": str(p), **mod.transcribe(p.read_bytes(), a.get("language"))}
