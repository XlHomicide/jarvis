"""Ollama – optional local AI provider (OpenAI stays primary).

Install: official release tarball (SHA-256 verified against the GitHub release digest), extracted to
<data>/modules/ollama without GPU libraries this machine cannot use, run as the user unit
``jarvis-mod-ollama.service`` bound to 127.0.0.1 only. Ollama exposes an OpenAI-compatible API at /v1,
so JARVIS's existing engine (chat + tool calling) can use it unchanged when selected as provider.
"""
from __future__ import annotations

import hashlib
import time
import shutil
import subprocess

import httpx

from modules.base import MODULES_DIR, Field, Module, ModuleError, run_logged, write_unit
from modules.manager import manager

HOME = MODULES_DIR / "ollama"
BIN = HOME / "bin" / "ollama"


class Ollama(Module):
    id = "ollama"
    name = "Ollama"
    description = "Locally hosted AI models – optional offline provider for chat and tool calling (OpenAI remains primary)."
    homepage = "https://ollama.com/"
    kind = "local-service"
    service_unit = "jarvis-mod-ollama.service"
    heavy_mb = 5000
    memory_max = "7G"
    agent = "local_ai"
    update_source = ("github", "ollama/ollama")
    requirements = "~1.6 GB download (binary), + model size (qwen2.5:0.5b ≈ 400 MB). CPU inference; no GPU required."
    fields = [
        Field("url", "Ollama URL", default="http://127.0.0.1:11434", kind="url", help="Local Ollama API (kept on loopback)."),
        Field("model", "Default local model", default="qwen2.5:0.5b",
              help="Must support tool calling for use as JARVIS provider (e.g. qwen2.5, llama3.2)."),
    ]

    def url(self) -> str:
        return str(self.cfg("url")).rstrip("/")

    def check_installed(self):
        if BIN.exists():
            return True, f"binary at {BIN}"
        sys_bin = shutil.which("ollama")
        return (True, f"system install {sys_bin}") if sys_bin else (False, "Ollama not installed")

    def check_running(self):
        if BIN.exists():
            return super().check_running()
        try:
            httpx.get(f"{self.url()}/api/version", timeout=3).raise_for_status()
            return True, "external Ollama answering"
        except Exception as exc:
            return False, f"not answering: {exc}"

    def check_connection(self):
        r = httpx.get(f"{self.url()}/api/version", timeout=4)
        r.raise_for_status()
        models = self.models()
        want = self.cfg("model")
        have = any(m["name"] == want or m["name"].split(":")[0] == want for m in models)
        return True, f"Ollama {r.json().get('version')} – {len(models)} model(s)" + ("" if have else f"; default model '{want}' not pulled yet")

    def version(self):
        try:
            return httpx.get(f"{self.url()}/api/version", timeout=3).json().get("version")
        except Exception:
            return None

    def models(self) -> list[dict]:
        r = httpx.get(f"{self.url()}/api/tags", timeout=10)
        r.raise_for_status()
        return [{"name": m["name"], "size_mb": round(m.get("size", 0) / 2**20), "modified": m.get("modified_at"),
                 "family": (m.get("details") or {}).get("family"), "params": (m.get("details") or {}).get("parameter_size")}
                for m in r.json().get("models", [])]

    def pull(self, model: str, progress=lambda s: None) -> dict:
        last = ""
        with httpx.stream("POST", f"{self.url()}/api/pull", json={"model": model, "stream": True}, timeout=None) as r:
            r.raise_for_status()
            import json as _j
            for line in r.iter_lines():
                if not line:
                    continue
                d = _j.loads(line)
                if d.get("error"):
                    raise ModuleError(f"pull failed: {d['error']}")
                status = d.get("status", "")
                if d.get("total") and d.get("completed"):
                    status += f" {d['completed'] * 100 // d['total']}%"
                if status != last and (not status.endswith("%") or status.endswith("0%")):
                    progress(status)
                last = status
        return {"pulled": model}

    def generate(self, prompt: str, model: str | None = None, system: str | None = None) -> dict:
        r = httpx.post(f"{self.url()}/api/chat", timeout=300, json={
            "model": model or self.cfg("model"), "stream": False,
            "messages": ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        j = r.json()
        return {"model": j.get("model"), "reply": j["message"]["content"], "eval_count": j.get("eval_count"),
                "seconds": round((j.get("total_duration") or 0) / 1e9, 2)}

    # ------------------------------------------------------------- lifecycle
    def install_plan(self):
        return {"supported": True, "needs_sudo": False, "download_mb": 1600,
                "steps": ["Download official release (ollama-linux-amd64.tar.zst) from GitHub; verify SHA-256 digest",
                          f"Extract to {HOME} (CPU build; CUDA/ROCm libraries skipped)",
                          f"Create and start user service {self.service_unit} (127.0.0.1:11434)",
                          f"Pull default model {self.cfg('model')}"],
                "notes": "No sudo. Models are stored under the JARVIS data directory."}

    def install(self, progress):
        rel = httpx.get("https://api.github.com/repos/ollama/ollama/releases/latest", timeout=30).json()
        asset = next(a for a in rel["assets"] if a["name"] == "ollama-linux-amd64.tar.zst")
        digest = (asset.get("digest") or "").removeprefix("sha256:")
        if not digest:
            raise ModuleError("Release asset has no SHA-256 digest – refusing to install unverified binary")
        HOME.mkdir(parents=True, exist_ok=True)
        tarball = HOME / asset["name"]
        progress(f"Downloading Ollama {rel['tag_name']} ({asset['size'] // 2**20} MB)")
        h = hashlib.sha256()
        done, step, tries = 0, asset["size"] // 10, 0
        # A stalled connection must not hang the job forever: 60 s without data → reconnect and resume (Range).
        with open(tarball, "wb") as fh:
            while done < asset["size"]:
                try:
                    hdrs = {"Range": f"bytes={done}-"} if done else {}
                    with httpx.stream("GET", asset["browser_download_url"], headers=hdrs, follow_redirects=True,
                                      timeout=httpx.Timeout(30, read=60)) as r:
                        r.raise_for_status()
                        if done and r.status_code != 206:
                            raise ModuleError("Server ignored the resume request – restart the install")
                        for chunk in r.iter_bytes(1 << 20):
                            fh.write(chunk)
                            h.update(chunk)
                            done += len(chunk)
                            tries = 0
                            if done // step != (done - len(chunk)) // step:
                                progress(f"downloaded {done * 100 // asset['size']}%")
                except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                    tries += 1
                    if tries > 5:
                        raise ModuleError(f"Download kept failing at {done * 100 // asset['size']}%: {type(exc).__name__}") from None
                    progress(f"connection stalled at {done * 100 // asset['size']}% – resuming (try {tries}/5)")
                    time.sleep(5 * tries)
        if h.hexdigest() != digest:
            tarball.unlink(missing_ok=True)
            raise ModuleError(f"SHA-256 mismatch (got {h.hexdigest()[:16]}…, expected {digest[:16]}…) – aborted")
        progress("SHA-256 verified")
        run_logged(["tar", "--zstd", "-xf", str(tarball), "-C", str(HOME), "--exclude=lib/ollama/cuda_*",
                    "--exclude=lib/ollama/rocm*", "--exclude=lib/ollama/mlx*"], progress)
        tarball.unlink(missing_ok=True)
        self._write_unit()
        subprocess.run(["systemctl", "--user", "enable", "--now", self.service_unit], check=True, timeout=60)
        self._wait_up(progress)
        progress(f"Pulling model {self.cfg('model')}")
        self.pull(self.cfg("model"), progress)
        return {"installed": rel["tag_name"], "model": self.cfg("model")}

    def update(self, progress):
        res = self.install(progress)
        self.restart()
        return res

    def _write_unit(self):
        (HOME / "models").mkdir(parents=True, exist_ok=True)
        write_unit(self.service_unit, "Ollama local AI (managed by JARVIS)", f"{BIN} serve",
                   env={"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_MODELS": str(HOME / "models"),
                        "OLLAMA_KEEP_ALIVE": "5m", "HOME": str(HOME),
                        # one model in RAM at a time, one request at a time: this laptop has no GPU
                        "OLLAMA_MAX_LOADED_MODELS": "1", "OLLAMA_NUM_PARALLEL": "1"}, memory_max=self.memory_max)

    def _wait_up(self, progress):
        import time
        for _ in range(60):
            try:
                httpx.get(f"{self.url()}/api/version", timeout=2).raise_for_status()
                progress("Ollama service is up")
                return
            except Exception:
                time.sleep(1)
        raise ModuleError("Ollama service did not start – see journalctl --user -u jarvis-mod-ollama")

    def selftest(self):
        out = self.generate("Reply with exactly the word: ready")
        return {"ok": bool(out["reply"].strip()), "detail": f"{out['model']} answered {out['reply'][:60]!r} in {out['seconds']}s"}


mod = manager.register(Ollama())


@manager.tool("ollama", "ollama_list_models", "List AI models available locally in Ollama.")
def ollama_list_models(a):
    return mod.models()


@manager.tool("ollama", "ollama_ask", "Ask a locally hosted (offline) model via Ollama. Use when the owner asks for a local/offline/private model.",
              {"properties": {"prompt": {"type": "string"}, "model": {"type": "string"}}, "required": ["prompt"]})
def ollama_ask(a):
    return mod.generate(a["prompt"], a.get("model"))


@manager.tool("ollama", "ollama_pull_model", "Download a model into Ollama (e.g. 'llama3.2:1b').",
              {"properties": {"model": {"type": "string"}}, "required": ["model"]}, risk="moderate")
def ollama_pull_model(a):
    return mod.pull(a["model"])


@manager.tool("ollama", "ollama_delete_model", "Delete a local Ollama model.",
              {"properties": {"model": {"type": "string"}}, "required": ["model"]}, risk="dangerous")
def ollama_delete_model(a):
    r = httpx.request("DELETE", f"{mod.url()}/api/delete", json={"model": a["model"]}, timeout=30)
    r.raise_for_status()
    return {"deleted": a["model"]}
