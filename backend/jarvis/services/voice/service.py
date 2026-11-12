"""Voice conversation loop: wake word → capture → STT → JARVIS → TTS, with barge-in."""

from __future__ import annotations

import asyncio
import logging
import math
import os
import shutil
import subprocess
import threading
import time
import wave
from pathlib import Path
from typing import Any, Awaitable, Callable

from jarvis.core.config import SettingsManager
from jarvis.core.events import EventBus
from jarvis.services.voice import audio
from jarvis.services.voice.engines import choose_engines, engine_availability, play_file, speakable

log = logging.getLogger("jarvis.voice")


def _chime(path: Path, freqs: tuple[float, ...] = (880.0, 1320.0), ms: int = 90) -> Path:
    if path.exists():
        return path
    frames = bytearray()
    for f in freqs:
        n = int(audio.RATE * ms / 1000)
        for i in range(n):
            env = min(1.0, i / 200) * min(1.0, (n - i) / 400)
            v = int(9000 * env * math.sin(2 * math.pi * f * i / audio.RATE))
            frames += int(v).to_bytes(2, "little", signed=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(audio.RATE)
        w.writeframes(bytes(frames))
    return path


class VoiceService:
    def __init__(self, settings: SettingsManager, bus: EventBus, llm, tmp_dir: Path, models_dir: Path):
        self.settings = settings
        self.bus = bus
        self.llm = llm
        self.tmp_dir = tmp_dir
        self.models_dir = models_dir
        self.loop: asyncio.AbstractEventLoop | None = None
        self.on_utterance: Callable[[str], Awaitable[str | None]] | None = None
        self.desktop_env: Callable[[], dict[str, str]] = lambda: {}
        self.state = "off"
        self.detail = ""
        self.engines: dict[str, Any] = {}
        self._thread: threading.Thread | None = None
        self._running = threading.Event()
        self._capture: subprocess.Popen | None = None
        self._player: subprocess.Popen | None = None
        self._speak_lock = asyncio.Lock()
        self._utterance = bytearray()
        self._speech_started = False
        self._silence_ms = 0
        self._listen_started = 0.0
        self._listen_mode = "wake"  # wake | ptt | follow_up
        self._last_level_emit = 0.0
        self._ptt_finish = threading.Event()
        self.last_transcript = ""
        self.errors: list[str] = []

    # --------------------------------------------------------------- status
    def status(self) -> dict[str, Any]:
        cfg = self.settings.current
        return {"enabled": cfg.voice.enabled, "state": self.state, "detail": self.detail,
                "engines": {k: (getattr(v, "name", None) if v else None) for k, v in self.engines.items() if k in ("wake", "stt", "tts")},
                "errors": self.errors[-5:], "last_transcript": self.last_transcript,
                "availability": engine_availability(cfg, self.llm, self.models_dir),
                "capture_backends": audio.capture_backends(), "wake_phrase": cfg.voice.wake_phrase}

    def _set_state(self, state: str, detail: str = "") -> None:
        self.state = state
        self.detail = detail
        self.bus.publish("voice.state", {"state": state, "detail": detail})

    def _env(self) -> dict[str, str]:
        e = dict(os.environ)
        e.update(self.desktop_env())
        return e

    # ----------------------------------------------------------- lifecycle
    def load_engines(self) -> None:
        cfg = self.settings.current
        self.engines = choose_engines(cfg, self.llm, self.models_dir)
        self.errors = list(self.engines.get("errors", []))

    async def start(self) -> dict[str, Any]:
        self.loop = asyncio.get_running_loop()
        if not self.settings.current.voice.enabled:
            self._set_state("off", "voice disabled in settings")
            return self.status()
        await asyncio.to_thread(self.load_engines)
        if not audio.capture_backends():
            self._set_state("error", "no audio capture tool installed")
            self.errors.append("No audio capture tool (parec/pw-record/arecord) installed.")
            return self.status()
        if self._thread and self._thread.is_alive():
            return self.status()
        self._running.set()
        self._thread = threading.Thread(target=self._capture_loop, name="voice-capture", daemon=True)
        self._thread.start()
        return self.status()

    async def stop(self) -> None:
        self._running.clear()
        self.interrupt_speech()
        if self._capture and self._capture.poll() is None:
            self._capture.terminate()
        if self._thread:
            await asyncio.to_thread(self._thread.join, 3)
        self._thread = None
        self._set_state("off")

    async def restart(self) -> dict[str, Any]:
        await self.stop()
        return await self.start()

    # --------------------------------------------------------- capture loop
    def _capture_loop(self) -> None:
        cfg = self.settings.current.voice
        backoff = 1.0
        while self._running.is_set():
            try:
                cmd = audio.capture_command(cfg.input_backend, cfg.input_device)
                self._capture = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                 stdin=subprocess.DEVNULL, env=self._env(), bufsize=0)
            except Exception as exc:
                self._set_state("error", str(exc))
                self.errors.append(str(exc))
                return
            self.vad = audio.EnergyVAD(cfg.vad_sensitivity)
            idle_state = "idle" if self.engines.get("wake") else "ptt_only"
            self._set_state(idle_state, "listening for wake word" if self.engines.get("wake") else "push-to-talk only")
            self._listen_mode = "wake"
            got_audio = False
            buf = b""
            stdout = self._capture.stdout
            while self._running.is_set():
                chunk = stdout.read(audio.FRAME_BYTES) if stdout else b""
                if not chunk:
                    break
                got_audio = True
                buf += chunk
                while len(buf) >= audio.FRAME_BYTES:
                    frame, buf = buf[:audio.FRAME_BYTES], buf[audio.FRAME_BYTES:]
                    try:
                        self.process_frame(frame)
                    except Exception:
                        log.exception("voice frame processing failed")
            err = b""
            if self._capture and self._capture.poll() is None:
                self._capture.terminate()
            try:
                err = self._capture.stderr.read() if self._capture and self._capture.stderr else b""
            except (OSError, ValueError):
                pass
            if not self._running.is_set():
                break
            msg = f"audio capture stopped: {err.decode(errors='replace')[:200] or 'stream ended'}"
            self.errors.append(msg)
            self._set_state("error", msg + " — retrying")
            time.sleep(backoff)
            backoff = min(backoff * 2, 30) if not got_audio else 1.0

    def process_frame(self, frame: bytes) -> None:
        """State machine for one 30 ms frame (public so tests can drive it with WAV data)."""
        level = audio.rms(frame)
        now = time.time()
        if now - self._last_level_emit > 0.1:
            self._last_level_emit = now
            self.bus.publish("voice.level", {"level": min(1.0, level / 6000.0), "state": self.state})
        cfg = self.settings.current.voice
        wake = self.engines.get("wake")
        if self.state == "speaking":
            if cfg.barge_in and wake and wake.feed(frame):
                self.interrupt_speech()
                self._begin_listening("wake")
            return
        if self.state in ("idle", "ptt_only"):
            if wake and wake.feed(frame):
                self._begin_listening("wake")
            return
        if self.state == "listening":
            self._utterance += frame
            stt = self.engines.get("stt")
            if stt and stt.streaming:
                stt.feed(frame)
            speech = self.vad.is_speech(level)
            if speech:
                self._speech_started = True
                self._silence_ms = 0
            elif self._speech_started:
                self._silence_ms += audio.FRAME_MS
            elapsed = now - self._listen_started
            timeout_no_speech = cfg.follow_up_seconds if self._listen_mode == "follow_up" else 6.0
            if self._listen_mode == "ptt":
                if self._ptt_finish.is_set() or elapsed > cfg.max_utterance_s:
                    self._finish_utterance()
                return
            if (self._speech_started and self._silence_ms >= cfg.silence_ms) or elapsed > cfg.max_utterance_s:
                self._finish_utterance()
            elif not self._speech_started and elapsed > timeout_no_speech:
                self._reset_listening()
                self._set_state("idle" if wake else "ptt_only", "no speech heard")

    def _begin_listening(self, mode: str) -> None:
        self._utterance = bytearray()
        self._speech_started = False
        self._silence_ms = 0
        self._listen_started = time.time()
        self._listen_mode = mode
        self._ptt_finish.clear()
        stt = self.engines.get("stt")
        if stt and stt.streaming:
            stt.start()
        self._set_state("listening", {"wake": "wake word detected", "ptt": "push-to-talk", "follow_up": "awaiting follow-up"}[mode])
        if self.settings.current.voice.chime and mode != "follow_up":
            self._play_async(_chime(self.tmp_dir / "chime-listen.wav"))

    def _reset_listening(self) -> None:
        self._utterance = bytearray()
        self._speech_started = False
        if self.engines.get("wake"):
            self.engines["wake"].reset()

    def _finish_utterance(self) -> None:
        pcm = bytes(self._utterance)
        self._reset_listening()
        self._set_state("processing", "recognising speech")
        if self.loop is None:
            return
        fut = asyncio.run_coroutine_threadsafe(self._handle_utterance(pcm), self.loop)
        fut.add_done_callback(lambda f: f.exception() and log.error("voice utterance failed: %s", f.exception()))

    async def _handle_utterance(self, pcm: bytes) -> None:
        stt = self.engines.get("stt")
        wake = self.engines.get("wake")
        idle = "idle" if wake else "ptt_only"
        if not stt:
            self._set_state(idle, "no speech recognition engine")
            return
        try:
            text = (await stt.finish(pcm)).strip()
        except Exception as exc:
            self.errors.append(f"speech recognition failed: {exc}")
            self._set_state(idle, f"speech recognition failed: {exc}")
            return
        text = _strip_wake(text, self.settings.current.voice.wake_phrase)
        self.last_transcript = text
        self.bus.publish("voice.transcript", {"text": text})
        if not text:
            self._set_state(idle, "didn't catch that")
            return
        self._set_state("processing", text)
        reply = None
        if self.on_utterance:
            try:
                reply = await self.on_utterance(text)
            except Exception as exc:
                log.exception("voice request failed")
                reply = f"I ran into a problem handling that: {exc}"
        if reply:
            await self.speak(reply)
        if self.settings.current.voice.continuous_mode and self.settings.current.voice.follow_up_seconds > 0 and self._running.is_set():
            self._begin_listening("follow_up")
        elif self.state not in ("listening",):
            self._set_state(idle)

    # ------------------------------------------------------------ PTT
    def ptt_start(self) -> dict[str, Any]:
        if not (self._thread and self._thread.is_alive()):
            return {"ok": False, "error": "voice is not running (enable it in Settings → Voice)"}
        self.interrupt_speech()
        self._begin_listening("ptt")
        return {"ok": True}

    def ptt_stop(self) -> dict[str, Any]:
        if self.state != "listening":
            return {"ok": False, "error": "not listening"}
        self._ptt_finish.set()
        return {"ok": True}

    def toggle_listen(self) -> dict[str, Any]:
        if self.state == "listening":
            return self.ptt_stop()
        res = self.ptt_start()
        if res.get("ok"):
            # behave like a wake-word activation (auto end on silence)
            self._listen_mode = "wake"
        return res

    # ------------------------------------------------------------ speech
    async def speak(self, text: str) -> dict[str, Any]:
        tts = self.engines.get("tts")
        if tts is None:
            await asyncio.to_thread(self.load_engines)
            tts = self.engines.get("tts")
        if tts is None:
            return {"ok": False, "error": "no speech synthesis engine available"}
        phrase = speakable(text, self.settings.current.voice.max_spoken_chars)
        if not phrase:
            return {"ok": False, "error": "nothing to say"}
        async with self._speak_lock:
            prev = self.state
            self._set_state("speaking", phrase[:120])
            path = None
            try:
                self.tmp_dir.mkdir(parents=True, exist_ok=True)
                path = await tts.synthesize(phrase, self.tmp_dir)
                self._player = play_file(path, self.settings.current.voice.output_backend)
                while self._player.poll() is None:
                    await asyncio.sleep(0.1)
                rc = self._player.returncode
                return {"ok": rc in (0, -15), "engine": tts.name, "interrupted": rc == -15}
            except Exception as exc:
                self.errors.append(f"speech synthesis failed: {exc}")
                return {"ok": False, "error": str(exc)}
            finally:
                self._player = None
                if path:
                    try:
                        path.unlink()
                    except OSError:
                        pass
                if self.state == "speaking":
                    self._set_state(prev if prev not in ("speaking", "processing") else
                                    ("idle" if self.engines.get("wake") else ("ptt_only" if self._thread else "off")))

    async def synthesize_bytes(self, text: str) -> tuple[bytes, str]:
        tts = self.engines.get("tts")
        if tts is None:
            await asyncio.to_thread(self.load_engines)
            tts = self.engines.get("tts")
        if tts is None:
            raise RuntimeError("no speech synthesis engine available")
        path = await tts.synthesize(speakable(text, 1500), self.tmp_dir)
        try:
            return path.read_bytes(), "audio/wav"
        finally:
            path.unlink(missing_ok=True)

    def interrupt_speech(self) -> bool:
        p = self._player
        if p and p.poll() is None:
            p.terminate()
            return True
        return False

    def _play_async(self, path: Path) -> None:
        try:
            play_file(path, self.settings.current.voice.output_backend)
        except Exception:
            pass

    # ----------------------------------------------------------- testing
    async def test_microphone(self, seconds: float = 3.0) -> dict[str, Any]:
        cfg = self.settings.current.voice
        if self._thread and self._thread.is_alive():
            return {"ok": False, "error": "Stop voice listening before running the microphone test (the device is in use)."}
        try:
            pcm = await asyncio.to_thread(audio.record_seconds, seconds, cfg.input_backend, cfg.input_device, self._env())
        except Exception as exc:
            return {"ok": False, "error": str(exc), "diagnostics": await asyncio.to_thread(audio.diagnostics)}
        result = audio.analyse_recording(pcm)
        sample = self.tmp_dir / "mic-test.wav"
        sample.write_bytes(audio.pcm_to_wav(pcm))
        result["sample"] = str(sample)
        if not result["ok"]:
            result["diagnostics"] = await asyncio.to_thread(audio.diagnostics)
        return result

    async def transcribe_bytes(self, data: bytes, filename: str) -> str:
        """Transcribe uploaded audio (e.g. from the iPhone client)."""
        if self.llm.configured() and self.settings.current.voice.stt_engine in ("auto", "openai"):
            return (await self.llm.transcribe(data, filename)).strip()
        stt = self.engines.get("stt") or (await asyncio.to_thread(self.load_engines) or self.engines.get("stt"))
        if stt and stt.name == "vosk" and shutil.which("ffmpeg"):
            proc = await asyncio.create_subprocess_exec("ffmpeg", "-loglevel", "quiet", "-i", "pipe:0", "-ar", str(audio.RATE),
                                                        "-ac", "1", "-f", "s16le", "pipe:1", stdin=asyncio.subprocess.PIPE,
                                                        stdout=asyncio.subprocess.PIPE)
            pcm, _ = await proc.communicate(data)
            return (await stt.finish(pcm)).strip()
        raise RuntimeError("No transcription engine available for uploaded audio (configure OpenAI, or install Vosk + ffmpeg).")


def _strip_wake(text: str, phrase: str) -> str:
    t = text.strip()
    low = t.lower()
    for p in (phrase.lower(), "hey jarvis", "jarvis", "ok jarvis"):
        if low.startswith(p):
            t = t[len(p):].lstrip(" ,.!?")
            break
    return t
