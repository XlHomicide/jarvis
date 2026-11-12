"""Audio capture/playback via system tools, device discovery, VAD and mic diagnostics.

Capture uses ``parec`` (PulseAudio/PipeWire-pulse), ``pw-record`` (PipeWire)
or ``arecord`` (ALSA) streaming raw 16 kHz mono S16LE PCM — no Python audio
libraries required, which keeps the install small and works on Kali XFCE.
"""

from __future__ import annotations

import array
import io
import json
import math
import os
import re
import shutil
import subprocess
import time
import wave
from pathlib import Path
from typing import Any, Iterator

RATE = 16000
FRAME_MS = 30
FRAME_SAMPLES = RATE * FRAME_MS // 1000  # 480
FRAME_BYTES = FRAME_SAMPLES * 2


def capture_backends() -> list[str]:
    return [b for b in ("parec", "pw-record", "arecord") if shutil.which(b)]


def capture_command(backend: str = "auto", device: str = "") -> list[str]:
    if backend == "auto":
        avail = capture_backends()
        if not avail:
            raise RuntimeError("No audio capture tool found. Install pulseaudio-utils (parec), pipewire-bin (pw-record) or alsa-utils (arecord).")
        backend = avail[0]
    if backend == "parec":
        cmd = ["parec", "--format=s16le", f"--rate={RATE}", "--channels=1", "--latency-msec=30", "--raw"]
        if device:
            cmd.append(f"--device={device}")
        return cmd
    if backend == "pw-record":
        cmd = ["pw-record", "--format=s16", f"--rate={RATE}", "--channels=1"]
        if device:
            cmd += ["--target", device]
        return cmd + ["-"]
    if backend == "arecord":
        cmd = ["arecord", "-q", "-f", "S16_LE", "-r", str(RATE), "-c", "1", "-t", "raw"]
        if device:
            cmd += ["-D", device]
        return cmd
    raise ValueError(f"unknown capture backend {backend}")


def playback_command(path: str, backend: str = "auto") -> list[str]:
    order = ["paplay", "pw-play", "aplay", "ffplay", "mpv"] if backend == "auto" else [backend]
    is_mp3 = path.endswith(".mp3")
    for b in order:
        if not shutil.which(b):
            continue
        if is_mp3 and b in ("paplay", "pw-play", "aplay"):
            continue
        if b == "ffplay":
            return ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", path]
        if b == "mpv":
            return ["mpv", "--no-video", "--really-quiet", path]
        if b == "aplay":
            return ["aplay", "-q", path]
        return [b, path]
    raise RuntimeError("No audio player found (install pulseaudio-utils for paplay, or alsa-utils for aplay).")


def rms(frame: bytes) -> float:
    if not frame:
        return 0.0
    a = array.array("h")
    a.frombytes(frame[: len(frame) - (len(frame) % 2)])
    if not a:
        return 0.0
    s = 0
    for v in a:
        s += v * v
    return math.sqrt(s / len(a))


def dbfs(value: float) -> float:
    return round(20 * math.log10(max(value, 1.0) / 32768.0), 1)


def pcm_to_wav(pcm: bytes, rate: int = RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def wav_frames(path: str) -> Iterator[bytes]:
    """Yield 30 ms frames from a 16 kHz mono 16-bit WAV (used by tests / file transcription)."""
    with wave.open(path, "rb") as w:
        if w.getframerate() != RATE or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValueError("expected 16 kHz mono 16-bit WAV")
        while True:
            data = w.readframes(FRAME_SAMPLES)
            if not data:
                break
            if len(data) < FRAME_BYTES:
                data += b"\x00" * (FRAME_BYTES - len(data))
            yield data


class EnergyVAD:
    """Adaptive energy-based voice activity detector."""

    def __init__(self, sensitivity: float = 0.5):
        self.sensitivity = sensitivity
        self.noise = 120.0
        self.min_threshold = 260.0

    def threshold(self) -> float:
        factor = 1.6 + (1.0 - self.sensitivity) * 3.0
        floor = self.min_threshold * (1.6 - self.sensitivity)
        return max(self.noise * factor, floor)

    def is_speech(self, level: float) -> bool:
        speech = level > self.threshold()
        if not speech:
            self.noise = 0.96 * self.noise + 0.04 * max(level, 20.0)
        return speech


def list_input_devices() -> dict[str, Any]:
    out: dict[str, Any] = {"backends": capture_backends(), "devices": [], "default": None, "server": None}
    env = dict(os.environ)
    if shutil.which("pactl"):
        try:
            info = subprocess.run(["pactl", "info"], capture_output=True, text=True, timeout=5, env=env)
            if info.returncode == 0:
                m = re.search(r"Server Name:\s*(.+)", info.stdout)
                d = re.search(r"Default Source:\s*(.+)", info.stdout)
                out["server"] = m.group(1).strip() if m else "pulse"
                out["default"] = d.group(1).strip() if d else None
            else:
                out["server_error"] = (info.stderr or info.stdout).strip()[:200]
            r = subprocess.run(["pactl", "-f", "json", "list", "sources"], capture_output=True, text=True, timeout=5, env=env)
            if r.returncode == 0 and r.stdout.strip().startswith("["):
                for s in json.loads(r.stdout):
                    name = s.get("name", "")
                    if name.endswith(".monitor"):
                        continue
                    out["devices"].append({"id": name, "name": s.get("description") or name, "backend": "parec",
                                           "muted": s.get("mute"), "state": s.get("state")})
            else:
                r = subprocess.run(["pactl", "list", "short", "sources"], capture_output=True, text=True, timeout=5, env=env)
                for line in r.stdout.splitlines():
                    parts = line.split("\t")
                    if len(parts) >= 2 and not parts[1].endswith(".monitor"):
                        out["devices"].append({"id": parts[1], "name": parts[1], "backend": "parec",
                                               "state": parts[-1] if len(parts) > 4 else None})
        except (OSError, subprocess.TimeoutExpired, ValueError):
            pass
    if not out["devices"] and shutil.which("arecord"):
        try:
            r = subprocess.run(["arecord", "-l"], capture_output=True, text=True, timeout=5)
            for m in re.finditer(r"card (\d+): ([^\[]+)\[([^\]]+)\], device (\d+): ([^\[]+)\[([^\]]+)\]", r.stdout):
                out["devices"].append({"id": f"plughw:{m.group(1)},{m.group(4)}", "name": f"{m.group(3)} — {m.group(6)}",
                                       "backend": "arecord"})
        except (OSError, subprocess.TimeoutExpired):
            pass
    return out


def diagnostics() -> dict[str, Any]:
    d: dict[str, Any] = {"capture_backends": capture_backends(),
                         "players": [p for p in ("paplay", "pw-play", "aplay", "ffplay", "mpv") if shutil.which(p)]}
    try:
        d["alsa_cards"] = Path("/proc/asound/cards").read_text().strip().splitlines()[:10]
    except OSError:
        d["alsa_cards"] = []
    import grp

    try:
        d["user_groups"] = [g.gr_name for g in grp.getgrall() if os.environ.get("USER", "") in g.gr_mem]
    except Exception:
        d["user_groups"] = []
    hints = []
    devs = list_input_devices()
    d["devices"] = devs
    if not d["capture_backends"]:
        hints.append("Install audio tools: sudo apt install pulseaudio-utils alsa-utils")
    if devs.get("server_error"):
        hints.append("PulseAudio/PipeWire is not reachable — is the sound server running in your session? (systemctl --user status pipewire-pulse)")
    if not d["alsa_cards"]:
        hints.append("No ALSA sound cards found — check that the microphone is connected / enabled in BIOS.")
    if shutil.which("pactl"):
        try:
            r = subprocess.run(["pactl", "get-source-mute", "@DEFAULT_SOURCE@"], capture_output=True, text=True, timeout=5)
            if "yes" in r.stdout.lower():
                d["default_muted"] = True
                hints.append("The default microphone is MUTED: pactl set-source-mute @DEFAULT_SOURCE@ 0 (or unmute in pavucontrol).")
            r = subprocess.run(["pactl", "get-source-volume", "@DEFAULT_SOURCE@"], capture_output=True, text=True, timeout=5)
            m = re.search(r"(\d+)%", r.stdout)
            if m:
                d["default_volume_percent"] = int(m.group(1))
                if int(m.group(1)) < 30:
                    hints.append(f"Microphone volume is low ({m.group(1)}%): raise it in pavucontrol → Input Devices.")
        except (OSError, subprocess.TimeoutExpired):
            pass
    d["hints"] = hints
    return d


def record_seconds(seconds: float, backend: str = "auto", device: str = "", env: dict[str, str] | None = None) -> bytes:
    cmd = capture_command(backend, device)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                            env=env or dict(os.environ))
    need = int(RATE * 2 * seconds)
    data = bytearray()
    deadline = time.time() + seconds + 3
    try:
        while len(data) < need and time.time() < deadline:
            chunk = proc.stdout.read(min(4096, need - len(data)))  # type: ignore[union-attr]
            if not chunk:
                break
            data += chunk
    finally:
        proc.terminate()
        try:
            _, err = proc.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            err = b""
    if not data:
        raise RuntimeError(f"capture produced no audio ({' '.join(cmd[:1])}): {err.decode(errors='replace')[:300]}")
    return bytes(data)


def analyse_recording(pcm: bytes) -> dict[str, Any]:
    levels = [rms(pcm[i:i + FRAME_BYTES]) for i in range(0, len(pcm) - FRAME_BYTES + 1, FRAME_BYTES)]
    if not levels:
        return {"ok": False, "verdict": "no audio captured"}
    peak = max(levels)
    avg = sum(levels) / len(levels)
    quiet = sorted(levels)[: max(1, len(levels) // 5)]
    noise = sum(quiet) / len(quiet)
    verdict = "ok"
    if peak < 60:
        verdict = "silent — the microphone appears muted, disconnected or the wrong device is selected"
    elif peak < 400:
        verdict = "very quiet — raise the input volume or move closer"
    elif peak > 32000:
        verdict = "clipping — lower the input volume"
    return {"ok": verdict == "ok", "verdict": verdict, "peak_dbfs": dbfs(peak), "average_dbfs": dbfs(avg),
            "noise_floor_dbfs": dbfs(noise), "seconds": round(len(pcm) / (RATE * 2), 2)}
