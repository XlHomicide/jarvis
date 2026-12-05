"""JARVIS Extension SDK.

An extension is a folder with ``extension.json`` + ``main.py`` + tests::

    # main.py
    def register(api):
        @api.tool("net_latency", "Measure latency to a host", {
            "type": "object", "properties": {"host": {"type": "string"}}, "required": ["host"]})
        def net_latency(args):
            r = api.http_get(f"https://{args['host']}")
            return {"status": r["status"], "ms": r["elapsed_ms"]}

        # optional: an agent built from tools (Agent Factory output)
        api.agent("network", "Network Agent", "Monitors connectivity", system_prompt="...", tools=["net_latency"])

Extensions never import JARVIS internals. Everything goes through ``api``; each method
checks the permission declared in the manifest, and tool risk levels are enforced by
the central orchestrator (approvals still apply). Tests use ``TestAPI`` – an in-memory
implementation with scripted responses, so tests run without network in the sandbox.
"""
from __future__ import annotations

import json
from typing import Any, Callable

RISKS = ("safe", "moderate", "dangerous")


class PermissionDenied(PermissionError):
    pass


class BaseAPI:
    """Common registration surface shared by runtime, probe and test implementations."""

    def __init__(self, permissions: list[str] | None = None, ext_id: str = "test-extension"):
        self.ext_id = ext_id
        self.permissions = set(permissions or [])
        self.tools: dict[str, dict] = {}
        self.agents: list[dict] = []
        self.logs: list[str] = []

    # ---------------------------------------------------------------- registration
    def tool(self, name: str, description: str, parameters: dict | None = None, risk: str = "safe"):
        if risk not in RISKS:
            raise ValueError(f"risk must be one of {RISKS}")
        if not name.replace("_", "").isalnum():
            raise ValueError("tool names must be alphanumeric/underscore")

        def deco(fn: Callable[[dict], Any]) -> Callable:
            self.tools[name] = {"name": name, "description": description,
                                "parameters": parameters or {"type": "object", "properties": {}},
                                "risk": risk, "handler": fn}
            return fn
        return deco

    def agent(self, key: str, name: str, description: str, system_prompt: str = "", tools: list[str] | None = None,
              memory_access: bool = False) -> None:
        self.agents.append({"key": key, "name": name, "description": description, "system_prompt": system_prompt,
                            "tools": tools or [], "memory_access": memory_access})

    def require(self, perm: str) -> None:
        if perm not in self.permissions:
            raise PermissionDenied(f"Extension '{self.ext_id}' lacks permission '{perm}'")

    def log(self, message: str) -> None:
        self.logs.append(str(message))

    def summary(self) -> dict:
        return {"tools": [{k: v for k, v in t.items() if k != "handler"} for t in self.tools.values()],
                "agents": self.agents}

    # ---------------------------------------------------------------- capabilities (overridden)
    def http_get(self, url: str, params: dict | None = None, timeout: float = 15) -> dict: raise NotImplementedError
    def notify(self, title: str, body: str = "", level: str = "info") -> dict: raise NotImplementedError
    def memory_search(self, query: str) -> list[dict]: raise NotImplementedError
    def memory_add(self, content: str, kind: str = "fact") -> dict: raise NotImplementedError
    def read_file(self, path: str) -> str: raise NotImplementedError
    def list_dir(self, path: str) -> list[dict]: raise NotImplementedError
    def write_file(self, path: str, content: str) -> dict: raise NotImplementedError
    def system_snapshot(self) -> dict: raise NotImplementedError
    def run_command(self, command: str) -> dict: raise NotImplementedError
    def ask_ai(self, prompt: str) -> str: raise NotImplementedError
    def speak(self, text: str) -> dict: raise NotImplementedError
    def call_tool(self, name: str, args: dict | None = None) -> dict: raise NotImplementedError
    def storage_get(self, key: str, default: Any = None) -> Any: raise NotImplementedError
    def storage_set(self, key: str, value: Any) -> None: raise NotImplementedError


class ProbeAPI(BaseAPI):
    """Used by the validator: records registrations, refuses to execute anything."""

    def __init__(self):
        super().__init__(permissions=[], ext_id="probe")


class TestAPI(BaseAPI):
    """In-memory implementation for extension unit tests (sandboxed, no network).

    ``responses`` maps capability names to canned results, e.g.
    ``TestAPI(permissions=["network"], responses={"http_get": {"status": 200, "text": "ok", "elapsed_ms": 12}})``.
    Calls are recorded in ``self.calls`` so tests can assert on behaviour.
    """
    __test__ = False  # not a pytest test class

    def __init__(self, permissions: list[str] | None = None, responses: dict | None = None):
        super().__init__(permissions)
        self.responses = responses or {}
        self.calls: list[tuple[str, tuple, dict]] = []
        self._storage: dict[str, Any] = {}
        self.notifications: list[dict] = []

    def _r(self, name: str, perm: str | None, *a, **kw):
        if perm:
            self.require(perm)
        self.calls.append((name, a, kw))
        r = self.responses.get(name)
        return r(*a, **kw) if callable(r) else r

    def http_get(self, url, params=None, timeout=15):
        return self._r("http_get", "network", url, params=params) or {"status": 200, "text": "", "json": None, "elapsed_ms": 1}
    def notify(self, title, body="", level="info"):
        self.require("notify"); n = {"title": title, "body": body, "level": level}; self.notifications.append(n); return n
    def memory_search(self, query): return self._r("memory_search", "memory.read", query) or []
    def memory_add(self, content, kind="fact"): return self._r("memory_add", "memory.write", content, kind=kind) or {"content": content}
    def read_file(self, path): return self._r("read_file", "files.read", path) or ""
    def list_dir(self, path): return self._r("list_dir", "files.read", path) or []
    def write_file(self, path, content): return self._r("write_file", "files.write", path, content) or {"written": path}
    def system_snapshot(self): return self._r("system_snapshot", "system.read") or {"cpu": 0, "mem": {"percent": 0}, "disk": {"percent": 0}}
    def run_command(self, command): return self._r("run_command", "shell", command) or {"ok": True, "result": {"exit_code": 0, "stdout": ""}}
    def ask_ai(self, prompt): return self._r("ask_ai", "ai", prompt) or ""
    def speak(self, text): return self._r("speak", "speak", text) or {"spoken": True}
    def call_tool(self, name, args=None): return self._r("call_tool", "tools.invoke", name, args) or {"ok": True}
    def storage_get(self, key, default=None): return self._storage.get(key, default)
    def storage_set(self, key, value): self._storage[key] = json.loads(json.dumps(value))

    def invoke(self, tool_name: str, args: dict | None = None) -> Any:
        return self.tools[tool_name]["handler"](args or {})
