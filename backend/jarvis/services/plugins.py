"""Plugin / integration registry.

Each plugin is a directory containing ``plugin.json`` (manifest) and
``plugin.py`` (exposing ``setup(api)`` and optionally ``health(api)``).

The manifest declares name, description, version, permissions (maximum risk
level and capability tags), configuration schema, required secrets and
dependencies. The ``PluginAPI`` enforces those declarations: a plugin cannot
register a tool riskier than it declared, cannot read secrets it did not
declare, and every tool it registers still goes through the central
permission system. Load failures are isolated and reported as health errors.
"""

from __future__ import annotations

import importlib.util
import inspect
import json
import logging
import shutil
import sys
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from pydantic import BaseModel, Field, ValidationError

from jarvis.ai.tools import ToolResult, build_spec
from jarvis.security.command_policy import Risk

if TYPE_CHECKING:  # pragma: no cover
    from jarvis.app_context import AppContext

log = logging.getLogger("jarvis.plugins")


class PluginManifest(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{1,40}$")
    title: str = ""
    description: str = ""
    version: str = "0.1.0"
    max_risk: str = "low"
    permissions: list[str] = Field(default_factory=list)  # capability tags e.g. network, media, docker, notify
    secrets: list[str] = Field(default_factory=list)
    config: dict[str, dict[str, Any]] = Field(default_factory=dict)  # key -> {type, default, description}
    requires_binaries: list[str] = Field(default_factory=list)
    requires_python: list[str] = Field(default_factory=list)
    enabled_by_default: bool = False


@dataclass
class LoadedPlugin:
    manifest: PluginManifest
    path: Path
    builtin: bool
    module: Any = None
    tools: list[str] = field(default_factory=list)
    forwarders: list[Any] = field(default_factory=list)
    enabled: bool = False
    status: str = "disabled"  # ok | unconfigured | error | disabled | missing_dependency
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        m = self.manifest
        return {"name": m.name, "title": m.title or m.name, "description": m.description, "version": m.version,
                "max_risk": m.max_risk, "permissions": m.permissions, "secrets": m.secrets, "config_schema": m.config,
                "requires_binaries": m.requires_binaries, "requires_python": m.requires_python, "builtin": self.builtin,
                "enabled": self.enabled, "status": self.status, "detail": self.detail, "tools": self.tools,
                "path": str(self.path)}


class PluginAPI:
    def __init__(self, manager: "PluginManager", plugin: LoadedPlugin):
        self._m = manager
        self._p = plugin
        self.name = plugin.manifest.name
        self.log = logging.getLogger(f"jarvis.plugin.{self.name}")
        self.ToolResult = ToolResult
        self.Risk = Risk

    @property
    def app(self) -> "AppContext":
        return self._m.app

    def config(self, key: str | None = None, default: Any = None) -> Any:
        cfg = dict(self._m.app.settings.current.plugins.config.get(self.name, {}))
        for k, spec in self._p.manifest.config.items():
            cfg.setdefault(k, spec.get("default"))
        return cfg if key is None else cfg.get(key, default)

    def secret(self, name: str) -> str | None:
        if name not in self._p.manifest.secrets:
            raise PermissionError(f"plugin {self.name} did not declare secret '{name}' in its manifest")
        return self._m.app.credentials.get(f"plugin.{self.name}.{name}") or self._m.app.credentials.get(name)

    def notify(self, title: str, body: str = "", level: str = "info") -> None:
        self._m.app.notifications.notify(title=title, body=body, level=level, category=f"plugin:{self.name}")

    def on_notification(self, fn: Callable[[dict[str, Any]], Any]) -> None:
        """Receive every JARVIS notification (e.g. to forward it to a phone). Requires the 'notify' permission."""
        if "notify" not in self._p.manifest.permissions:
            raise PermissionError(f"plugin {self.name} needs the 'notify' permission to receive notifications")
        self._m.app.notifications.forwarders.append(fn)
        self._p.forwarders.append(fn)

    def tool(self, name: str, description: str, risk: str = "low", mutates: bool | None = None, timeout: float = 60,
             params: dict[str, str] | None = None) -> Callable:
        max_risk = Risk.parse(self._p.manifest.max_risk)
        r = Risk.parse(risk)
        if r > max_risk:
            raise PermissionError(f"plugin {self.name} declared max_risk={max_risk.label} but tool {name} needs {r.label}")
        full = f"{self.name}_{name}" if not name.startswith(self.name + "_") else name

        def wrap(func: Callable) -> Callable:
            if not inspect.iscoroutinefunction(func):
                raise TypeError("plugin tools must be async functions taking (ctx, ...)")
            spec = build_spec(func, name=full, description=f"[{self._p.manifest.title or self.name}] {description}",
                              category=f"plugin:{self.name}", risk=r, mutates=mutates if mutates is not None else r > Risk.LOW,
                              risk_fn=None, timeout=timeout, params=params or {}, plugin=self.name)
            self._m.app.tools.register(spec)
            self._p.tools.append(full)
            return func

        return wrap


class PluginManager:
    def __init__(self, app: "AppContext", dirs: list[tuple[Path, bool]]):
        self.app = app
        self.dirs = dirs
        self.plugins: dict[str, LoadedPlugin] = {}

    def discover(self) -> None:
        for d, builtin in self.dirs:
            if not d.is_dir():
                continue
            for sub in sorted(d.iterdir()):
                mf = sub / "plugin.json"
                if not mf.exists():
                    continue
                try:
                    manifest = PluginManifest.model_validate(json.loads(mf.read_text()))
                except (ValidationError, ValueError) as exc:
                    log.error("invalid plugin manifest %s: %s", mf, exc)
                    continue
                if manifest.name in self.plugins:
                    continue
                self.plugins[manifest.name] = LoadedPlugin(manifest=manifest, path=sub, builtin=builtin)

    def is_enabled(self, p: LoadedPlugin) -> bool:
        flags = self.app.settings.current.plugins.enabled
        return flags.get(p.manifest.name, p.manifest.enabled_by_default)

    def load_all(self) -> None:
        self.discover()
        for p in self.plugins.values():
            if self.app.state.recovery_mode:
                p.status, p.detail = "disabled", "recovery mode"
                continue
            if self.is_enabled(p):
                self.load(p.manifest.name)

    def load(self, name: str) -> LoadedPlugin:
        p = self.plugins[name]
        self.unload(name)
        missing_bin = [b for b in p.manifest.requires_binaries if not shutil.which(b)]
        missing_py = [m for m in p.manifest.requires_python if importlib.util.find_spec(m) is None]
        if missing_bin or missing_py:
            p.enabled = True
            p.status = "missing_dependency"
            p.detail = "missing: " + ", ".join(missing_bin + [f"python:{m}" for m in missing_py])
            return p
        try:
            spec = importlib.util.spec_from_file_location(f"jarvis_plugins.{name}", p.path / "plugin.py")
            if spec is None or spec.loader is None:
                raise ImportError("plugin.py not found")
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            p.module = module
            api = PluginAPI(self, p)
            if hasattr(module, "setup"):
                module.setup(api)
            p.enabled = True
            p.status, p.detail = "ok", ""
        except Exception as exc:
            log.error("plugin %s failed to load: %s", name, exc)
            p.enabled = True
            p.status = "error"
            p.detail = f"{type(exc).__name__}: {exc}"
            p.module = None
            self.app.tools.unregister_plugin(name)
            p.tools = []
            self.app.db.execute("INSERT INTO errors(ts, source, message, detail) VALUES(strftime('%s','now'),?,?,?)",
                                (f"plugin:{name}", str(exc)[:500], traceback.format_exc()[-4000:]))
        return p

    def unload(self, name: str) -> None:
        p = self.plugins.get(name)
        if not p:
            return
        if p.module is not None and hasattr(p.module, "teardown"):
            try:
                p.module.teardown()
            except Exception:
                log.exception("plugin %s teardown failed", name)
        self.app.tools.unregister_plugin(name)
        for fn in p.forwarders:
            try:
                self.app.notifications.forwarders.remove(fn)
            except ValueError:
                pass
        p.forwarders = []
        p.tools = []
        p.module = None
        p.enabled = False
        p.status = "disabled"
        sys.modules.pop(f"jarvis_plugins.{name}", None)

    def set_enabled(self, name: str, enabled: bool) -> LoadedPlugin:
        if name not in self.plugins:
            raise KeyError(f"unknown plugin {name}")
        flags = dict(self.app.settings.current.plugins.enabled)
        flags[name] = enabled
        self.app.settings.update({"plugins": {"enabled": flags}})
        if enabled:
            return self.load(name)
        self.unload(name)
        return self.plugins[name]

    def set_config(self, name: str, config: dict[str, Any]) -> dict[str, Any]:
        p = self.plugins[name]
        allowed = set(p.manifest.config)
        clean = {k: v for k, v in config.items() if k in allowed}
        all_cfg = dict(self.app.settings.current.plugins.config)
        all_cfg[name] = {**all_cfg.get(name, {}), **clean}
        self.app.settings.update({"plugins": {"config": all_cfg}})
        if p.enabled:
            self.load(name)
        return all_cfg[name]

    async def health(self, name: str) -> dict[str, Any]:
        p = self.plugins[name]
        out = p.to_dict()
        if p.status == "ok" and p.module is not None and hasattr(p.module, "health"):
            try:
                res = p.module.health(PluginAPI(self, p))
                if inspect.isawaitable(res):
                    res = await res
                if isinstance(res, dict):
                    out["status"] = res.get("status", "ok")
                    out["detail"] = res.get("detail", "")
                    p.status, p.detail = out["status"], out["detail"]
            except Exception as exc:
                out["status"], out["detail"] = "error", f"health check failed: {exc}"
        return out

    async def list(self) -> list[dict[str, Any]]:
        return [await self.health(n) for n in sorted(self.plugins)]
