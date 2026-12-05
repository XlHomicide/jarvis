"""Speech output: Kokoro is JARVIS's only TTS engine – no fallback, no switching, spoken text = displayed text."""
from pathlib import Path

import pytest

import modules  # noqa: F401
from modules.kokoro_tts import speakable
from voice import fish_audio


class FakeKokoro:
    def __init__(self, fail=False, voice="bm_george"):
        self.fail, self.calls, self.voice = fail, [], voice

    def cfg(self, key):
        return {"voice": self.voice}[key]

    def synthesize(self, text, out, voice=None, speed=1.0, fmt="mp3"):
        self.calls.append((text, voice, speed, fmt))
        if self.fail:
            raise RuntimeError("model crashed")
        Path(out).write_bytes(b"ID3kokoro-audio")
        return {"seconds": 0.1}


@pytest.fixture
def no_other_engine(monkeypatch):
    """Any HTTP call to a cloud TTS during speech generation fails the test."""
    import httpx

    def guard(*a, **k):
        raise AssertionError(f"network TTS call attempted: {a[:2]}")
    monkeypatch.setattr(httpx, "stream", guard)
    monkeypatch.setattr(httpx, "post", guard)


def test_fish_tts_code_is_gone():
    assert not hasattr(fish_audio, "_fish_synthesize")
    assert fish_audio.tts_provider() == "kokoro"


def test_synthesize_always_uses_kokoro(monkeypatch, no_other_engine):
    k = FakeKokoro()
    monkeypatch.setattr(fish_audio, "_kokoro_module", lambda: k)
    text = f"Exclusive engine test {id(k)}"
    path = fish_audio.synthesize(text)
    assert k.calls and k.calls[0][0] == text and k.calls[0][1] == "bm_george"
    assert path.name.startswith("tts-") and path.read_bytes() == b"ID3kokoro-audio"
    assert fish_audio.last_engine == {"engine": "kokoro", "voice": "bm_george", "error": None}
    fish_audio.synthesize(text)            # cached: not synthesised twice
    assert len(k.calls) == 1


def test_fish_voice_id_is_ignored(monkeypatch, no_other_engine):
    k = FakeKokoro()
    monkeypatch.setattr(fish_audio, "_kokoro_module", lambda: k)
    fish_audio.synthesize(f"voice id ignored {id(k)}", voice_id="some-fish-reference")
    assert k.calls[0][1] == "bm_george"


def test_kokoro_failure_raises_no_fallback(monkeypatch, no_other_engine):
    monkeypatch.setattr(fish_audio, "configured", lambda: True)   # even with a Fish key present
    monkeypatch.setattr(fish_audio, "_kokoro_module", lambda: FakeKokoro(fail=True))
    with pytest.raises(fish_audio.SpeechUnavailable, match="Kokoro speech failed: model crashed"):
        fish_audio.synthesize(f"no fallback {id(monkeypatch)}")
    assert "model crashed" in fish_audio.last_engine["error"]


def test_kokoro_unavailable_raises(monkeypatch, no_other_engine):
    from modules import manager
    monkeypatch.setattr(fish_audio, "configured", lambda: True)
    monkeypatch.setattr(manager, "available", lambda mid: (False, "The Kokoro module is disabled."))
    with pytest.raises(fish_audio.SpeechUnavailable, match="disabled"):
        fish_audio.synthesize("anything")
    assert fish_audio.tts_available() is False
    assert fish_audio.speak_anywhere("hello")["spoken"] is False


def test_same_voice_for_every_caller(monkeypatch, no_other_engine):
    """Replies, briefings/reminders (speak_anywhere) and calls all go through synthesize with the one voice."""
    k = FakeKokoro(voice="bf_emma")
    monkeypatch.setattr(fish_audio, "_kokoro_module", lambda: k)
    monkeypatch.setattr(type(fish_audio.bus), "client_count", property(lambda self: 1))
    fish_audio.speak_anywhere(f"briefing {id(k)}")
    fish_audio.synthesize(f"reply {id(k)}")
    assert {c[1] for c in k.calls} == {"bf_emma"}


def test_telephony_never_uses_polly(monkeypatch):
    from backend.integrations import telephony as tel
    src = Path(tel.__file__).read_text()
    assert "<Say voice" not in src and "Polly." not in src and "<Say>" not in src.replace("(<Say>/Polly)", "")
    monkeypatch.setattr(fish_audio, "_kokoro_module", lambda: FakeKokoro(fail=True))
    monkeypatch.setattr(tel.telephony, "public_url", lambda: "https://example.invalid")
    assert tel.telephony._speech("hello") == "<Hangup/>"


def test_call_refused_without_public_url(monkeypatch):
    from backend.integrations import telephony as tel
    monkeypatch.setattr(tel.telephony, "configured", lambda: True)
    monkeypatch.setattr(tel.telephony, "public_url", lambda: "")
    with pytest.raises(RuntimeError, match="Kokoro voice"):
        tel.telephony.call("+447700900123", "test")


def test_no_ai_tool_changes_voice():
    from core.orchestration.registry import registry
    assert "kokoro_set_voice" not in registry.tools


@pytest.mark.parametrize("md, spoken", [
    ("**Done.** The file is `report.pdf`.", "Done. The file is report.pdf."),
    ("See [the docs](https://example.com/x) now", "See the docs now"),
    ("## Status\n- CPU fine\n- RAM fine", "Status\nCPU fine\nRAM fine"),
    ("Visit https://example.com today", "Visit link today"),
    ("Run this:\n```bash\nrm -rf x\n```\nthen stop", "Run this:\n (code omitted) \nthen stop"),
    ("snake_case_name stays", "snake_case_name stays"),
])
def test_speakable_keeps_words_drops_markdown(md, spoken):
    assert speakable(md) == spoken


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from backend.api.app import app
    from core.config import settings
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        c.headers["Authorization"] = f"Bearer {settings.desktop_token}"
        yield c


@pytest.mark.parametrize("engine", ["fish", "kokoro", "espeak"])
def test_engine_cannot_be_switched(client, engine):
    r = client.put("/api/settings", json={"preferences": {"tts_provider": engine}})
    assert r.status_code == 400 and "only voice engine" in r.json()["detail"]


def test_voice_endpoints(client):
    st = client.get("/api/voice/status").json()
    assert st["tts_provider"] == "kokoro" and "voice" in st
    j = client.get("/api/voice/engines").json()
    assert j["provider"] == "kokoro" and "voices" in j["kokoro"] and "fish" not in j


def test_kokoro_voice_rejects_unknown(client):
    assert client.put("/api/voice/kokoro", json={"voice": "zz_nobody"}).status_code == 400
