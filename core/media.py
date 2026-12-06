"""Media Studio – the owner's pictures, audio and video in one place.

* Library: media files in ~/Pictures, ~/Music, ~/Videos, ~/Downloads, ~/Desktop and JARVIS's own media folder.
* Transcription: local Whisper first (offline), then JARVIS's normal speech-to-text chain; video audio is extracted
  with ffmpeg first. Video summaries = transcript + one AI summary.
* Speech: Kokoro (the one JARVIS voice) only – if Kokoro fails the error is reported, never another voice.
* Image generation: OpenAI images with the configured key (it costs money: the tool is 'moderate').
* Processing / conversion: ffmpeg. Results are always NEW files (never overwrite); long jobs (video, > 3 min of
  audio) run as background jobs, one media job at a time (no two heavy jobs together on this USB system).
"""
from __future__ import annotations

import base64
import json
import os
import re
import shlex
import shutil
import subprocess
import time
from pathlib import Path

from core.config import settings

MEDIA_DIR = settings.data_dir / "media"
SCREENSHOT_DIRS = [settings.data_dir / "screenshots", Path.home() / "Pictures" / "Screenshots"]
IMAGE = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg", ".heic", ".tiff"}
AUDIO = {".mp3", ".wav", ".ogg", ".oga", ".flac", ".m4a", ".aac", ".opus", ".webm_audio"}
VIDEO = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".mpg", ".mpeg", ".wmv"}
CONVERT = {"audio": ["mp3", "wav", "ogg", "flac", "m4a", "opus"], "video": ["mp4", "webm", "mkv", "gif", "mp3"],
           "image": ["png", "jpg", "webp"]}
OPS = ("trim", "normalize", "volume", "mono", "fade", "extract_audio")
INLINE_SECONDS = 180            # audio up to 3 min is processed inline; longer / video → background job
_cache: dict = {}


class MediaError(ValueError):
    pass


def kind_of(p: Path) -> str | None:
    e = p.suffix.lower()
    return "image" if e in IMAGE else "audio" if e in AUDIO else "video" if e in VIDEO else None


def roots() -> list[Path]:
    h = Path.home()
    out = [MEDIA_DIR, *SCREENSHOT_DIRS, h / "Pictures", h / "Music", h / "Videos", h / "Downloads", h / "Desktop"]
    seen, res = set(), []
    for r in out:
        if r.is_dir() and r.resolve() not in seen:
            seen.add(r.resolve()); res.append(r)
    return res


def _out_dir(sub: str) -> Path:
    d = MEDIA_DIR / sub
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(MEDIA_DIR, 0o700)
    return d


def _unique(p: Path) -> Path:
    if not p.exists():
        return p
    for i in range(1, 1000):
        q = p.with_name(f"{p.stem} ({i}){p.suffix}")
        if not q.exists():
            return q
    raise MediaError("Too many files with that name")


def _file(path: str) -> Path:
    p = Path(os.path.expanduser(path or "")).resolve()
    if not p.is_file():
        raise MediaError(f"File not found: {path}")
    return p


# ------------------------------------------------------------------ library
def library(kind: str | None = None, q: str = "", folder: str | None = None, limit: int = 500) -> dict:
    key = (kind, q, folder)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < 30:
        return hit[1]
    bases = [Path(os.path.expanduser(folder)).resolve()] if folder else roots()
    items, seen = [], set()
    for base in bases:
        for dirpath, dirs, files in os.walk(base):
            depth = len(Path(dirpath).relative_to(base).parts)
            dirs[:] = [d for d in dirs if not d.startswith(".") and depth < 3 and d not in ("node_modules", "__pycache__")]
            for f in files:
                p = Path(dirpath) / f
                k = kind_of(p)
                if not k or (kind and k != kind) or (q and q.lower() not in f.lower()) or str(p) in seen:
                    continue
                seen.add(str(p))
                try:
                    st = p.stat()
                except OSError:
                    continue
                items.append({"path": str(p), "name": f, "kind": k, "size": st.st_size, "mtime": st.st_mtime,
                              "folder": str(base)})
    items.sort(key=lambda x: -x["mtime"])
    counts = {k: sum(1 for i in items if i["kind"] == k) for k in ("image", "audio", "video")}
    res = {"items": items[:limit], "total": len(items), "counts": counts, "roots": [str(r) for r in roots()]}
    _cache[key] = (time.time(), res)
    return res


def probe(path: str) -> dict:
    p = _file(path)
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(p)],
                       capture_output=True, text=True, timeout=30)
    if r.returncode:
        raise MediaError(f"Not a readable media file: {r.stderr.strip()[:200]}")
    j = json.loads(r.stdout or "{}")
    fmt = j.get("format", {})
    v = next((s for s in j.get("streams", []) if s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic") != 1), None)
    a = next((s for s in j.get("streams", []) if s.get("codec_type") == "audio"), None)
    dur = float(fmt.get("duration") or 0) or None
    return {"path": str(p), "kind": kind_of(p), "size": p.stat().st_size, "duration": dur,
            "format": fmt.get("format_long_name"), "bitrate": int(fmt.get("bit_rate") or 0) or None,
            "video": {"codec": v.get("codec_name"), "width": v.get("width"), "height": v.get("height"),
                      "fps": _fps(v.get("avg_frame_rate"))} if v else None,
            "audio": {"codec": a.get("codec_name"), "channels": a.get("channels"), "sample_rate": int(a.get("sample_rate") or 0) or None} if a else None,
            "tags": {k: v for k, v in (fmt.get("tags") or {}).items() if k.lower() in ("title", "artist", "album", "date", "genre")}}


def _fps(s):
    try:
        n, d = (int(x) for x in (s or "0/1").split("/"))
        return round(n / d, 2) if d else None
    except ValueError:
        return None


# ------------------------------------------------------------------ transcription & summaries
def _speech_audio(p: Path) -> bytes:
    """16 kHz mono MP3 of a file's speech track (small enough for any speech-to-text engine)."""
    r = subprocess.run(["nice", "-n", "10", "ffmpeg", "-nostdin", "-v", "error", "-i", str(p), "-vn", "-ac", "1", "-ar", "16000",
                        "-b:a", "32k", "-f", "mp3", "-"], capture_output=True, timeout=900)
    if r.returncode or not r.stdout:
        raise MediaError(f"Couldn't read the audio: {r.stderr.decode(errors='replace').strip()[-200:] or 'no audio track'}")
    return r.stdout


def transcribe(path: str, language: str | None = None) -> dict:
    p = _file(path)
    if kind_of(p) not in ("audio", "video"):
        raise MediaError("Transcription needs an audio or video file")
    audio = _speech_audio(p)
    res, errors = None, []
    try:
        from modules import manager
        ok, why = manager.available("whisper")
        if ok:
            res = manager.get("whisper").transcribe(audio, language)
        else:
            errors.append(f"local Whisper: {why}")
    except Exception as exc:
        errors.append(f"local Whisper: {exc}")
    if res is None:
        if len(audio) > 25 * 2**20:
            raise MediaError("Too long for cloud transcription (max ~100 min) and local Whisper isn't available: " + "; ".join(errors))
        from voice import fish_audio
        res = fish_audio.transcribe(audio, "speech.mp3", language)
    text = (res.get("text") or "").strip()
    out = _unique(_out_dir("transcripts") / f"{p.stem}.txt")
    out.write_text(text + "\n")
    return {"file": str(p), "text": text, "words": len(text.split()), "provider": res.get("provider"),
            "language": res.get("language"), "saved_to": str(out), **({"note": "; ".join(errors)} if errors else {})}


def summarise(path: str, language: str | None = None, focus: str = "") -> dict:
    t = transcribe(path, language)
    if t["words"] < 5:
        return {**t, "summary": "There's no clear speech in this file to summarise."}
    from core.intelligence.engine import complete
    info = probe(path)
    dur = f"{int(info['duration'] // 60)} min" if info.get("duration") else "unknown length"
    summary = complete(f"Summarise this {info['kind']} ({Path(path).name}, {dur}) from its transcript. Give: a 2–3 sentence "
                       f"overview, the key points as bullets, and any decisions, dates or action items. {('Focus on: ' + focus) if focus else ''}"
                       f"\n\nTranscript:\n{t['text'][:60000]}", purpose="media_summary",
                       system="You summarise recordings accurately. Use only what the transcript says.", max_tokens=1200)
    out = Path(t["saved_to"]).with_suffix(".summary.md")
    out.write_text(summary + "\n")
    return {**{k: t[k] for k in ("file", "words", "provider", "saved_to")}, "summary": summary, "summary_saved_to": str(out)}


# ------------------------------------------------------------------ speech, screenshots, images
def speak_to_file(text: str, speed: float | None = None) -> dict:
    text = (text or "").strip()
    if not text:
        raise MediaError("Nothing to say")
    from voice import fish_audio
    src = fish_audio.synthesize(text[:5000], fmt="mp3", speed=speed)       # Kokoro only; raises if Kokoro fails
    slug = re.sub(r"[^\w]+", "-", text[:40]).strip("-").lower() or "speech"
    dst = _unique(_out_dir("speech") / f"{slug}.mp3")
    shutil.copyfile(src, dst)
    return {"path": str(dst), "size": dst.stat().st_size, "voice": fish_audio.last_engine.get("voice")}


def screenshots() -> list[dict]:
    out = []
    for d in SCREENSHOT_DIRS:
        if d.is_dir():
            for p in d.iterdir():
                if p.is_file() and kind_of(p) == "image":
                    st = p.stat()
                    out.append({"path": str(p), "name": p.name, "size": st.st_size, "mtime": st.st_mtime})
    return sorted(out, key=lambda x: -x["mtime"])[:300]


def take_screenshot() -> dict:
    from core.computer_control import system
    r = system.screenshot()
    _cache.clear()
    return r


def save_upload(data: bytes, filename: str, sub: str = "recordings") -> dict:
    ext = Path(filename or "").suffix.lower()
    if ext not in AUDIO | VIDEO | IMAGE | {".webm"}:
        raise MediaError("Unsupported file type")
    if len(data) > 200 * 2**20:
        raise MediaError("File too large (max 200 MB)")
    stem = re.sub(r"[^\w.-]+", "-", Path(filename).stem)[:60] or "recording"
    dst = _unique(_out_dir(sub) / f"{stem}-{time.strftime('%Y%m%d-%H%M%S')}{ext}")
    dst.write_bytes(data)
    os.chmod(dst, 0o600)
    _cache.clear()
    return {"path": str(dst), "size": len(data)}


def generate_image(prompt: str, size: str = "1024x1024", quality: str = "medium") -> dict:
    prompt = (prompt or "").strip()
    if not prompt:
        raise MediaError("Describe the image")
    if size not in ("1024x1024", "1536x1024", "1024x1536"):
        raise MediaError("Size must be 1024x1024, 1536x1024 or 1024x1536")
    if quality not in ("low", "medium", "high"):
        raise MediaError("Quality must be low, medium or high")
    from core.intelligence import providers
    prov = providers.PROVIDERS["openai"]
    ok, why = prov.configured()
    if not ok:
        raise MediaError(f"Image generation needs the OpenAI provider: {why}")
    from core import ai_usage
    try:                                         # a high-quality 1536px image is ≈6,200 output tokens
        ai_usage.guard("openai", "gpt-image-1", len(prompt), {"low": 400, "medium": 1600, "high": 6300}[quality])
    except ai_usage.BudgetExceeded as exc:
        raise MediaError(str(exc))
    from openai import OpenAI
    try:
        r = OpenAI(api_key=prov.key(), timeout=180).images.generate(model="gpt-image-1", prompt=prompt[:4000], size=size,
                                                                     quality=quality, n=1)
    except Exception as exc:                     # the SDK's message never contains the key
        raise MediaError(f"Image generation failed: {str(exc)[:300]}")
    data = base64.b64decode(r.data[0].b64_json)
    slug = re.sub(r"[^\w]+", "-", prompt[:40]).strip("-").lower() or "image"
    dst = _unique(_out_dir("images") / f"{slug}.png")
    dst.write_bytes(data)
    _cache.clear()
    try:
        from database.db import db, now
        u = getattr(r, "usage", None)
        db.insert("api_usage", provider="openai", model="gpt-image-1", purpose="image",
                  prompt_tokens=getattr(u, "input_tokens", 0) or 0, completion_tokens=getattr(u, "output_tokens", 0) or 0,
                  created_at=now())
    except Exception:
        pass
    return {"path": str(dst), "size": len(data), "prompt": prompt, "image_size": size, "quality": quality}


# ------------------------------------------------------------------ processing & conversion
def _running_media_job() -> dict | None:
    from core.computer_control import jobs
    return next((j for j in jobs.recent(30) if j["status"] == "running" and "JARVIS_MEDIA=1" in (j["command"] or "")), None)


def _run_ffmpeg(args: list[str], dst: Path, duration: float | None, heavy: bool) -> dict:
    cmd = ["nice", "-n", "10", "ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-threads", "2", *args, str(dst)]
    if heavy:
        busy = _running_media_job()
        if busy:
            raise MediaError(f"Another media job is running (background job #{busy['id']}) – one at a time on this computer")
        from core.computer_control import jobs
        j = jobs.start("JARVIS_MEDIA=1 " + shlex.join(cmd), cwd=str(dst.parent), requested_by="media")
        return {"output": str(dst), "background_job": j["job_id"],
                "note": "Running in the background – you'll get a notification when it's done."}
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if r.returncode or not dst.exists():
        dst.unlink(missing_ok=True)
        raise MediaError(f"ffmpeg failed: {r.stderr.strip()[-300:]}")
    _cache.clear()
    return {"output": str(dst), "size": dst.stat().st_size}


def _dest(p: Path, suffix: str, ext: str, out_dir: str | None) -> Path:
    d = Path(os.path.expanduser(out_dir)).resolve() if out_dir else p.parent
    if not os.access(d, os.W_OK):
        d = _out_dir("processed")
    return _unique(d / f"{p.stem}{suffix}.{ext}")


def convert(path: str, fmt: str, out_dir: str | None = None) -> dict:
    p = _file(path)
    k = kind_of(p)
    fmt = (fmt or "").lower().lstrip(".")
    if not k or fmt not in CONVERT.get(k, []):
        raise MediaError(f"Can convert {k or 'this file'} to: {', '.join(CONVERT.get(k, [])) or 'nothing'}")
    if p.suffix.lower() == f".{fmt}":
        raise MediaError(f"It's already .{fmt}")
    dst = _dest(p, "", fmt, out_dir)
    args = ["-i", str(p)]
    if k == "image":
        args += ["-frames:v", "1"] + (["-q:v", "3"] if fmt == "jpg" else [])
        return _run_ffmpeg(args, dst, None, heavy=False)
    if fmt == "gif":
        args += ["-vf", "fps=12,scale=640:-1:flags=lanczos", "-t", "30"]
    elif fmt == "mp3":
        args += ["-vn", "-b:a", "192k"]
    dur = (probe(str(p)).get("duration") or 0)
    return _run_ffmpeg(args, dst, dur, heavy=k == "video" or dur > INLINE_SECONDS)


def process(path: str, op: str, start: float | None = None, end: float | None = None, db_change: float | None = None,
            out_dir: str | None = None) -> dict:
    p = _file(path)
    k = kind_of(p)
    if op not in OPS:
        raise MediaError(f"Operation must be one of: {', '.join(OPS)}")
    if k not in ("audio", "video"):
        raise MediaError("Audio processing needs an audio or video file")
    info = probe(str(p))
    dur = info.get("duration") or 0
    ext = p.suffix.lstrip(".").lower()
    args = ["-i", str(p)]
    if op == "trim":
        s, e = float(start or 0), float(end or dur)
        if not 0 <= s < e or (dur and s >= dur):
            raise MediaError("Trim needs 0 ≤ start < end (seconds)")
        args = ["-ss", f"{s}", "-to", f"{e}", "-i", str(p)] + (["-c", "copy"] if k == "video" else [])
        new_dur = e - s
    elif op == "normalize":
        args += ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11"] + (["-c:v", "copy"] if k == "video" else [])
        new_dur = dur
    elif op == "volume":
        if db_change is None or not -30 <= float(db_change) <= 30:
            raise MediaError("Volume change is -30…+30 dB")
        args += ["-af", f"volume={float(db_change)}dB"] + (["-c:v", "copy"] if k == "video" else [])
        new_dur = dur
    elif op == "mono":
        args += ["-ac", "1"] + (["-c:v", "copy"] if k == "video" else [])
        new_dur = dur
    elif op == "fade":
        f = min(3.0, dur / 4) if dur else 2.0
        args += ["-af", f"afade=t=in:d={f},afade=t=out:st={max(0, dur - f)}:d={f}"] + (["-c:v", "copy"] if k == "video" else [])
        new_dur = dur
    else:  # extract_audio
        if k != "video" or not info.get("audio"):
            raise MediaError("Extract audio needs a video with sound")
        args += ["-vn", "-b:a", "192k"]
        ext, new_dur = "mp3", dur
    dst = _dest(p, f"-{op.replace('_', '-')}", ext, out_dir)
    return _run_ffmpeg(args, dst, new_dur, heavy=k == "video" and op != "trim" or new_dur > INLINE_SECONDS)


def thumbnail(path: str) -> Path:
    """Small JPEG preview (images; first second of videos), cached by path + modification time."""
    import hashlib
    p = _file(path)
    k = kind_of(p)
    if k not in ("image", "video") or p.suffix.lower() == ".svg":
        raise MediaError("No thumbnail for this file")
    key = hashlib.sha1(f"{p}:{p.stat().st_mtime}".encode()).hexdigest()
    d = _out_dir(".thumbs")
    out = d / f"{key}.jpg"
    if not out.exists():
        args = (["-ss", "1"] if k == "video" else []) + ["-i", str(p), "-frames:v", "1", "-vf", "scale=320:-2", "-q:v", "6"]
        r = subprocess.run(["nice", "-n", "10", "ffmpeg", "-nostdin", "-v", "error", "-y", *args, str(out)], capture_output=True, timeout=30)
        if r.returncode or not out.exists():
            if k == "video":                      # shorter than a second
                subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(p), "-frames:v", "1", "-vf", "scale=320:-2", str(out)],
                               capture_output=True, timeout=30)
            if not out.exists():
                raise MediaError("Couldn't make a thumbnail")
        thumbs = sorted(d.iterdir(), key=lambda x: x.stat().st_mtime)
        for old in thumbs[:-3000]:               # keep the cache bounded
            old.unlink(missing_ok=True)
    return out
