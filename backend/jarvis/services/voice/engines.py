"""Speech engines: wake word, speech-to-text and text-to-speech.

Local engines are preferred when installed (Vosk for wake/STT, Piper or
eSpeak NG for TTS); OpenAI transcription and speech are used when configured
and selected. Availability is detected honestly — an engine whose package or
model is missing reports why instead of pretending to work.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from jarvis.services.voice.audio import FRAME_SAMPLES, RATE, pcm_to_wav

log = logging.getLogger("jarvis.voice")


def find_vosk_model(configured: str, models_dir: Path) -> Path | None:
    if configured:
        p = Path(os.path.expanduser(configured))
        return p if (p / "am").exists() or (p / "conf").exists() or (p / "graph").exists() else None
    if models_dir.exists():
        for cand in sorted(models_dir.glob("vosk-model*")):
            if cand.is_dir():
                return cand
    return None


def find_piper_model(configured: str, models_dir: Path) -> Path | None:
    if configured:
        p = Path(os.path.expanduser(configured))
        return p if p.exists() else None
    if models_dir.exists():
        for cand in sorted(models_dir.glob("**/*.onnx")):
            if (cand.with_suffix(".onnx.json")).exists() or cand.with_name(cand.name + ".json").exists():
                return cand
    return None


# ------------------------------------------------------------------ wake word
class WakeDetector:
    name = "none"

    def feed(self, frame: bytes) -> bool:  # pragma: no cover - interface
        return False

    def reset(self) -> None:
        pass


class VoskWake(WakeDetector):
    name = "vosk"

    def __init__(self, model_path: Path, phrase: str, sensitivity: float):
        from vosk import KaldiRecognizer, Model, SetLogLevel  # type: ignore

        SetLogLevel(-1)
        self.model = Model(str(model_path))
        self.phrase = phrase.lower().strip()
        words = self.phrase.split()
        self.key = words[-1] if words else "jarvis"
        grammar = [self.phrase, self.key, "[unk]"]
        self.accept_short = sensitivity >= 0.6
        self._KR = KaldiRecognizer
        self._grammar = json.dumps(grammar)
        self.rec = KaldiRecognizer(self.model, RATE, self._grammar)

    def feed(self, frame: bytes) -> bool:
        if self.rec.AcceptWaveform(frame):
            text = json.loads(self.rec.Result()).get("text", "")
        else:
            text = json.loads(self.rec.PartialResult()).get("partial", "")
        if not text:
            return False
        hit = self.phrase in text or (self.accept_short and re.search(rf"\b{re.escape(self.key)}\b", text))
        if hit:
            self.reset()
            return True
        return False

    def reset(self) -> None:
        self.rec = self._KR(self.model, RATE, self._grammar)


class OpenWakeWord(WakeDetector):
    name = "openwakeword"

    def __init__(self, sensitivity: float):
        import numpy as np  # type: ignore
        from openwakeword.model import Model  # type: ignore

        self.np = np
        self.model = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
        self.threshold = 0.85 - sensitivity * 0.6
        self.buf = b""

    def feed(self, frame: bytes) -> bool:
        self.buf += frame
        hit = False
        while len(self.buf) >= 2560:  # 80 ms chunks
            chunk, self.buf = self.buf[:2560], self.buf[2560:]
            pred = self.model.predict(self.np.frombuffer(chunk, dtype=self.np.int16))
            if any(v >= self.threshold for v in pred.values()):
                hit = True
        if hit:
            self.reset()
        return hit

    def reset(self) -> None:
        self.buf = b""
        try:
            self.model.reset()
        except Exception:
            pass


# ----------------------------------------------------------------------- STT
class STTEngine:
    name = "none"
    streaming = False

    def start(self) -> None:
        pass

    def feed(self, frame: bytes) -> None:
        pass

    async def finish(self, pcm: bytes) -> str:  # pragma: no cover - interface
        return ""


class VoskSTT(STTEngine):
    name = "vosk"
    streaming = True

    def __init__(self, model_path: Path):
        from vosk import KaldiRecognizer, Model, SetLogLevel  # type: ignore

        SetLogLevel(-1)
        self.model = Model(str(model_path))
        self._KR = KaldiRecognizer
        self.rec = None

    def start(self) -> None:
        self.rec = self._KR(self.model, RATE)

    def feed(self, frame: bytes) -> None:
        if self.rec is None:
            self.start()
        self.rec.AcceptWaveform(frame)  # type: ignore[union-attr]

    async def finish(self, pcm: bytes) -> str:
        if self.rec is None:
            self.start()
            for i in range(0, len(pcm), FRAME_SAMPLES * 2):
                self.rec.AcceptWaveform(pcm[i:i + FRAME_SAMPLES * 2])  # type: ignore[union-attr]
        text = json.loads(self.rec.FinalResult()).get("text", "")  # type: ignore[union-attr]
        self.rec = None
        return text


class OpenAISTT(STTEngine):
    name = "openai"

    def __init__(self, llm, model: str):
        self.llm = llm
        self.model = model

    async def finish(self, pcm: bytes) -> str:
        if len(pcm) < RATE * 2 * 0.3:
            return ""
        return (await self.llm.transcribe(pcm_to_wav(pcm), "speech.wav", model=self.model)).strip()


# ----------------------------------------------------------------------- TTS
class TTSEngine:
    name = "none"

    async def synthesize(self, text: str, out_dir: Path) -> Path:  # pragma: no cover - interface
        raise NotImplementedError


class EspeakTTS(TTSEngine):
    name = "espeak"

    def __init__(self, voice: str, speed: float):
        self.exe = shutil.which("espeak-ng") or shutil.which("espeak")
        self.voice = voice or "en-gb"
        self.speed = speed

    async def synthesize(self, text: str, out_dir: Path) -> Path:
        out = Path(tempfile.mkstemp(prefix="tts-", suffix=".wav", dir=out_dir)[1])
        proc = await asyncio.create_subprocess_exec(
            self.exe, "-v", self.voice, "-s", str(int(165 * self.speed)), "-w", str(out), "--stdin",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        _, err = await asyncio.wait_for(proc.communicate(text.encode()), timeout=60)
        if proc.returncode != 0 or out.stat().st_size < 100:
            raise RuntimeError(f"espeak failed: {err.decode(errors='replace')[:200]}")
        return out


class PiperTTS(TTSEngine):
    name = "piper"

    def __init__(self, model: Path, speed: float):
        self.exe = shutil.which("piper")
        self.model = model
        self.speed = speed

    async def synthesize(self, text: str, out_dir: Path) -> Path:
        out = Path(tempfile.mkstemp(prefix="tts-", suffix=".wav", dir=out_dir)[1])
        args = [self.exe, "--model", str(self.model), "--output_file", str(out)]
        if abs(self.speed - 1.0) > 0.01:
            args += ["--length_scale", f"{1.0 / self.speed:.2f}"]
        proc = await asyncio.create_subprocess_exec(*args, stdin=asyncio.subprocess.PIPE,
                                                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        _, err = await asyncio.wait_for(proc.communicate(text.encode()), timeout=120)
        if proc.returncode != 0 or not out.exists() or out.stat().st_size < 100:
            raise RuntimeError(f"piper failed: {err.decode(errors='replace')[:200]}")
        return out


class OpenAITTS(TTSEngine):
    name = "openai"

    def __init__(self, llm, model: str, voice: str, instructions: str, speed: float):
        self.llm = llm
        self.model = model
        self.voice = voice
        self.instructions = instructions
        self.speed = speed

    async def synthesize(self, text: str, out_dir: Path) -> Path:
        audio = await self.llm.speech(text, voice=self.voice, model=self.model, instructions=self.instructions,
                                      speed=self.speed, fmt="wav")
        out = Path(tempfile.mkstemp(prefix="tts-", suffix=".wav", dir=out_dir)[1])
        out.write_bytes(audio)
        return out


def engine_availability(settings, llm, models_dir: Path) -> dict[str, Any]:
    v = settings.voice
    vosk_pkg = importlib.util.find_spec("vosk") is not None
    vosk_model = find_vosk_model(v.vosk_model_path, models_dir)
    oww = importlib.util.find_spec("openwakeword") is not None and importlib.util.find_spec("numpy") is not None
    piper_model = find_piper_model(v.piper_model_path, models_dir)
    ai_ok = llm.configured() and settings.ai.provider == "openai"
    return {
        "vosk": {"available": vosk_pkg and vosk_model is not None, "package": vosk_pkg,
                 "model": str(vosk_model) if vosk_model else None,
                 "hint": None if (vosk_pkg and vosk_model) else
                 ("pip install vosk" if not vosk_pkg else f"download a model (e.g. vosk-model-small-en-us-0.15) into {models_dir}")},
        "openwakeword": {"available": oww, "hint": None if oww else "pip install openwakeword numpy (optional, best 'Hey JARVIS' accuracy)"},
        "openai_stt": {"available": ai_ok, "model": v.stt_model, "hint": None if ai_ok else "configure an OpenAI API key"},
        "openai_tts": {"available": ai_ok, "model": v.tts_model, "voice": v.tts_voice, "hint": None if ai_ok else "configure an OpenAI API key"},
        "piper": {"available": bool(shutil.which("piper")) and piper_model is not None, "model": str(piper_model) if piper_model else None,
                  "hint": None if shutil.which("piper") else "pip install piper-tts and download a voice (.onnx + .json)"},
        "espeak": {"available": bool(shutil.which("espeak-ng") or shutil.which("espeak")),
                   "hint": None if (shutil.which("espeak-ng") or shutil.which("espeak")) else "sudo apt install espeak-ng"},
    }


def choose_engines(settings, llm, models_dir: Path) -> dict[str, Any]:
    v = settings.voice
    av = engine_availability(settings, llm, models_dir)
    chosen: dict[str, Any] = {"wake": None, "stt": None, "tts": None, "errors": []}
    # wake
    want = v.wake_engine
    try:
        if v.wake_word_enabled:
            if want in ("auto", "openwakeword") and av["openwakeword"]["available"]:
                chosen["wake"] = OpenWakeWord(v.wake_sensitivity)
            elif want in ("auto", "vosk") and av["vosk"]["available"]:
                chosen["wake"] = VoskWake(Path(av["vosk"]["model"]), v.wake_phrase, v.wake_sensitivity)
            else:
                chosen["errors"].append("Wake word unavailable: " + (av["openwakeword"]["hint"] if want == "openwakeword" else av["vosk"]["hint"] or ""))
    except Exception as exc:
        chosen["errors"].append(f"wake engine failed to load: {exc}")
    # stt
    try:
        if v.stt_engine in ("auto", "vosk") and av["vosk"]["available"]:
            chosen["stt"] = VoskSTT(Path(av["vosk"]["model"]))
        elif v.stt_engine in ("auto", "openai") and av["openai_stt"]["available"]:
            chosen["stt"] = OpenAISTT(llm, v.stt_model)
        else:
            chosen["errors"].append("Speech recognition unavailable: install Vosk + model, or configure OpenAI.")
    except Exception as exc:
        chosen["errors"].append(f"STT engine failed to load: {exc}")
    # tts
    try:
        if v.tts_engine in ("auto", "openai") and av["openai_tts"]["available"]:
            chosen["tts"] = OpenAITTS(llm, v.tts_model, v.tts_voice, v.tts_instructions, v.speed)
        elif v.tts_engine in ("auto", "piper") and av["piper"]["available"]:
            chosen["tts"] = PiperTTS(Path(av["piper"]["model"]), v.speed)
        elif v.tts_engine in ("auto", "espeak") and av["espeak"]["available"]:
            chosen["tts"] = EspeakTTS(v.espeak_voice, v.speed)
        else:
            chosen["errors"].append("Speech synthesis unavailable: install espeak-ng or piper, or configure OpenAI.")
    except Exception as exc:
        chosen["errors"].append(f"TTS engine failed to load: {exc}")
    chosen["availability"] = av
    return chosen


def speakable(text: str, max_chars: int = 450) -> str:
    """Convert a markdown answer into something pleasant to speak."""
    t = re.sub(r"```.*?```", " (I've put the code on screen.) ", text, flags=re.S)
    t = re.sub(r"`([^`]+)`", r"\1", t)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"https?://\S+", "a link", t)
    t = re.sub(r"^\s*[#>]+\s*", "", t, flags=re.M)
    t = re.sub(r"^\s*[-*•]\s+", "", t, flags=re.M)
    t = re.sub(r"^\s*\d+\.\s+", "", t, flags=re.M)
    t = re.sub(r"[*_~|]+", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > max_chars:
        cut = t[:max_chars]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        t = (cut[: end + 1] if end > max_chars * 0.4 else cut.rsplit(" ", 1)[0] + "…") + " The full details are on screen."
    return t


def play_file(path: Path, backend: str = "auto") -> subprocess.Popen:
    from jarvis.services.voice.audio import playback_command

    return subprocess.Popen(playback_command(str(path), backend), stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
