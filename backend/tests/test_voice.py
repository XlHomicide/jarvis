"""Voice pipeline: real eSpeak synthesis, VAD on real speech audio, full conversation state machine.

Microphone capture and the Vosk recogniser need hardware / a model download and are
exercised here with real synthesized speech fed through the same frame pipeline.
"""

from __future__ import annotations

import array
import asyncio
import importlib.util
import math
import shutil
import wave
from pathlib import Path

import pytest

from jarvis.services.voice import audio
from jarvis.services.voice.engines import EspeakTTS
from jarvis.services.voice.engines import speakable
from jarvis.services.voice.service import _strip_wake

needs_espeak = pytest.mark.skipif(not (shutil.which("espeak-ng") or shutil.which("espeak")), reason="espeak-ng not installed")


def resample_to_16k(path: Path) -> bytes:
    with wave.open(str(path), "rb") as w:
        rate, ch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    assert sw == 2
    src = array.array("h", raw)
    if ch == 2:
        src = array.array("h", src[::2])
    n = int(len(src) * 16000 / rate)
    out = array.array("h", [0] * n)
    for i in range(n):
        x = i * rate / 16000
        j = int(x)
        f = x - j
        a = src[j] if j < len(src) else 0
        b = src[j + 1] if j + 1 < len(src) else a
        out[i] = int(a + (b - a) * f)
    return out.tobytes()


@pytest.fixture()
def speech_pcm(tmp_path, run):
    tts = EspeakTTS("en-gb", 1.0)
    wav = run(tts.synthesize("Hey Jarvis, open my terminal please", tmp_path))
    return resample_to_16k(wav)


def frames(pcm: bytes):
    for i in range(0, len(pcm) - audio.FRAME_BYTES + 1, audio.FRAME_BYTES):
        yield pcm[i:i + audio.FRAME_BYTES]


SILENCE = b"\x00\x00" * audio.FRAME_SAMPLES


@needs_espeak
def test_espeak_synthesis_produces_audio(tmp_path, run):
    wav = run(EspeakTTS("en-gb", 1.1).synthesize("Good evening. All systems are operational.", tmp_path))
    with wave.open(str(wav)) as w:
        seconds = w.getnframes() / w.getframerate()
    assert wav.read_bytes()[:4] == b"RIFF" and seconds > 1.0


@needs_espeak
def test_vad_detects_real_speech(speech_pcm):
    vad = audio.EnergyVAD(0.5)
    for _ in range(30):
        vad.is_speech(audio.rms(SILENCE))
    speech_frames = sum(vad.is_speech(audio.rms(f)) for f in frames(speech_pcm))
    total = len(speech_pcm) // audio.FRAME_BYTES
    assert speech_frames > total * 0.3
    assert not any(vad.is_speech(audio.rms(SILENCE)) for _ in range(30))
    rep = audio.analyse_recording(speech_pcm)
    assert rep["ok"] and rep["peak_dbfs"] > -30
    assert audio.analyse_recording(SILENCE * 100)["verdict"].startswith("silent")


class StubWake:
    name = "stub"

    def __init__(self):
        self.fired = False

    def feed(self, frame):
        if not self.fired and audio.rms(frame) > 1500:
            self.fired = True
            return True
        return False

    def reset(self):
        pass


class StubSTT:
    name = "stub-stt"
    streaming = True

    def __init__(self):
        self.frames = 0

    def start(self):
        self.frames = 0

    def feed(self, frame):
        self.frames += 1

    async def finish(self, pcm):
        return "hey jarvis open terminal" if len(pcm) > 16000 else ""


@needs_espeak
def test_full_voice_conversation_state_machine(started, speech_pcm, monkeypatch, tmp_path):
    ctx, loop = started
    import jarvis.services.voice.service as svc
    import subprocess

    played = []
    monkeypatch.setattr(svc, "play_file", lambda path, backend="auto": (played.append(Path(path).name), subprocess.Popen(["true"]))[1])
    v = ctx.voice
    ctx.settings.update({"voice": {"chime": False, "continuous_mode": True, "follow_up_seconds": 1, "silence_ms": 600}})
    v.engines = {"wake": StubWake(), "stt": StubSTT(), "tts": EspeakTTS("en-gb", 1.2)}
    v.vad = audio.EnergyVAD(0.5)
    v.state = "idle"
    heard = []

    async def on_utterance(text):
        heard.append(text)
        return await ctx.orchestrator.handle_voice(text)

    v.on_utterance = on_utterance
    states = []
    sub = ctx.bus.subscribe()

    async def scenario():
        v.loop = asyncio.get_running_loop()
        for _ in range(20):
            v.process_frame(SILENCE)
        assert v.state == "idle"
        for f in frames(speech_pcm):
            v.process_frame(f)
        assert v.state == "listening"
        for f in frames(speech_pcm):  # the command itself
            v.process_frame(f)
        for _ in range(40):
            v.process_frame(SILENCE)
            await asyncio.sleep(0)
        for _ in range(200):
            await asyncio.sleep(0.05)
            if v.state == "listening" and heard:
                break
        while not sub.queue.empty():
            e = sub.queue.get_nowait()
            if e["type"] == "voice.state":
                states.append(e["data"]["state"])
        # follow-up window expires without speech -> back to idle
        for _ in range(int(1.4 / 0.03)):
            v.process_frame(SILENCE)
            await asyncio.sleep(0.03)

    loop.run_until_complete(scenario())
    assert heard == ["open terminal"]  # wake phrase stripped
    assert ["listening", "processing", "speaking"] == [s for s in dict.fromkeys(states) if s in ("listening", "processing", "speaking")]
    assert played and played[0].startswith("tts-")
    assert v.state == "idle"
    msgs = ctx.db.query("SELECT role, origin, content FROM messages")
    assert msgs[0]["origin"] == "voice" and msgs[0]["content"] == "open terminal" and msgs[1]["role"] == "assistant"


def test_push_to_talk_finish(started):
    ctx, loop = started
    v = ctx.voice
    v.engines = {"wake": None, "stt": StubSTT(), "tts": None}
    v.vad = audio.EnergyVAD(0.5)
    got = []

    async def on_utterance(t):
        got.append(t)
        return None

    v.on_utterance = on_utterance

    async def scenario():
        v.loop = asyncio.get_running_loop()
        v._begin_listening("ptt")
        tone = array.array("h", [int(8000 * math.sin(i / 5)) for i in range(audio.FRAME_SAMPLES)]).tobytes()
        for _ in range(40):
            v.process_frame(tone)
        assert v.state == "listening"  # PTT ignores silence detection
        v._ptt_finish.set()
        v.process_frame(SILENCE)
        await asyncio.sleep(0.2)

    loop.run_until_complete(scenario())
    assert got == ["open terminal"]


def test_text_helpers():
    assert _strip_wake("Hey Jarvis, open terminal", "hey jarvis") == "open terminal"
    assert _strip_wake("jarvis what time is it", "hey jarvis") == "what time is it"
    s = speakable("**Done.** Here's the code:\n```python\nprint(1)\n```\n- item one\n- item two\nSee https://example.com", 400)
    assert "```" not in s and "print(1)" not in s and "**" not in s and "a link" in s
    long = speakable("Sentence one is here. " * 60, 120)
    assert len(long) < 220 and long.endswith("on screen.")


def test_engine_availability_is_honest(ctx):
    from jarvis.services.voice.engines import engine_availability

    av = engine_availability(ctx.settings.current, ctx.llm, ctx.paths.models)
    assert av["espeak"]["available"] == bool(shutil.which("espeak-ng") or shutil.which("espeak"))
    if importlib.util.find_spec("vosk") is None:
        assert not av["vosk"]["available"] and "pip install vosk" in av["vosk"]["hint"]
    assert not av["openai_stt"]["available"]  # no API key configured in tests
    st = ctx.voice.status()
    assert st["enabled"] is False and "availability" in st


def test_capture_command_selection():
    if not audio.capture_backends():
        with pytest.raises(RuntimeError):
            audio.capture_command("auto")
    assert audio.capture_command("arecord", "plughw:1,0")[-2:] == ["-D", "plughw:1,0"]
    assert audio.capture_command("parec", "alsa_input.usb")[-1] == "--device=alsa_input.usb"
    wav = audio.pcm_to_wav(SILENCE)
    assert wav[:4] == b"RIFF"
