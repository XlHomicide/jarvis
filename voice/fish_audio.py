"""Fish Audio integration – text-to-speech and speech recognition.

API (docs.fish.audio):
  POST https://api.fish.audio/v1/tts   JSON  {text, reference_id, format, latency, prosody{speed,volume}}
                                       header  model: s1 | s2-pro | s3-pro ...
  POST https://api.fish.audio/v1/asr   multipart {audio, language, ignore_timestamps}
                                       header  model: transcribe-2-pro
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import threading
import time
from pathlib import Path

import httpx

from backend.services import kv
from core import config
from core.config import settings
from core.events import bus

API = "https://api.fish.audio/v1"
ASR_MODEL = "transcribe-2-pro"


class VoiceNotConfigured(RuntimeError):
    pass


def _key() -> str:
    k = config.get("fish_api_key")
    if not k:
        raise VoiceNotConfigured("Fish Audio API key is not configured (Settings → API keys).")
    return k


def configured() -> bool:
    return bool(config.get("fish_api_key"))


def synthesize(text: str, fmt: str = "mp3", speed: float | None = None, volume_db: float | None = None,
               voice_id: str | None = None) -> Path:
    """Generate speech and return the cached audio file path."""
    text = text.strip()
    if not text:
        raise ValueError("Nothing to say")
    speed = float(speed if speed is not None else kv.get("voice_speed", 1.0))
    volume = float(volume_db if volume_db is not None else (float(kv.get("voice_volume", 1.0)) - 1.0) * 10)
    voice = voice_id or config.get("fish_voice_id")
    model = config.settings.fish_tts_model or "s2.1-pro-free"
    digest = hashlib.sha256(f"{text}|{voice}|{speed}|{volume}|{model}|{fmt}".encode()).hexdigest()[:24]
    out = settings.audio_dir / f"tts-{digest}.{fmt}"
    if out.exists() and out.stat().st_size > 0:
        return out
    body: dict = {"text": text[:4000], "format": fmt, "latency": "balanced",
                  "prosody": {"speed": max(0.5, min(2.0, speed)), "volume": volume}}
    if voice:
        body["reference_id"] = voice
    with httpx.stream("POST", f"{API}/tts", json=body, timeout=120,
                      headers={"Authorization": f"Bearer {_key()}", "model": model}) as r:
        if r.status_code != 200:
            r.read()
            raise RuntimeError(f"Fish Audio TTS failed ({r.status_code}): {r.text[:300]}")
        tmp = out.with_suffix(".part")
        with open(tmp, "wb") as fh:
            for chunk in r.iter_bytes():
                fh.write(chunk)
        tmp.rename(out)
    _prune_cache()
    return out


_fish_asr_unavailable_until = 0.0


def transcribe(audio: bytes, filename: str = "speech.webm", language: str | None = "en") -> dict:
    """Speech → text. Fish Audio ASR first; if it is unavailable (not configured, no
    API credit: HTTP 402) fall back to OpenAI transcription."""
    global _fish_asr_unavailable_until
    fish_error = None
    if configured() and time.time() > _fish_asr_unavailable_until:
        files = {"audio": (filename, audio, "application/octet-stream")}
        data = {"ignore_timestamps": "true"}
        if language:
            data["language"] = language
        r = httpx.post(f"{API}/asr", files=files, data=data, timeout=120,
                       headers={"Authorization": f"Bearer {_key()}", "model": ASR_MODEL})
        if r.status_code == 200:
            j = r.json()
            return {"text": (j.get("text") or "").strip(), "duration": j.get("duration"),
                    "language": j.get("language_code"), "provider": "fish-audio"}
        fish_error = f"Fish Audio ASR {r.status_code}: {r.text[:200]}"
        if r.status_code in (401, 402, 403):
            _fish_asr_unavailable_until = time.time() + 3600  # don't hammer a key without ASR credit
    try:
        from core.intelligence.engine import client, record_usage
        c = client()
    except Exception as exc:
        raise RuntimeError(f"No speech recognition available. {fish_error or 'Fish Audio not configured'}; "
                           f"OpenAI fallback: {exc}") from exc
    model = "gpt-4o-mini-transcribe"
    res = c.audio.transcriptions.create(model=model, file=(filename, audio), language=language or None)
    record_usage(getattr(res, "usage", None), model, "transcription")
    return {"text": (res.text or "").strip(), "provider": "openai", "fish_error": fish_error}


def _prune_cache(max_files: int = 300) -> None:
    files = sorted(settings.audio_dir.glob("tts-*"), key=lambda p: p.stat().st_mtime)
    for f in files[:-max_files]:
        f.unlink(missing_ok=True)


# ---------------------------------------------------------------- local playback (background core)
class Speaker:
    """Plays speech on the Kali machine's speakers (used by briefings/reminders when
    no GUI is open). Interruptible via stop()."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()

    def say(self, text: str, block: bool = False) -> dict:
        path = synthesize(text)
        player = shutil.which("mpv") or shutil.which("ffplay") or shutil.which("paplay")
        if not player:
            raise RuntimeError("No audio player (mpv/ffplay/paplay) installed")
        args = {"mpv": [player, "--no-video", "--really-quiet", str(path)],
                "ffplay": [player, "-nodisp", "-autoexit", "-loglevel", "quiet", str(path)]}.get(
            Path(player).name, [player, str(path)])
        self.stop()
        from core.computer_control.system import gui_env
        with self._lock:
            self._proc = subprocess.Popen(args, env=gui_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        bus.publish("voice.speaking", {"text": text, "where": "local"})
        if block:
            self._proc.wait()
        return {"spoken": text[:200], "audio": path.name}

    def stop(self) -> bool:
        with self._lock:
            if self._proc and self._proc.poll() is None:
                self._proc.terminate()
                self._proc = None
                bus.publish("voice.stopped", {})
                return True
        return False


speaker = Speaker()


def speak_anywhere(text: str) -> dict:
    """Speak through connected GUI clients if any; otherwise through the local speakers."""
    if not configured():
        return {"spoken": False, "reason": "Fish Audio not configured"}
    if bus.client_count:
        path = synthesize(text)
        bus.publish("voice.play", {"text": text, "url": f"/api/voice/audio/{path.name}", "ts": time.time()})
        return {"spoken": True, "via": "clients", "audio": path.name}
    return {"spoken": True, "via": "local", **speaker.say(text)}
