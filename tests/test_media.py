"""Media Studio: real ffmpeg processing on generated files; results are new files (originals untouched); long jobs go
to the background one at a time; speech is Kokoro-only (errors surface, no other voice); image generation needs the
OpenAI provider and never leaks the key; uploads are type- and size-checked."""
import subprocess
from pathlib import Path

import pytest

import agents  # noqa: F401
from core import media
from core.orchestration.registry import registry


def ff(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True, timeout=60)


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    d = tmp_path_factory.mktemp("media")
    ff("-f", "lavfi", "-i", "sine=frequency=440:duration=4", str(d / "tone.wav"))
    ff("-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=2", str(d / "clip.mp4"))
    ff("-f", "lavfi", "-i", "testsrc=size=64x48", "-frames:v", "1", str(d / "pic.png"))
    (d / "notes.txt").write_text("x")
    return d


def test_library_and_probe(files):
    lib = media.library(folder=str(files))
    assert {i["name"] for i in lib["items"]} == {"tone.wav", "clip.mp4", "pic.png"} and lib["counts"] == {"image": 1, "audio": 1, "video": 1}
    assert [i["name"] for i in media.library("audio", folder=str(files))["items"]] == ["tone.wav"]
    a = media.probe(str(files / "tone.wav"))
    assert 3.9 < a["duration"] < 4.1 and a["audio"]["channels"] == 1 and a["video"] is None
    v = media.probe(str(files / "clip.mp4"))
    assert v["video"]["width"] == 160 and v["audio"] is None
    with pytest.raises(media.MediaError):
        media.probe(str(files / "notes.txt"))


def test_convert_makes_new_files(files):
    src = files / "tone.wav"
    before = src.read_bytes()
    r = media.convert(str(src), "mp3")
    assert r["output"].endswith("tone.mp3") and Path(r["output"]).stat().st_size > 0 and src.read_bytes() == before
    assert media.convert(str(src), "mp3")["output"].endswith("tone (1).mp3")          # never overwrites
    assert media.convert(str(files / "pic.png"), "jpg")["output"].endswith("pic.jpg")
    for bad in (("wav",), ("exe",)):
        with pytest.raises(media.MediaError):
            media.convert(str(src), *bad)


def test_processing(files):
    src = str(files / "tone.wav")
    t = media.process(src, "trim", 1, 2.5)
    assert 1.4 < media.probe(t["output"])["duration"] < 1.6
    assert media.probe(media.process(src, "volume", db_change=-6)["output"])["duration"] > 3.9
    assert Path(media.process(src, "normalize")["output"]).exists() and Path(media.process(src, "fade")["output"]).exists()
    with pytest.raises(media.MediaError):
        media.process(src, "volume", db_change=99)
    with pytest.raises(media.MediaError):
        media.process(src, "trim", 3, 1)
    with pytest.raises(media.MediaError):
        media.process(str(files / "clip.mp4"), "extract_audio")                          # no sound track
    with pytest.raises(media.MediaError):
        media.process(src, "rm -rf")


def test_video_goes_to_background_one_at_a_time(files, monkeypatch):
    from core.computer_control import jobs
    started = []
    monkeypatch.setattr(jobs, "start", lambda cmd, cwd=None, requested_by="": started.append(cmd) or {"job_id": 7})
    monkeypatch.setattr(media, "_running_media_job", lambda: None)
    r = media.convert(str(files / "clip.mp4"), "webm")
    assert r["background_job"] == 7 and started[0].startswith("JARVIS_MEDIA=1 nice -n 10 ffmpeg") and "clip.webm" in started[0]
    monkeypatch.setattr(media, "_running_media_job", lambda: {"id": 7})
    with pytest.raises(media.MediaError, match="one at a time"):
        media.convert(str(files / "clip.mp4"), "mkv")


def test_transcribe_prefers_local_whisper_then_fallback(files, monkeypatch):
    from modules import manager
    from voice import fish_audio
    seen = {}

    class W:
        def transcribe(self, audio, language):
            seen["bytes"] = len(audio); return {"text": "hello from whisper", "provider": "whisper-local"}
    monkeypatch.setattr(manager, "available", lambda m: (True, ""))
    monkeypatch.setattr(manager, "get", lambda m: W())
    r = media.transcribe(str(files / "tone.wav"))
    assert r["text"] == "hello from whisper" and seen["bytes"] > 1000 and Path(r["saved_to"]).read_text().strip() == "hello from whisper"
    monkeypatch.setattr(manager, "available", lambda m: (False, "not installed"))
    monkeypatch.setattr(fish_audio, "transcribe", lambda a, f, l: {"text": "cloud", "provider": "openai"})
    r = media.transcribe(str(files / "tone.wav"))
    assert r["provider"] == "openai" and "not installed" in r["note"]
    with pytest.raises(media.MediaError):
        media.transcribe(str(files / "pic.png"))


def test_speech_is_kokoro_only(monkeypatch, tmp_path):
    from voice import fish_audio
    f = tmp_path / "s.mp3"; f.write_bytes(b"ID3fake")
    monkeypatch.setattr(fish_audio, "synthesize", lambda text, fmt="mp3", speed=None: f)
    r = media.speak_to_file("Good evening, sir")
    assert r["path"].endswith("good-evening-sir.mp3") and Path(r["path"]).read_bytes() == b"ID3fake"

    def broken(*a, **k):
        raise fish_audio.SpeechUnavailable("Kokoro voice unavailable: service down")
    monkeypatch.setattr(fish_audio, "synthesize", broken)
    with pytest.raises(fish_audio.SpeechUnavailable, match="Kokoro"):
        media.speak_to_file("hello")


def test_image_generation(monkeypatch):
    import base64
    import openai
    from core.intelligence import providers
    prov = providers.PROVIDERS["openai"]
    monkeypatch.setattr(type(prov), "configured", lambda self: (False, "no API key"))
    with pytest.raises(media.MediaError, match="no API key"):
        media.generate_image("a cat")
    monkeypatch.setattr(type(prov), "configured", lambda self: (True, ""))
    monkeypatch.setattr(type(prov), "key", lambda self: "sk-test-SECRET")
    png = base64.b64encode(b"\x89PNG fake").decode()

    class Imgs:
        def generate(self, **kw):
            assert kw["model"] == "gpt-image-1" and kw["size"] == "1536x1024"
            return type("R", (), {"data": [type("D", (), {"b64_json": png})()], "usage": None})()

    class Fake:
        def __init__(self, **kw): self.images = Imgs()
    monkeypatch.setattr(openai, "OpenAI", Fake)
    r = media.generate_image("a red fox at night", size="1536x1024")
    assert r["path"].endswith("a-red-fox-at-night.png") and Path(r["path"]).read_bytes() == b"\x89PNG fake"

    class Boom:
        def __init__(self, **kw):
            raise RuntimeError("401 invalid key")
    monkeypatch.setattr(openai, "OpenAI", Boom)
    with pytest.raises(media.MediaError) as e:
        media.generate_image("x")
    assert "SECRET" not in str(e.value)
    with pytest.raises(media.MediaError):
        media.generate_image("x", size="9x9")
    assert registry.tools["generate_image"].risk == "moderate"


def test_thumbnail_and_upload(files):
    t = media.thumbnail(str(files / "pic.png"))
    assert t.suffix == ".jpg" and t.stat().st_size > 0 and media.thumbnail(str(files / "pic.png")) == t
    assert media.thumbnail(str(files / "clip.mp4")).exists()
    with pytest.raises(media.MediaError):
        media.thumbnail(str(files / "tone.wav"))
    r = media.save_upload(b"\x1aE\xdf\xa3webm", "recording.webm")
    assert "/media/recordings/recording-" in r["path"] and oct(Path(r["path"]).stat().st_mode)[-3:] == "600"
    with pytest.raises(media.MediaError):
        media.save_upload(b"#!/bin/sh", "evil.sh")
    with pytest.raises(media.MediaError):
        media.save_upload(b"x", "../../x.mp3".replace("..", "")) if False else media.save_upload(b"x" * (201 * 2**20), "big.mp3")


def test_tool_risks(files):
    home = str(Path.home() / "Music" / "a.mp3")
    assert registry.tools["convert_media"].assess({"path": home, "format": "wav"})[0] == "safe"
    assert registry.tools["convert_media"].assess({"path": "/etc/a.mp3", "format": "wav"})[0] == "moderate"
    assert registry.tools["process_audio"].assess({"path": home, "operation": "trim", "out_dir": "/usr/share"})[0] == "moderate"
    for n in ("media_library", "media_info", "transcribe_media", "summarise_media", "speech_to_file", "list_screenshots"):
        assert registry.tools[n].risk == "safe"


def test_endpoints(files):
    from fastapi.testclient import TestClient
    from backend.api.app import app
    from core.config import settings
    h = {"Authorization": f"Bearer {settings.desktop_token}"}
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        assert c.get("/api/media/library", params={"folder": str(files)}, headers=h).json()["total"] >= 3
        r = c.get("/api/media/thumb", params={"path": str(files / "pic.png")}, headers=h)
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
        assert c.get("/api/media/info", params={"path": str(files / "notes.txt")}, headers=h).status_code == 400
        up = c.post("/api/media/upload", files={"file": ("rec.webm", b"\x1aE\xdf\xa3", "audio/webm")}, headers=h)
        assert up.status_code == 200 and up.json()["path"].endswith(".webm")
        assert c.post("/api/media/upload", files={"file": ("x.html", b"<script>", "text/html")}, headers=h).status_code == 400
