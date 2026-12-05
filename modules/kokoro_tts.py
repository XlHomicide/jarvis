"""Kokoro – local (offline) text-to-speech with the open-weight Kokoro-82M model (Apache-2.0), official library.

Install (no sudo): the official ``kokoro`` package requires Python < 3.13/3.14 and this system runs 3.14, so the
module gets its own Python 3.12 from ``uv`` (installed into the module directory, not system-wide), a venv with
CPU-only PyTorch + ``kokoro`` + ``soundfile``, the spaCy English model used by misaki (Kokoro's G2P), and the model
weights + British voices from Hugging Face (hexgrad/Kokoro-82M). ``espeak-ng`` (out-of-dictionary fallback) is
already a system package. Runs as user unit ``jarvis-mod-kokoro.service`` on 127.0.0.1:8782: one shared model,
loaded on first use, released when idle, memory-capped.

Voice integration: Kokoro is JARVIS's only text-to-speech engine. ``voice.fish_audio.synthesize`` (the single path
every spoken reply, briefing, reminder, agent announcement and call uses) always generates speech here, with the
one voice chosen in Settings (default bm_george, British male). There is no fallback engine.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import httpx

from modules.base import (MODULES_DIR, WORKERS, Field, Module, ModuleError, module_python, pkg_version, run_logged,
                          write_unit)
from modules.manager import manager

HOME = MODULES_DIR / "kokoro"
REPO = "hexgrad/Kokoro-82M"
UV = HOME / "uv-venv" / "bin" / "uv"
VOICES_FILE = HOME / "voices.json"
LANGS = {"a": "American English", "b": "British English", "e": "Spanish", "f": "French", "h": "Hindi", "i": "Italian",
         "j": "Japanese", "p": "Brazilian Portuguese", "z": "Mandarin Chinese"}
# voices whose language front-end is installed (misaki[en]); others need extra packages (ja/zh) – not installed
SUPPORTED_LANGS = {"a", "b", "e", "f", "h", "i", "p"}


def _env() -> dict:
    return {"UV_PYTHON_INSTALL_DIR": str(HOME / "python"), "UV_CACHE_DIR": str(HOME / "uv-cache"),
            "HF_HOME": str(HOME / "hf"), "HF_HUB_DISABLE_TELEMETRY": "1",
            # slow USB system disk: extraction can stall for many seconds; few parallel downloads, long timeout
            "UV_HTTP_TIMEOUT": "300", "UV_CONCURRENT_DOWNLOADS": "2", "HF_HUB_DOWNLOAD_TIMEOUT": "120"}


def speakable(text: str) -> str:
    """The reply text as it should be *spoken*: same words as displayed, minus Markdown syntax.
    (misaki treats [word](/phonemes/) as a pronunciation override, so links must not reach it raw.)"""
    t = re.sub(r"```.*?```", " (code omitted) ", text, flags=re.S)
    t = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"^\s{0,3}#{1,6}\s*", "", t, flags=re.M)
    t = re.sub(r"^\s*[-*+]\s+", "", t, flags=re.M)
    t = re.sub(r"(\*\*|\*|~~)(?=\S)(.+?)(?<=\S)\1", r"\2", t)
    t = re.sub(r"(?<!\w)(__|_)(?=\S)(.+?)(?<=\S)\1(?!\w)", r"\2", t)   # _emphasis_, not snake_case
    t = re.sub(r"https?://\S+", "link", t)
    return re.sub(r"[ \t]+", " ", t).strip()


ONNX_DIR = HOME / "onnx"
ONNX_FILES = {  # official kokoro-onnx v1.0 export (MIT): file -> exact size in bytes (checked after download)
    "kokoro-v1.0.int8.onnx": 92361271,
    "voices-v1.0.bin": 28214398,
}
ONNX_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
KOKORO_ONNX_PKG = "kokoro-onnx==0.6.1"
KOKORO_THREADS = 2   # benchmarked on this i7-7600U (2 cores + HT): RTF 0.81 at 2 threads vs 0.89 at 3 or 4

SPACY_MODEL = ("en_core_web_sm @ https://github.com/explosion/spacy-models/releases/download/"
               "en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl")


def _has(py: str, module: str) -> bool:
    """Is ``module`` installed in the venv at ``py``? (find_spec only: nothing is imported)"""
    import subprocess
    try:
        return subprocess.run([py, "-I", "-c", f"import importlib.util,sys;sys.exit(0 if importlib.util.find_spec({module!r}) else 1)"],
                              capture_output=True, timeout=300).returncode == 0
    except Exception:
        return False


_http = httpx.Client(timeout=600)   # keep-alive connection to the local Kokoro service

class Kokoro(Module):
    id = "kokoro"
    name = "Kokoro"
    description = "Local, offline text-to-speech (Kokoro-82M): natural British and American voices without a cloud service."
    homepage = "https://github.com/hexgrad/kokoro"
    kind = "local-service"
    service_unit = "jarvis-mod-kokoro.service"
    heavy_mb = 1200
    memory_max = "2500M"
    agent = "speech"
    update_source = ("pypi", "kokoro")
    requirements = ("Own Python 3.12 (uv) + CPU PyTorch + kokoro (~1.3 GB on disk); model 327 MB; "
                    "~0.6–0.9 GB RAM while loaded, released when idle. espeak-ng (present).")
    fields = [
        Field("voice", "Voice", default="bm_george", kind="select",
              help="British voices start with bf_ (female) / bm_ (male)."),
        Field("port", "Local port", default=8782, kind="number"),
        Field("idle_minutes", "Release model after idle (minutes)", default=30, kind="number"),
        Field("runtime", "Runtime", default="onnx", kind="select", options=["onnx", "torch"],
              help="onnx: official int8 ONNX export – about 1 GB RAM instead of 2.3 GB, loads in under a second, a little "
                   "faster. torch: the official PyTorch pipeline. Same model, same voices, same pronunciation."),
    ]

    def url(self):
        return f"http://127.0.0.1:{int(self.cfg('port'))}"

    # ------------------------------------------------------------- status
    def check_installed(self):
        v = pkg_version(module_python(self.id), "kokoro")
        if not v:
            return False, "Kokoro not installed"
        if not self.voices():
            return False, "voice list missing – reinstall"
        return True, f"kokoro {v}, torch {pkg_version(module_python(self.id), 'torch')}, Python 3.12 (uv)"

    def version(self):
        return pkg_version(module_python(self.id), "kokoro")

    def check_configured(self):
        v = self.cfg("voice")
        known = {x["id"] for x in self.voices()}
        if known and v not in known:
            return False, f"unknown voice '{v}'"
        return True, f"voice {v}"

    def check_connection(self):
        j = httpx.get(f"{self.url()}/health", timeout=5).json()
        return True, (f"Kokoro service ready ({'model loaded' if j['loaded'] else 'model loads on first use'}, "
                      f"{j.get('runtime', 'torch')} runtime), voice {self.cfg('voice')}")

    # ------------------------------------------------------------- voices
    def voices(self) -> list[dict]:
        """Official voice list (from the model repo + its VOICES.md grades), saved at install time."""
        try:
            return json.loads(VOICES_FILE.read_text())
        except (OSError, ValueError):
            return []

    def public_config(self):
        out = super().public_config()
        for f in out:
            if f["key"] == "voice":
                f["options"] = [v["id"] for v in self.voices() if v["supported"]]
        return out

    # ------------------------------------------------------------- synthesis
    def synthesize(self, text: str, out: Path, voice: str | None = None, speed: float = 1.0, fmt: str = "mp3") -> dict:
        t0 = time.time()
        voice = voice or self.cfg("voice")
        data = self.synthesize_bytes(text, voice=voice, speed=speed, fmt=fmt)
        tmp = out.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.rename(out)
        return {"seconds": round(time.time() - t0, 2), "bytes": len(data), "voice": voice}

    def warm(self) -> None:
        """Ask the service to load the model now (in the background) so the first sentence is not held up by it."""
        try:
            httpx.post(f"{self.url()}/warm", json={"voice": self.cfg("voice")}, timeout=3)
        except Exception:
            pass

    def synthesize_bytes(self, text: str, voice: str | None = None, speed: float = 1.0, fmt: str = "mp3") -> bytes:
        """Audio for ``text`` in memory (no disk write: used for streamed reply segments)."""
        voice = voice or self.cfg("voice")
        known = {v["id"]: v for v in self.voices()}
        if voice not in known:
            raise ModuleError(f"Unknown Kokoro voice '{voice}'")
        if not known[voice]["supported"]:
            raise ModuleError(f"{voice} ({known[voice]['language']}) needs a language pack that is not installed")
        text = speakable(text)
        if not text:
            raise ModuleError("Nothing to say")
        r = _http.post(f"{self.url()}/synthesize", json={"text": text, "voice": voice, "speed": speed, "fmt": fmt}, timeout=600)
        if r.status_code != 200:
            try:
                err = r.json().get("error")
            except ValueError:
                err = r.text[:300]
            raise ModuleError(f"Kokoro failed: {err}")
        return r.content

    # ------------------------------------------------------------- lifecycle
    def install_plan(self):
        return {"supported": True, "needs_sudo": False, "download_mb": 1220,
                "steps": [f"uv (in {HOME}/uv-venv) → Python 3.12 in {HOME}/python (kokoro does not support Python 3.14)",
                          "Virtualenv with CPU-only PyTorch + kokoro + soundfile + spaCy en_core_web_sm",
                          f"Download Kokoro-82M weights (327 MB) and the 8 British voices from {REPO}",
                          "Official int8 ONNX export (88 MB) + voice pack (27 MB) and kokoro-onnx – the default runtime",
                          f"User service {self.service_unit} on 127.0.0.1:{self.cfg('port')} (memory cap {self.memory_max})"],
                "notes": "Kokoro is JARVIS's only voice engine; choose the voice in Settings → Voice."}

    def install(self, progress):
        import sys
        HOME.mkdir(parents=True, exist_ok=True)
        env = _env()
        if not UV.exists():
            run_logged([sys.executable, "-m", "venv", str(UV.parent.parent)], progress)
            run_logged([str(UV.parent / "python"), "-m", "pip", "install", "-q", "uv"], progress, timeout=1200)
        run_logged([str(UV), "python", "install", "3.12"], progress, env=env, timeout=1800)
        venv = HOME / "venv"
        if not module_python(self.id).exists():
            run_logged([str(UV), "venv", "--seed", "--python", "3.12", str(venv)], progress, env=env, timeout=600)
        py = str(module_python(self.id))
        # each step is skipped when its result is already there, so a retry resumes instead of starting over
        if not _has(py, "torch"):
            run_logged([str(UV), "pip", "install", "--python", py, "torch", "--index-url", "https://download.pytorch.org/whl/cpu"],
                       progress, env=env, timeout=5400)
        if not (_has(py, "kokoro") and _has(py, "soundfile")):
            run_logged([str(UV), "pip", "install", "--python", py, "kokoro>=0.9.4", "soundfile"], progress, env=env, timeout=5400)
        if not _has(py, "en_core_web_sm"):
            run_logged([str(UV), "pip", "install", "--python", py, SPACY_MODEL], progress, env=env, timeout=5400)
        else:
            progress("Python packages already installed – skipping to the model download.")
        self._fetch_assets(progress)
        self._fetch_onnx(progress)
        self._unit()
        run_logged(["systemctl", "--user", "enable", "--now", self.service_unit], progress)
        self._wait(progress)
        return {"installed": self.version(), "voices": len(self.voices())}

    def _fetch_assets(self, progress):
        """Model weights + British voices + the official voice list with VOICES.md grades."""
        code = r'''
import json, re, sys
from huggingface_hub import hf_hub_download, list_repo_files
repo = "hexgrad/Kokoro-82M"
files = list_repo_files(repo)
hf_hub_download(repo, "config.json"); hf_hub_download(repo, "kokoro-v1_0.pth")
md = open(hf_hub_download(repo, "VOICES.md")).read()
grades = {m.group(1): m.group(2).strip() for m in re.finditer(r"^\|\s*(\w+_\w+)\s*\|[^|]*\|[^|]*\|[^|]*\|\s*([^|]+?)\s*\|", md, re.M)}
voices = sorted(f[7:-3] for f in files if f.startswith("voices/") and f.endswith(".pt"))
for v in voices:
    if v.startswith(("bf_", "bm_")):
        hf_hub_download(repo, f"voices/{v}.pt")
print(json.dumps({"voices": voices, "grades": grades}))
'''
        out = run_logged([str(module_python(self.id)), "-I", "-c", code], progress, env=_env(), timeout=3600)
        data = json.loads(out.strip().splitlines()[-1])
        rows = []
        for v in data["voices"]:
            lang = v[0]
            rows.append({"id": v, "language": LANGS.get(lang, lang), "lang": lang,
                         "gender": "female" if v[1] == "f" else "male" if v[1] == "m" else "",
                         "grade": data["grades"].get(v), "supported": lang in SUPPORTED_LANGS,
                         "name": v.split("_", 1)[1].capitalize() if "_" in v else v})
        VOICES_FILE.write_text(json.dumps(rows, indent=1))
        progress(f"{len(rows)} official voices listed ({sum(r['lang'] == 'b' for r in rows)} British)")

    def update(self, progress):
        before = self.version()
        run_logged([str(UV), "pip", "install", "--python", str(module_python(self.id)), "--upgrade", "kokoro"],
                   progress, env=_env(), timeout=5400)
        self._fetch_assets(progress)
        self._fetch_onnx(progress)
        self._unit()
        self.restart()
        self._wait(progress)
        return {"from": before, "to": self.version()}

    def onnx_ready(self) -> bool:
        return all((ONNX_DIR / f).exists() and (ONNX_DIR / f).stat().st_size == n for f, n in ONNX_FILES.items()) \
            and _has(str(module_python(self.id)), "kokoro_onnx")

    def _fetch_onnx(self, progress):
        """The official int8 ONNX export + voice pack (size-checked) and the kokoro-onnx runtime package."""
        py = str(module_python(self.id))
        if not _has(py, "kokoro_onnx"):
            run_logged([str(UV), "pip", "install", "--python", py, KOKORO_ONNX_PKG], progress, env=_env(), timeout=3600)
        ONNX_DIR.mkdir(parents=True, exist_ok=True)
        for name, size in ONNX_FILES.items():
            dest = ONNX_DIR / name
            if dest.exists() and dest.stat().st_size == size:
                continue
            part = dest.with_suffix(dest.suffix + ".part")
            run_logged(["curl", "-sSfL", "--retry", "3", "-o", str(part), ONNX_URL + name], progress, timeout=3600)
            if part.stat().st_size != size:
                part.unlink(missing_ok=True)
                raise ModuleError(f"{name}: downloaded size does not match the official release – not used")
            part.rename(dest)
            progress(f"{name}: {size // 1_000_000} MB, size verified")

    def runtime(self) -> str:
        """The runtime the service actually uses: onnx only when its files are complete."""
        return "onnx" if self.cfg("runtime") == "onnx" and self.onnx_ready() else "torch"

    def _unit(self, threads: int | None = None):
        n = str(int(threads or self.cfg("threads") or KOKORO_THREADS))
        write_unit(self.service_unit, "Kokoro text-to-speech (managed by JARVIS)",
                   f"{module_python(self.id)} -I {WORKERS / 'kokoro_server.py'}", workdir=HOME,
                   env={**_env(), "KOKORO_PORT": str(int(self.cfg("port"))), "KOKORO_THREADS": n,
                        "KOKORO_IDLE": str(int(float(self.cfg("idle_minutes")) * 60)), "OMP_NUM_THREADS": n,
                        "HF_HUB_OFFLINE": "0", "KOKORO_RUNTIME": self.runtime(), "KOKORO_ONNX_DIR": str(ONNX_DIR)},
                   memory_max=self.memory_max,
                   interactive=True)   # the voice is waited on in real time: normal CPU/IO priority

    def set_cfg(self, values):
        super().set_cfg(values)
        if module_python(self.id).exists() and ({"port", "idle_minutes", "runtime"} & set(values)):
            self._unit()
            if os.system(f"systemctl --user is-active --quiet {self.service_unit}") == 0:
                self.restart()

    def _wait(self, progress):
        for _ in range(60):
            try:
                httpx.get(f"{self.url()}/health", timeout=2).raise_for_status()
                progress("Kokoro service is up")
                return
            except Exception:
                time.sleep(1)
        raise ModuleError("Kokoro service did not start – journalctl --user -u " + self.service_unit)

    def instructions(self):
        return ("Kokoro is JARVIS's only voice. Pick the voice (British: bf_/bm_) and preview it in Settings → Voice; "
                "if Kokoro stops, JARVIS reports the error instead of switching voice.")

    def selftest(self):
        """Synthesise a real sentence with the selected voice and check the audio is plausible."""
        from core.config import settings
        out = settings.audio_dir / f"kokoro-selftest-{int(time.time())}.mp3"
        res = self.synthesize("Good evening. All systems are operational.", out)
        size = out.stat().st_size
        ok = size > 8000
        out.unlink(missing_ok=True)
        return {"ok": ok, "detail": f"{res['voice']}: {size} bytes of MP3 in {res['seconds']}s"}


mod = manager.register(Kokoro())


@manager.tool("kokoro", "kokoro_list_voices", "List the Kokoro text-to-speech voices (language, gender, quality grade) and the active one.",
              {"properties": {"language": {"type": "string", "description": "e.g. British English"}}})
def kokoro_list_voices(a):
    vs = mod.voices()
    if a.get("language"):
        vs = [v for v in vs if a["language"].lower() in v["language"].lower()]
    return {"active": mod.cfg("voice"), "voices": vs}

# Deliberately no AI tool to change the voice: JARVIS keeps one consistent voice, changed only by the owner in Settings.
