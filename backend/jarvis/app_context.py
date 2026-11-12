"""Application container: constructs and wires every subsystem."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any

from jarvis import __version__
from jarvis.ai.provider import LLMClient
from jarvis.ai.tools import ToolRegistry, decorated_tools
from jarvis.core.config import Settings, SettingsManager
from jarvis.core.db import Database
from jarvis.core.events import EventBus
from jarvis.core.paths import BUILTIN_PLUGINS_DIR, INSTALL_ROOT, Paths
from jarvis.core.state import RuntimeState
from jarvis.security.audit import AuditLog
from jarvis.security.auth import AuthManager, RateLimiter
from jarvis.security.command_policy import CommandPolicy
from jarvis.security.path_policy import PathPolicy
from jarvis.security.permissions import PermissionManager
from jarvis.security.secrets import CredentialStore

log = logging.getLogger("jarvis.app")


class AgentStateTracker:
    """Live status of every agent for the HUD's agent panel."""

    def __init__(self, bus: EventBus, db: Database):
        self.bus = bus
        self.db = db
        self.states: dict[str, dict[str, Any]] = {}
        self._last_write: dict[str, float] = {}

    def set(self, agent: str, state: str, activity: str = "", task_id: str | None = None,
            request_id: str | None = None) -> None:
        cur = self.states.setdefault(agent, {"agent": agent, "runs": 0, "errors": 0, "tool_calls": 0})
        if state == "thinking" and cur.get("state") in (None, "idle", "done", "error"):
            cur["runs"] += 1
        if state == "acting":
            cur["tool_calls"] += 1
        if state == "error":
            cur["errors"] += 1
        cur.update({"state": state, "activity": activity[:200], "task_id": task_id, "updated": time.time()})
        self.bus.publish("agent.update", dict(cur))
        now = time.time()
        if state in ("done", "error") or now - self._last_write.get(agent, 0) > 2:
            self._last_write[agent] = now
            try:
                self.db.execute("INSERT INTO agent_activity(agent, task_id, request_id, kind, summary, created_at) VALUES(?,?,?,?,?,?)",
                                (agent, task_id, request_id, state, activity[:500], now))
            except Exception:
                pass

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return {k: dict(v) for k, v in self.states.items()}


class AppContext:
    def __init__(self, paths: Paths, recovery: bool = False):
        self.paths = paths
        paths.ensure()
        self.version = __version__
        self.started_at = time.time()
        self.state = RuntimeState()
        self.state.recovery_mode = recovery
        self.settings = SettingsManager(paths.settings)
        if not paths.settings.exists():
            self.settings.save()
        self.bus = EventBus()
        self.db = Database(paths.db)
        self.db.connect()
        self.db.migrate()
        self.audit = AuditLog(self.db)
        self.credentials = CredentialStore(paths.secrets)
        self.auth = AuthManager(self.db, paths.owner_token)
        self.rate_limiter = RateLimiter(self.settings.current.remote.rate_limit_per_minute)
        self.auth_limiter = RateLimiter(10, burst=5)
        sec = self.settings.current.security
        self.command_policy = CommandPolicy(sec.extra_blocked_commands, sec.protected_paths)
        self.path_policy = PathPolicy(sec.protected_paths, paths.home, INSTALL_ROOT)
        self.permissions = PermissionManager(self.settings, self.db, self.bus, self.audit, self.state)
        self.llm = LLMClient(self.settings, self.credentials, self.db, env_file=str(paths.env_file))
        self.agents_state = AgentStateTracker(self.bus, self.db)
        self.tools = ToolRegistry(self)

        # services (imported lazily to keep startup light)
        from jarvis.services.backups import BackupService
        from jarvis.services.bots import BotManager
        from jarvis.services.desktop import DesktopService
        from jarvis.services.desktop.atspi import AtspiService
        from jarvis.services.files import FileService
        from jarvis.services.memory import MemoryStore
        from jarvis.services.monitor import SystemMonitor
        from jarvis.services.notifications import NotificationService
        from jarvis.services.projects import ProjectService
        from jarvis.services.terminal import TerminalService
        from jarvis.services.updater import Updater
        from jarvis.services.voice.service import VoiceService

        self.notifications = NotificationService(self.db, self.bus)
        self.terminal = TerminalService(self.bus, sec.command_timeout_s, sec.max_output_bytes)
        self.desktop = DesktopService(paths.tmp, paths.screenshots, self.settings.current.desktop.automation_backend)
        self.atspi = AtspiService()
        self.monitor = SystemMonitor(self.settings, self.db, self.bus)
        self.files = FileService(self.db, self.path_policy)
        self.memory = MemoryStore(self.db)
        self.projects = ProjectService(self.db, paths.file_backups)
        self.bots = BotManager(self.db, self.bus, paths.bot_logs)
        self.backups = BackupService(paths, self.db, self.settings)
        self.updater = Updater(self.db, self.settings, paths)
        self.updater.backup_service = self.backups
        self.voice = VoiceService(self.settings, self.bus, self.llm, paths.tmp, paths.models)

        # cross-wiring
        self.terminal.extra_env = lambda: self.desktop.info.env()
        self.notifications.desktop_env = lambda: self.desktop.info.env()
        self.notifications.speak = lambda text: self.voice.speak(text)
        self.notifications.speak_enabled = lambda: (self.settings.current.voice.enabled
                                                    and self.settings.current.voice.announce_notifications)
        self.voice.desktop_env = lambda: self.desktop.info.env()
        self.monitor.notify = self.notifications.notify
        self.bots.notify = self.notifications.notify
        self.monitor.has_clients = lambda: self.bus.subscriber_count > 0
        self.permissions.ui_connected = lambda: self.bus.subscriber_count > 0
        self.refresh_protected_projects()
        self.settings.on_change(self._on_settings_change)

        # tools: built-in modules register via decorators
        from jarvis import tools as _tools_pkg  # noqa: F401  (imports all tool modules)

        for spec in decorated_tools():
            self.tools.register(spec)

        from jarvis.services.plugins import PluginManager

        self.plugins = PluginManager(self, [(BUILTIN_PLUGINS_DIR, True), (paths.user_plugins, False)])

        from jarvis.agents.orchestrator import Orchestrator
        from jarvis.tasks.engine import TaskEngine
        from jarvis.tasks.locks import LockManager

        self.locks = LockManager()
        self.tasks = TaskEngine(self)
        self.orchestrator = Orchestrator(self)
        self.voice.on_utterance = lambda text: self.orchestrator.handle_voice(text)
        self._background: list[asyncio.Task] = []

    # ----------------------------------------------------------------
    def refresh_protected_projects(self) -> None:
        self.path_policy.extra_protected = self.projects.active_paths()

    def _on_settings_change(self, old: Settings, new: Settings) -> None:
        if old.security.protected_paths != new.security.protected_paths:
            self.path_policy = PathPolicy(new.security.protected_paths, self.paths.home, INSTALL_ROOT)
            self.files.policy = self.path_policy
            self.refresh_protected_projects()
        if (old.security.extra_blocked_commands != new.security.extra_blocked_commands
                or old.security.protected_paths != new.security.protected_paths):
            self.command_policy = CommandPolicy(new.security.extra_blocked_commands, new.security.protected_paths)
        self.terminal.default_timeout = new.security.command_timeout_s
        self.terminal.max_output = new.security.max_output_bytes
        self.rate_limiter.configure(new.remote.rate_limit_per_minute)
        if old.desktop.automation_backend != new.desktop.automation_backend:
            self.desktop.redetect(new.desktop.automation_backend)
        if old.system.log_level != new.system.log_level:
            logging.getLogger().setLevel(new.system.log_level)
        voice_keys = ("enabled", "input_backend", "input_device", "wake_engine", "stt_engine", "tts_engine", "wake_phrase",
                      "wake_word_enabled", "vosk_model_path", "piper_model_path", "tts_voice", "tts_model", "speed",
                      "espeak_voice", "wake_sensitivity", "vad_sensitivity")
        if any(getattr(old.voice, k) != getattr(new.voice, k) for k in voice_keys):
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(self.voice.restart() if new.voice.enabled else self.voice.stop())
            except RuntimeError:
                pass
        self.bus.publish("settings.changed", {"sections": [k for k in type(new).model_fields if getattr(old, k) != getattr(new, k)]})

    # ------------------------------------------------------------- lifecycle
    async def startup(self) -> None:
        loop = asyncio.get_running_loop()
        self.bus.bind_loop(loop)
        st = self.state
        st.set_status("database", "ok", f"schema v{self.db.schema_version()}")
        st.set_status("security", "ok", "permission manager active")
        st.set_status("memory", "ok", f"{self.memory.stats()['total']} memories")
        if self.llm.configured():
            st.set_status("ai", "ok", f"model {self.llm.model()} (not yet contacted)")
        else:
            st.set_status("ai", "unavailable", "no OpenAI API key — offline command mode active")
        info = self.desktop.info
        st.set_status("desktop", "ok" if info.backend == "x11" else ("degraded" if info.backend == "wayland" else "unavailable"),
                      f"{info.session_type} session, backend {info.backend}")
        self.monitor.start()
        st.set_status("monitor", "ok", "sampling")
        self.plugins.load_all()
        enabled = [p for p in self.plugins.plugins.values() if p.enabled]
        st.set_status("plugins", "ok" if all(p.status == "ok" for p in enabled) else "degraded",
                      f"{sum(1 for p in enabled if p.status == 'ok')}/{len(enabled)} enabled plugins healthy")
        if self.state.recovery_mode:
            st.set_status("voice", "disabled", "recovery mode")
            st.set_status("bots", "disabled", "recovery mode")
        else:
            self.bots.start_watch()
            st.set_status("bots", "ok", f"{len(self.bots.list())} registered")
            try:
                vs = await self.voice.start()
                st.set_status("voice", "ok" if vs["state"] not in ("off", "error") else
                              ("disabled" if not vs["enabled"] else "error"), vs.get("detail") or vs["state"])
            except Exception as exc:
                st.set_status("voice", "error", str(exc))
        self.backups.start_scheduler()
        st.set_status("backups", "ok", "scheduler active" if self.settings.current.backup.enabled else "disabled")
        self._background.append(asyncio.create_task(self._maintenance(), name="maintenance"))
        st.set_status("agents", "ok", f"{len(self.orchestrator.agents)} agents ready")
        st.set_status("tools", "ok", f"{len(self.tools.names())} tools registered")
        self.audit.record("system.startup", detail={"version": self.version, "recovery": self.state.recovery_mode})
        log.info("JARVIS %s online (%d tools, %d agents)", self.version, len(self.tools.names()), len(self.orchestrator.agents))

    async def _maintenance(self) -> None:
        await asyncio.sleep(120)
        while True:
            try:
                s = self.settings.current
                self.audit.prune(s.security.audit_retention_days)
                self.monitor.prune(s.system.metrics_retention_days)
                self.memory.prune(s.memory.episodic_retention_days)
                self.projects.prune_file_backups(s.backup.file_backup_retention_days)
                self.desktop.prune_screenshots(s.desktop.screenshot_retention)
                cutoff = time.time() - s.memory.message_retention_days * 86400
                self.db.execute("DELETE FROM conversations WHERE updated_at < ?", (cutoff,))
                self.db.execute("DELETE FROM agent_activity WHERE created_at < ?", (time.time() - 30 * 86400,))
                self.db.execute("DELETE FROM notifications WHERE ts < ?", (time.time() - 60 * 86400,))
                self.db.execute("DELETE FROM approvals WHERE created_at < ?", (time.time() - 60 * 86400,))
                for f in self.paths.tmp.glob("*"):
                    try:
                        if f.is_file() and time.time() - f.stat().st_mtime > 86400:
                            f.unlink()
                    except OSError:
                        pass
                self.db.execute("PRAGMA optimize")
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("maintenance failed")
            await asyncio.sleep(6 * 3600)

    async def emergency_stop(self, reason: str = "user request", by: str = "user") -> dict[str, Any]:
        self.state.emergency_stop = True
        self.state.emergency_reason = reason
        cancelled_tasks = await self.tasks.cancel_all("emergency stop")
        killed = await self.terminal.cancel_all()
        approvals = self.permissions.cancel_all("emergency stop")
        self.orchestrator.cancel_all()
        self.voice.interrupt_speech()
        self.audit.record("system.emergency_stop", actor=by, risk="high", outcome="stopped",
                          detail={"reason": reason, "tasks": cancelled_tasks, "commands": killed, "approvals": approvals})
        self.bus.publish("system.emergency", {"active": True, "reason": reason})
        self.notifications.notify("Emergency stop engaged", f"All automation halted ({reason}).", level="critical",
                                  category="security", speak=False)
        return {"active": True, "cancelled_tasks": cancelled_tasks, "killed_commands": killed, "denied_approvals": approvals}

    def resume(self, by: str = "user") -> dict[str, Any]:
        self.state.emergency_stop = False
        self.state.emergency_reason = ""
        self.audit.record("system.resume", actor=by, risk="medium", outcome="resumed")
        self.bus.publish("system.emergency", {"active": False})
        return {"active": False}

    async def shutdown(self) -> None:
        log.info("JARVIS shutting down")
        self.bus.publish("system.shutdown", {})
        for t in self._background:
            t.cancel()
        try:
            await self.tasks.cancel_all("shutdown")
        except Exception:
            pass
        await self.terminal.cancel_all()
        await self.monitor.stop()
        await self.voice.stop()
        await self.backups.stop()
        await self.bots.shutdown()
        for name in list(self.plugins.plugins):
            self.plugins.unload(name)
        self.audit.record("system.shutdown")
        self.db.close()

    def health(self) -> dict[str, Any]:
        return {"version": self.version, "uptime_s": int(time.time() - self.started_at),
                "emergency_stop": self.state.emergency_stop, "recovery_mode": self.state.recovery_mode,
                "automation_enabled": self.settings.current.security.automation_enabled,
                "subsystems": self.state.status_dict(), "pid": os.getpid()}
