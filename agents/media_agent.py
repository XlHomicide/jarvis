"""Media agent – Media Studio: library, transcription, video summaries, Kokoro speech, screenshots, image
generation, audio processing and conversion. Results are new files; nothing is overwritten or deleted."""
from __future__ import annotations

from pathlib import Path

from core import media
from core.orchestration.registry import registry

M = "media"
S = {"type": "string"}


def _p(req, **props):
    return {"type": "object", "properties": props, "required": req}


def _in_home(path: str | None) -> bool:
    if not path:
        return True
    try:
        p = Path(path).expanduser().resolve()
    except OSError:
        return False
    return Path.home().resolve() in p.parents


def _write_risk(a):
    if _in_home(a.get("path")) and _in_home(a.get("out_dir")):
        return "safe", "Creates a new file next to the original (nothing is overwritten)."
    return "moderate", "Reads or writes media outside your home folder."


@registry.tool(M, "media_library", "List the owner's pictures, audio and video (Pictures, Music, Videos, Downloads, Desktop, "
               "screenshots, JARVIS media), newest first, optionally filtered by kind or name.",
               _p([], kind={"type": "string", "enum": ["image", "audio", "video"]}, search=S, folder=S, limit={"type": "integer"}))
def media_library(a):
    r = media.library(a.get("kind"), a.get("search") or "", a.get("folder"), int(a.get("limit") or 50))
    return {**r, "items": [{k: i[k] for k in ("path", "kind", "size", "mtime")} for i in r["items"]]}


@registry.tool(M, "media_info", "Duration, resolution, codecs and tags of a media file.", _p(["path"], path=S))
def media_info(a):
    return media.probe(a["path"])


@registry.tool(M, "transcribe_media", "Transcribe speech in an audio or video file to text (local Whisper first). Saves a .txt.",
               _p(["path"], path=S, language={"type": "string", "description": "e.g. en; empty = detect"}))
def transcribe_media(a):
    return media.transcribe(a["path"], a.get("language") or None)


@registry.tool(M, "summarise_media", "Summarise a video or recording: transcribe it, then give an overview, key points and "
               "action items. Saves transcript and summary.", _p(["path"], path=S, focus=S, language=S))
def summarise_media(a):
    return media.summarise(a["path"], a.get("language") or None, a.get("focus") or "")


@registry.tool(M, "speech_to_file", "Turn text into an MP3 with JARVIS's Kokoro voice (saved in Media Studio).",
               _p(["text"], text=S, speed={"type": "number", "description": "0.7–1.3"}))
def speech_to_file(a):
    return media.speak_to_file(a["text"], a.get("speed"))


@registry.tool(M, "list_screenshots", "List saved screenshots, newest first.")
def list_screenshots(a):
    return media.screenshots()[:50]


@registry.tool(M, "generate_image", "Generate an image from a description with OpenAI (costs money per image). Saved as PNG.",
               _p(["prompt"], prompt=S, size={"type": "string", "enum": ["1024x1024", "1536x1024", "1024x1536"]},
                  quality={"type": "string", "enum": ["low", "medium", "high"]}), risk="moderate")
def generate_image(a):
    from core import serious_mode
    default = serious_mode.settings()["image_quality"] if serious_mode.active() else "medium"
    return media.generate_image(a["prompt"], a.get("size") or "1024x1024", a.get("quality") or default)


@registry.tool(M, "convert_media", "Convert a media file to another format (audio: mp3 wav ogg flac m4a opus; video: mp4 webm mkv "
               "gif mp3; image: png jpg webp). Makes a new file; long jobs run in the background.",
               _p(["path", "format"], path=S, format=S, out_dir=S), risk=_write_risk)
def convert_media(a):
    return media.convert(a["path"], a["format"], a.get("out_dir"))


@registry.tool(M, "process_audio", "Audio processing on an audio/video file: trim (start/end seconds), normalize loudness, "
               "volume (+/- dB), mono, fade in/out, extract_audio (video → mp3). Makes a new file.",
               _p(["path", "operation"], path=S, operation={"type": "string", "enum": list(media.OPS)},
                  start={"type": "number"}, end={"type": "number"}, db={"type": "number"}, out_dir=S), risk=_write_risk)
def process_audio(a):
    return media.process(a["path"], a["operation"], a.get("start"), a.get("end"), a.get("db"), a.get("out_dir"))


@registry.tool(M, "open_in_media_studio", "Open Media Studio on the owner's screen, optionally on one file.",
               _p([], path=S))
def open_in_media_studio(a, ctx):
    from urllib.parse import quote
    from core.events import bus
    route = "media" + (f"?path={quote(a['path'])}" if a.get("path") else "")
    bus.publish("ui.command", {"client": "desktop" if ctx.principal.client == "desktop" else "remote", "action": "open", "app": "media", "route": route})
    return {"opened": "Media Studio", "file": a.get("path")}
