"""AnythingLLM – document intelligence (import, index, semantic search, answers with sources).

Local install (no sudo): official container image ``docker.io/mintplexlabs/anythingllm`` run with rootless
Podman as user unit ``jarvis-mod-anythingllm.service``, published on 127.0.0.1:3001 only, protected by a random
password (stored encrypted). LLM: OpenAI (the JARVIS key, passed through a 0600 env file, never on the command
line); embeddings: AnythingLLM's built-in local embedder; vector DB: built-in LanceDB.
Or connect an existing AnythingLLM with URL + API key (Settings → Developer API).
"""
from __future__ import annotations

import os
import secrets as pysecrets
import shutil
import subprocess
import time
from pathlib import Path

import httpx

from modules.base import MODULES_DIR, Field, Module, ModuleError, run_logged, write_unit
from modules.manager import manager

HOME = MODULES_DIR / "anythingllm"
IMAGE = "docker.io/mintplexlabs/anythingllm:latest"
CONTAINER = "jarvis-anythingllm"
LOCAL_URL = "http://127.0.0.1:3001"
ENV_FILE = HOME / "anythingllm.env"


class AnythingLLM(Module):
    id = "anythingllm"
    name = "AnythingLLM"
    description = "Document intelligence: import and index documents, semantic search, and answers grounded in your files with sources."
    homepage = "https://anythingllm.com/"
    kind = "hybrid"
    service_unit = "jarvis-mod-anythingllm.service"
    heavy_mb = 1500
    memory_max = "3G"
    agent = "documents"
    requirements = "Rootless Podman (present). Image ≈ 1.5 GB, ~400 MB RAM. Uses the OpenAI key for answers; embeddings run locally."
    fields = [
        Field("url", "AnythingLLM URL", default=LOCAL_URL, kind="url"),
        Field("api_key", "AnythingLLM API key", secret=True, help="Settings → Developer API. Created automatically for a local install."),
        Field("workspace", "Default workspace", default="jarvis", help="Workspace slug used when none is given."),
        Field("chat_model", "Answer model (OpenAI)", default="gpt-4.1-mini"),
    ]

    def url(self):
        return str(self.cfg("url")).rstrip("/")

    def local(self):
        return self.url() == LOCAL_URL

    def api(self, method, path, timeout=120, **kw):
        r = httpx.request(method, f"{self.url()}/api/v1/{path.lstrip('/')}", timeout=timeout,
                          headers={"Authorization": f"Bearer {self.cfg('api_key')}", "Accept": "application/json"}, **kw)
        if r.status_code in (401, 403):
            raise ModuleError(f"AnythingLLM rejected the API key ({r.status_code})")
        if r.status_code >= 400:
            raise ModuleError(f"AnythingLLM {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else None

    def check_installed(self):
        if not self.local():
            return True, "external instance"
        if not shutil.which("podman"):
            return False, "podman not installed"
        marker = HOME / "image.installed"
        if marker.exists():   # podman is slow on this system; the marker is written after a verified pull
            return True, f"image {IMAGE} (pulled {marker.read_text().strip()})"
        p = subprocess.run(["podman", "image", "exists", IMAGE], capture_output=True, timeout=90)
        if p.returncode == 0:
            marker.write_text(time.strftime("%Y-%m-%d"))
            return True, f"image {IMAGE}"
        return False, "AnythingLLM image not pulled"

    def check_running(self):
        return super().check_running() if self.local() else (None, "external instance")

    def check_connection(self):
        self.api("GET", "auth")
        ws = self.api("GET", "workspaces").get("workspaces", [])
        return True, f"API authenticated – {len(ws)} workspace(s)"

    def version(self):
        try:
            return httpx.get(f"{self.url()}/api/ping", timeout=3).ok and (HOME / "image.installed").exists() and \
                "latest (" + (HOME / "image.installed").read_text().strip() + ")" or None
        except Exception:
            return None

    # ------------------------------------------------------------- operations
    def ensure_workspace(self, slug: str | None = None) -> str:
        slug = (slug or self.cfg("workspace") or "jarvis").lower()
        ws = self.api("GET", "workspaces").get("workspaces", [])
        hit = next((w for w in ws if w["slug"] == slug or w["name"].lower() == slug), None)
        if hit:
            return hit["slug"]
        return self.api("POST", "workspace/new", json={"name": slug, "openAiTemp": 0.2, "chatMode": "query"})["workspace"]["slug"]

    def upload(self, path: str, workspace: str | None = None) -> dict:
        from core.computer_control.files import resolve
        p = resolve(path)       # confined to the folders JARVIS may manage
        if not p.is_file():
            raise ModuleError(f"{p} is not a file")
        if p.stat().st_size > 50 * 2**20:
            raise ModuleError("File larger than 50 MB")
        slug = self.ensure_workspace(workspace)
        with open(p, "rb") as fh:
            d = self.api("POST", "document/upload", files={"file": (p.name, fh)}, timeout=600)
        if not d.get("success"):
            raise ModuleError(f"upload failed: {d.get('error')}")
        locs = [doc["location"] for doc in d.get("documents", [])]
        self.api("POST", f"workspace/{slug}/update-embeddings", json={"adds": locs, "deletes": []}, timeout=900)
        return {"file": str(p), "workspace": slug, "documents": locs,
                "words": sum(doc.get("wordCount", 0) for doc in d.get("documents", []))}

    def ask(self, question: str, workspace: str | None = None) -> dict:
        slug = self.ensure_workspace(workspace)
        d = self.api("POST", f"workspace/{slug}/chat", json={"message": question, "mode": "query"}, timeout=300)
        if d.get("error"):
            raise ModuleError(str(d["error"]))
        return {"answer": d.get("textResponse"), "workspace": slug,
                "sources": [{"title": s.get("title"), "score": s.get("score"), "excerpt": (s.get("text") or "")[:300]}
                            for s in d.get("sources", [])]}

    def search(self, query: str, workspace: str | None = None, top: int = 5) -> list[dict]:
        slug = self.ensure_workspace(workspace)
        d = self.api("POST", f"workspace/{slug}/vector-search", json={"query": query, "topN": top, "scoreThreshold": 0.1})
        return [{"title": (r.get("metadata") or {}).get("title"), "score": r.get("score"), "text": (r.get("text") or "")[:800]}
                for r in d.get("results", [])]

    def documents(self, workspace: str | None = None) -> list[dict]:
        slug = self.ensure_workspace(workspace)
        w = self.api("GET", f"workspace/{slug}")["workspace"]
        w = w[0] if isinstance(w, list) else w
        return [{"name": d.get("filename"), "path": d.get("docpath"), "added": d.get("createdAt")} for d in w.get("documents", [])]

    # ------------------------------------------------------------- lifecycle
    def install_plan(self):
        return {"supported": True, "needs_sudo": False, "download_mb": 1500,
                "steps": [f"podman pull {IMAGE}", f"Storage in {HOME}/storage; env file (0600) with the OpenAI key",
                          f"User service {self.service_unit}: container published on 127.0.0.1:3001 only",
                          "Set a random password (stored encrypted) and create an API key"],
                "notes": "Or connect an existing AnythingLLM: set URL and API key."}

    def _env(self):
        from core import config
        from security.secrets import secret_store
        pw = secret_store.get(f"module.{self.id}.owner_password") or pysecrets.token_urlsafe(18)
        secret_store.set(f"module.{self.id}.owner_password", pw)
        jwt = secret_store.get(f"module.{self.id}.jwt") or pysecrets.token_urlsafe(32)
        secret_store.set(f"module.{self.id}.jwt", jwt)
        HOME.mkdir(parents=True, exist_ok=True)
        lines = {"STORAGE_DIR": "/app/server/storage", "SERVER_PORT": "3001", "AUTH_TOKEN": pw, "JWT_SECRET": jwt,
                 "DISABLE_TELEMETRY": "true", "LLM_PROVIDER": "openai", "OPEN_AI_KEY": config.get("openai_api_key") or "",
                 "OPEN_MODEL_PREF": self.cfg("chat_model"), "EMBEDDING_ENGINE": "native", "VECTOR_DB": "lancedb",
                 "WHISPER_PROVIDER": "local", "TTS_PROVIDER": "native"}
        fd = os.open(ENV_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write("".join(f"{k}={v}\n" for k, v in lines.items()))
        return pw

    def install(self, progress):
        HOME.mkdir(parents=True, exist_ok=True)
        run_logged(["podman", "pull", IMAGE], progress, timeout=7200)
        (HOME / "image.installed").write_text(time.strftime("%Y-%m-%d"))
        (HOME / "storage").mkdir(parents=True, exist_ok=True)
        pw = self._env()
        write_unit(self.service_unit, "AnythingLLM document intelligence (managed by JARVIS, rootless podman)",
                   f"/usr/bin/podman run --rm --replace --name {CONTAINER} -p 127.0.0.1:3001:3001 "
                   f"--userns=keep-id:uid=1000,gid=1000 --env-file {ENV_FILE} -v {HOME}/storage:/app/server/storage:Z {IMAGE}",
                   extra=f"ExecStop=/usr/bin/podman stop -t 10 {CONTAINER}\nTimeoutStartSec=300", memory_max=self.memory_max)
        run_logged(["systemctl", "--user", "enable", "--now", self.service_unit], progress)
        self.set_cfg({"url": LOCAL_URL})
        self._wait(progress)
        if not self.cfg("api_key"):
            self._create_key(pw, progress)
        self.ensure_workspace()
        return {"installed": IMAGE}

    def update(self, progress):
        run_logged(["podman", "pull", IMAGE], progress, timeout=7200)
        self._env()
        self.restart()
        self._wait(progress)
        return {"updated": IMAGE}

    def _wait(self, progress, secs=600):
        t0 = time.time()
        while time.time() - t0 < secs:
            try:
                if httpx.get(f"{LOCAL_URL}/api/ping", timeout=3).status_code == 200:
                    progress(f"AnythingLLM is up after {int(time.time() - t0)}s")
                    return
            except Exception:
                pass
            time.sleep(3)
        raise ModuleError("AnythingLLM did not start – journalctl --user -u " + self.service_unit)

    def _create_key(self, pw, progress):
        tok = httpx.post(f"{LOCAL_URL}/api/request-token", json={"password": pw}, timeout=30).json()
        if not tok.get("valid"):
            raise ModuleError(f"login failed: {tok.get('message')}")
        r = httpx.post(f"{LOCAL_URL}/api/system/generate-api-key", headers={"Authorization": f"Bearer {tok['token']}"}, timeout=30)
        r.raise_for_status()
        key = (r.json().get("apiKey") or {}).get("secret")
        if not key:
            raise ModuleError(f"no API key returned: {r.text[:200]}")
        self.set_cfg({"api_key": key})
        progress("Password set (stored encrypted) and API key created")

    def instructions(self):
        return (f"Install runs AnythingLLM in rootless Podman on {LOCAL_URL} (loopback only). Web UI password: Reveal owner "
                "password (desktop). Ask JARVIS to 'index ~/Documents/report.pdf' or 'what do my documents say about …'.")

    def selftest(self):
        probe = Path(__import__("core.config", fromlist=["settings"]).settings.data_dir) / "modules" / "anythingllm-selftest.txt"
        token = "zebra-" + pysecrets.token_hex(3)
        probe.write_text(f"JARVIS integration self-test document.\nThe secret project codename is {token}.\n")
        up = self.upload(str(probe), "jarvis-selftest")
        hits = self.search("secret project codename", "jarvis-selftest", 3)
        found = any(token in h["text"] for h in hits)
        return {"ok": found, "detail": f"indexed {up['documents']} – vector search {'found' if found else 'did NOT find'} {token}"}


mod = manager.register(AnythingLLM())


@manager.tool("anythingllm", "docs_index_file", "Import and index a document (PDF, DOCX, TXT, MD, code…) into AnythingLLM so it can be searched and asked about.",
              {"properties": {"path": {"type": "string"}, "workspace": {"type": "string"}}, "required": ["path"]}, risk="moderate")
def docs_index_file(a):
    return mod.upload(a["path"], a.get("workspace"))


@manager.tool("anythingllm", "docs_ask", "Answer a question using the indexed documents (returns the answer and its sources).",
              {"properties": {"question": {"type": "string"}, "workspace": {"type": "string"}}, "required": ["question"]})
def docs_ask(a):
    return mod.ask(a["question"], a.get("workspace"))


@manager.tool("anythingllm", "docs_search", "Semantic search over indexed documents; returns the most relevant passages.",
              {"properties": {"query": {"type": "string"}, "workspace": {"type": "string"}, "top": {"type": "integer"}}, "required": ["query"]})
def docs_search(a):
    return mod.search(a["query"], a.get("workspace"), int(a.get("top", 5)))


@manager.tool("anythingllm", "docs_list", "List AnythingLLM workspaces, or the documents indexed in one workspace.",
              {"properties": {"workspace": {"type": "string"}}})
def docs_list(a):
    if a.get("workspace"):
        return mod.documents(a["workspace"])
    return [{"slug": w["slug"], "name": w["name"]} for w in mod.api("GET", "workspaces").get("workspaces", [])]
