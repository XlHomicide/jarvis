"""JARVIS voice I/O: speech output (Kokoro, exclusively) and speech recognition (Fish Audio / OpenAI / Whisper).

Speech output: ``synthesize()`` → the local Kokoro module, JARVIS's only TTS engine (no fallback engines).
Speech recognition (Fish Audio API, docs.fish.audio):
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


# ---------------------------------------------------------------- speech output: Kokoro only
# Kokoro (local, module "kokoro") is JARVIS's one and only text-to-speech engine. There is deliberately no fallback
# to Fish Audio or any other engine: if Kokoro cannot speak, the error is reported so JARVIS never changes voice.
# (Fish Audio is still used for speech *recognition* – see transcribe() below.)
class SpeechUnavailable(RuntimeError):
    pass


def tts_provider() -> str:
    return "kokoro"


def _kokoro_module():
    from modules import manager
    ok, why = manager.available("kokoro")
    if not ok:
        raise SpeechUnavailable(f"Kokoro voice unavailable: {why}")
    return manager.get("kokoro")


def tts_available() -> bool:
    """Can JARVIS speak right now (Kokoro operational)?"""
    try:
        _kokoro_module()
        return True
    except Exception:
        return False


last_engine: dict = {"engine": "kokoro", "voice": None, "error": None}


def synthesize(text: str, fmt: str = "mp3", speed: float | None = None, volume_db: float | None = None,
               voice_id: str | None = None) -> Path:
    """Speech for ``text`` with JARVIS's Kokoro voice; returns the cached audio file path.

    The single path every spoken reply, briefing, reminder, agent announcement and call uses. Raises
    SpeechUnavailable if Kokoro is not operational or fails – never switches to another engine or voice.
    ``volume_db``/``voice_id`` are accepted for compatibility and ignored (the voice is the Kokoro setting)."""
    mod = _kokoro_module()
    try:
        path = kokoro_synthesize(text, fmt=fmt, speed=speed, mod=mod)
    except Exception as exc:
        last_engine.update(error=f"{type(exc).__name__}: {exc}")
        raise SpeechUnavailable(f"Kokoro speech failed: {exc}") from exc
    last_engine.update(engine="kokoro", voice=mod.cfg("voice"), error=None)
    return path


def kokoro_synthesize(text: str, fmt: str = "mp3", speed: float | None = None, voice: str | None = None, mod=None) -> Path:
    """Kokoro speech for ``text`` (cached by content+voice+speed). ``voice`` overrides only for previews."""
    if mod is None:
        mod = _kokoro_module()
    text = text.strip()
    if not text:
        raise ValueError("Nothing to say")
    voice = voice or mod.cfg("voice")
    speed = float(speed if speed is not None else kv.get("voice_speed", 1.0))
    digest = hashlib.sha256(f"kokoro|{text}|{voice}|{speed}|{fmt}".encode()).hexdigest()[:24]
    out = settings.audio_dir / f"tts-{digest}.{fmt}"
    if out.exists() and out.stat().st_size > 0:
        return out
    mod.synthesize(text[:5000], out, voice=voice, speed=max(0.5, min(2.0, speed)), fmt=fmt)
    _prune_cache()
    return out


_fish_asr_unavailable_until = 0.0


def transcribe(audio: bytes, filename: str = "speech.webm", language: str | None = "en") -> dict:
    """Speech → text. Fish Audio ASR first; if it is unavailable (not configured, no
    API credit: HTTP 402) fall back to OpenAI transcription."""
    global _fish_asr_unavailable_until
    fish_error = None
    from backend.services import kv
    if kv.get("stt_provider", "auto") == "whisper":
        try:
            from modules import manager
            ok, why = manager.available("whisper")
            if ok:
                return manager.get("whisper").transcribe(audio, language)
            fish_error = f"Whisper (local) unavailable: {why}"
        except Exception as exc:
            fish_error = f"Whisper (local) failed: {exc}"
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
        fish_error = ((fish_error + "; ") if fish_error else "") + f"Fish Audio ASR {r.status_code}: {r.text[:200]}"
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
    if not tts_available():
        try:
            _kokoro_module()
        except Exception as exc:
            return {"spoken": False, "reason": str(exc)}
    if bus.client_count:
        path = synthesize(text)
        bus.publish("voice.play", {"text": text, "url": f"/api/voice/audio/{path.name}", "ts": time.time()})
        return {"spoken": True, "via": "clients", "audio": path.name}
    return {"spoken": True, "via": "local", **speaker.say(text)}
