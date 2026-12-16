"""Mem0 – long-term AI memory (extraction, deduplication/update, semantic retrieval).

Runs in-process (``mem0ai`` library in the JARVIS venv; no service). LLM + embeddings: OpenAI (default) or
the Ollama module (offline). Vector store: local Qdrant on disk under <data>/modules/mem0. Mem0 decides for
each new fact whether to ADD, UPDATE or ignore (duplicate), so memories stay deduplicated.
Hooked into chat: relevant memories are injected into the system prompt and each exchange is offered to Mem0
in the background (when "Learn from conversations" is on).
"""
from __future__ import annotations

import importlib.metadata as md
import threading

from modules.base import MODULES_DIR, Field, Module, ModuleError, log
from modules.manager import manager

HOME = MODULES_DIR / "mem0"
USER = "owner"


class Mem0(Module):
    id = "mem0"
    name = "Mem0"
    description = "Long-term AI memory: learns useful facts from conversations, updates them, avoids duplicates and recalls them when relevant."
    homepage = "https://mem0.ai/"
    kind = "python-library"
    agent = "long_term_memory"
    update_source = ("pypi", "mem0ai")
    requirements = "Python package mem0ai (in the JARVIS venv). Uses OpenAI (or Ollama) for extraction and embeddings."
    fields = [
        Field("provider", "Model provider", default="openai", kind="select", options=["openai", "ollama"]),
        Field("llm_model", "Extraction model", default="gpt-4.1-mini", help="OpenAI model, or an Ollama model when provider=ollama."),
        Field("embed_model", "Embedding model", default="text-embedding-3-small", help="Ollama: e.g. nomic-embed-text."),
        Field("auto_capture", "Learn from conversations", default=True, kind="bool"),
        Field("inject", "Use memories in replies", default=True, kind="bool"),
    ]
    _mem = None
    _sig = None
    _lock = threading.Lock()

    def check_installed(self):
        try:
            return True, f"mem0ai {md.version('mem0ai')}"
        except md.PackageNotFoundError:
            return False, "mem0ai not installed"

    def version(self):
        try:
            return md.version("mem0ai")
        except md.PackageNotFoundError:
            return None

    def check_configured(self):
        from core import config
        if self.cfg("provider") == "openai" and not config.get("openai_api_key"):
            return False, "OpenAI API key missing"
        return True, f"provider {self.cfg('provider')}"

    def memory(self):
        from core import config
        prov = self.cfg("provider")
        sig = (prov, self.cfg("llm_model"), self.cfg("embed_model"), config.get("openai_api_key"))
        with self._lock:
            if self._mem is not None and self._sig == sig:
                return self._mem
            from mem0 import Memory
            HOME.mkdir(parents=True, exist_ok=True)
            if prov == "ollama":
                url = manager.get("ollama").url()
                llm = {"provider": "ollama", "config": {"model": self.cfg("llm_model"), "ollama_base_url": url}}
                emb = {"provider": "ollama", "config": {"model": self.cfg("embed_model"), "ollama_base_url": url}}
                dims = 768
            else:
                key = config.get("openai_api_key")
                llm = {"provider": "openai", "config": {"model": self.cfg("llm_model"), "api_key": key}}
                emb = {"provider": "openai", "config": {"model": self.cfg("embed_model"), "api_key": key}}
                dims = 1536
            coll = f"jarvis_{prov}_{dims}"
            self._mem = Memory.from_config({
                "llm": llm, "embedder": emb, "history_db_path": str(HOME / "history.db"),
                "vector_store": {"provider": "qdrant", "config": {"path": str(HOME / "qdrant"), "collection_name": coll,
                                                                  "embedding_model_dims": dims, "on_disk": True}}})
            self._sig = sig
            return self._mem

    def check_connection(self):
        m = self.memory()
        n = len(_results(m.get_all(filters={"user_id": USER}, top_k=1000)))
        return True, f"memory store ready – {n} memor{'y' if n == 1 else 'ies'}"

    def shutdown(self) -> None:
        """Close the local Qdrant client(s) *before* interpreter shutdown, so Python's own atexit teardown
        doesn't call their __del__ on a half-torn-down interpreter (logged every restart as "Exception
        ignored while calling deallocator ... ImportError: sys.meta_path is None"). Best-effort and bounded:
        if a background health check is mid-flight holding the lock (memory() can block on a slow Qdrant
        init), give up quickly rather than risk delaying shutdown into systemd's SIGKILL timeout - a skipped
        close() here only brings back the cosmetic log line this exists to avoid, never data loss."""
        if not self._lock.acquire(timeout=3):
            log.warning("mem0 shutdown: lock busy (a health check is probably mid-flight), skipping cleanup")
            return
        try:
            mem, self._mem, self._sig = self._mem, None, None
        finally:
            self._lock.release()
        if mem is None:
            return
        for store in (getattr(mem, "vector_store", None), getattr(mem, "_telemetry_vector_store", None)):
            client = getattr(store, "client", None)
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass
        try:
            mem.close()
        except Exception:
            pass

    # ------------------------------------------------------------- operations
    def add(self, messages, infer: bool = True, metadata: dict | None = None) -> list[dict]:
        if isinstance(messages, str):
            messages = [{"role": "user", "content": messages}]
        res = self.memory().add(messages, user_id=USER, infer=infer, metadata=metadata or {})
        return [{"id": r.get("id"), "memory": r.get("memory"), "event": r.get("event")} for r in _results(res)]

    def search(self, query: str, limit: int = 8) -> list[dict]:
        return [_fmt(r) for r in _results(self.memory().search(query, filters={"user_id": USER}, top_k=limit))]

    def all(self, limit: int = 500) -> list[dict]:
        rows = [_fmt(r) for r in _results(self.memory().get_all(filters={"user_id": USER}, top_k=limit))]
        return sorted(rows, key=lambda r: r.get("updated_at") or r.get("created_at") or "", reverse=True)

    def update(self, mid: str, text: str) -> dict:
        self.memory().update(mid, text)
        return {"id": mid, "memory": text, "updated": True}

    def delete(self, mid: str) -> dict:
        self.memory().delete(mid)
        return {"id": mid, "deleted": True}

    def history(self, mid: str) -> list[dict]:
        return [{"event": h.get("event"), "old": h.get("old_memory"), "new": h.get("new_memory"),
                 "at": h.get("created_at")} for h in self.memory().history(mid)]

    # ------------------------------------------------------------- chat hooks
    def prompt_context(self, text: str) -> str:
        if not (self.enabled and self.cfg("inject")) or not text:
            return ""
        ok, _ = manager.available(self.id)
        if not ok:
            return ""
        try:
            hits = [h for h in self.search(text, 8) if (h.get("score") or 0) >= 0.3] if text else []
        except Exception as exc:
            log.warning("mem0 search failed: %s", exc)
            return ""
        return "\n".join(f"- {h['memory']}" for h in hits)

    def capture(self, user_text: str, reply: str) -> None:
        if not (self.enabled and self.cfg("auto_capture")) or not user_text:
            return
        if not manager.available(self.id)[0]:
            return

        def run():
            try:
                res = self.add([{"role": "user", "content": user_text}, {"role": "assistant", "content": reply[:2000]}],
                               metadata={"source": "chat"})
                changed = [r for r in res if r.get("event") in ("ADD", "UPDATE", "DELETE")]
                if changed:
                    from core.events import bus
                    bus.publish("memory.mem0", {"changes": changed})
            except Exception as exc:
                log.warning("mem0 capture failed: %s", self.redact(exc))
        threading.Thread(target=run, name="mem0-capture", daemon=True).start()

    # ------------------------------------------------------------- lifecycle
    def install_plan(self):
        return {"supported": True, "needs_sudo": False, "download_mb": 40,
                "steps": ["pip install mem0ai into the JARVIS virtualenv (16 packages, no conflicts – checked)",
                          f"Local Qdrant vector store in {HOME}"], "notes": "Restart JARVIS core afterwards is not required."}

    def install(self, progress):
        import sys
        from modules.base import run_logged
        run_logged([sys.executable, "-m", "pip", "install", "-q", "mem0ai"], progress, timeout=1800)
        _check_requirements(progress)
        return {"installed": self.version()}

    def update(self, progress):
        import sys
        from modules.base import run_logged
        before = self.version()
        run_logged([sys.executable, "-m", "pip", "install", "-q", "--upgrade", "mem0ai"], progress, timeout=1800)
        _check_requirements(progress)
        self._mem = None
        return {"from": before, "to": self.version(), "note": "Restart the JARVIS core to load the new library version."}

    def instructions(self):
        return "Uses your OpenAI key. Inspect, edit and delete memories below or ask JARVIS ('what do you remember about my projects?')."

    def selftest(self):
        added = self.add("For the JARVIS self-test: my test marker colour is ultramarine.", metadata={"source": "selftest"})
        hits = self.search("what is my test marker colour", 3)
        found = [h for h in hits if "ultramarine" in (h["memory"] or "").lower()]
        for h in found:
            self.delete(h["id"])
        return {"ok": bool(found), "detail": f"add → {[a.get('event') for a in added]}; search found {len(found)} (deleted afterwards)"}


def _check_requirements(progress):
    import subprocess
    import sys
    p = subprocess.run([sys.executable, "-m", "pip", "check"], capture_output=True, text=True, timeout=300)
    progress("pip check: " + (p.stdout.strip() or p.stderr.strip())[:300])
    if p.returncode:
        raise ModuleError("Dependency conflict after install: " + p.stdout[:500])


def _results(res):
    return res.get("results", []) if isinstance(res, dict) else (res or [])


def _fmt(r):
    return {"id": r.get("id"), "memory": r.get("memory"), "score": round(r["score"], 3) if r.get("score") is not None else None,
            "created_at": r.get("created_at"), "updated_at": r.get("updated_at"), "metadata": r.get("metadata")}


mod = manager.register(Mem0())


@manager.tool("mem0", "ltm_search", "Search JARVIS's long-term memory (Mem0) for facts relevant to a query.",
              {"properties": {"query": {"type": "string"}, "limit": {"type": "integer"}}, "required": ["query"]})
def ltm_search(a):
    return mod.search(a["query"], int(a.get("limit", 8)))


@manager.tool("mem0", "ltm_list", "List everything stored in long-term memory (Mem0).")
def ltm_list(a):
    return mod.all()


@manager.tool("mem0", "ltm_add", "Store a fact in long-term memory (Mem0 merges it with existing memories and skips duplicates).",
              {"properties": {"text": {"type": "string"}}, "required": ["text"]})
def ltm_add(a):
    return mod.add(a["text"], metadata={"source": "tool"})


@manager.tool("mem0", "ltm_update", "Correct a long-term memory by id.",
              {"properties": {"id": {"type": "string"}, "text": {"type": "string"}}, "required": ["id", "text"]}, risk="moderate")
def ltm_update(a):
    return mod.update(a["id"], a["text"])


@manager.tool("mem0", "ltm_delete", "Forget a long-term memory by id.",
              {"properties": {"id": {"type": "string"}}, "required": ["id"]}, risk="moderate")
def ltm_delete(a):
    return mod.delete(a["id"])
