"""Settings schema and persistence.

Settings are stored as JSON in ``JARVIS_HOME/settings.json``. Every value has a
safe default, unknown keys are ignored and invalid values fall back to the
default for that section, so a damaged settings file never prevents startup.
Secrets (API keys, tokens) are NOT settings — they live in the encrypted
credential store (see ``jarvis.security.secrets``).
"""

from __future__ import annotations

import copy
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field, ValidationError

log = logging.getLogger("jarvis.config")


class ServerSettings(BaseModel):
    host: str = "127.0.0.1"
    port: int = Field(8770, ge=1, le=65535)
    open_ui_on_start: bool = True


class AISettings(BaseModel):
    provider: Literal["openai", "openai_compatible"] = "openai"
    # Configurable; validated against the live model list from the settings UI.
    model: str = "gpt-5-mini"
    # Optional cheaper model for summaries / planning / memory extraction.
    fast_model: str = ""
    vision_model: str = ""
    base_url: str = ""
    api_mode: Literal["responses", "chat"] = "responses"
    temperature: float | None = Field(None, ge=0, le=2)
    reasoning_effort: Literal["", "minimal", "low", "medium", "high"] = "low"
    max_output_tokens: int = Field(4096, ge=256, le=128000)
    request_timeout: float = Field(120, ge=5, le=900)
    max_retries: int = Field(3, ge=0, le=10)
    context_token_budget: int = Field(24000, ge=2000, le=400000)
    summarize_after_messages: int = Field(30, ge=6, le=500)
    max_tool_calls_per_request: int = Field(40, ge=1, le=500)
    max_agent_depth: int = Field(2, ge=1, le=4)
    max_agent_steps: int = Field(14, ge=1, le=100)
    request_time_limit_s: int = Field(900, ge=30, le=7200)
    web_search: bool = True
    fast_path: bool = True
    speak_responses: bool = False
    user_name: str = ""
    persona_notes: str = ""


class AgentToggle(BaseModel):
    enabled: bool = True
    max_steps: int | None = None
    model: str = ""


class AgentSettings(BaseModel):
    agents: dict[str, AgentToggle] = Field(default_factory=dict)
    max_parallel_steps: int = Field(3, ge=1, le=8)


class VoiceSettings(BaseModel):
    enabled: bool = False
    wake_word_enabled: bool = True
    wake_phrase: str = "hey jarvis"
    wake_engine: Literal["auto", "vosk", "openwakeword"] = "auto"
    wake_sensitivity: float = Field(0.5, ge=0.05, le=0.95)
    stt_engine: Literal["auto", "vosk", "openai"] = "auto"
    stt_model: str = "gpt-4o-mini-transcribe"
    vosk_model_path: str = ""
    tts_engine: Literal["auto", "openai", "piper", "espeak"] = "auto"
    tts_model: str = "gpt-4o-mini-tts"
    tts_voice: str = "onyx"
    tts_instructions: str = (
        "Speak as JARVIS: a calm, articulate, understated British AI assistant. "
        "Measured pace, warm but precise."
    )
    piper_model_path: str = ""
    espeak_voice: str = "en-gb"
    speed: float = Field(1.0, ge=0.5, le=2.0)
    input_backend: Literal["auto", "parec", "pw-record", "arecord"] = "auto"
    input_device: str = ""
    output_backend: Literal["auto", "paplay", "pw-play", "aplay", "ffplay", "mpv"] = "auto"
    vad_sensitivity: float = Field(0.5, ge=0.05, le=0.95)
    silence_ms: int = Field(900, ge=300, le=4000)
    max_utterance_s: int = Field(20, ge=3, le=120)
    continuous_mode: bool = True
    follow_up_seconds: int = Field(8, ge=0, le=60)
    chime: bool = True
    push_to_talk: bool = True
    barge_in: bool = True
    announce_notifications: bool = True
    max_spoken_chars: int = Field(450, ge=80, le=4000)


class DesktopSettings(BaseModel):
    automation_backend: Literal["auto", "x11", "wayland", "none"] = "auto"
    terminal_command: str = ""
    file_manager_command: str = ""
    editor_command: str = ""
    browser_command: str = ""
    app_aliases: dict[str, str] = Field(default_factory=dict)
    launch_verify_timeout: float = Field(8.0, ge=1, le=60)
    allow_input_control: bool = True
    screenshot_retention: int = Field(50, ge=1, le=1000)


class SecuritySettings(BaseModel):
    automation_enabled: bool = True
    medium_risk_policy: Literal["auto", "confirm", "deny"] = "confirm"
    high_risk_policy: Literal["confirm", "deny"] = "confirm"
    ui_actions_preapproved_medium: bool = True
    approval_timeout_s: int = Field(180, ge=10, le=3600)
    remember_grant_minutes: int = Field(30, ge=1, le=1440)
    command_timeout_s: int = Field(120, ge=1, le=7200)
    max_output_bytes: int = Field(200_000, ge=4096, le=20_000_000)
    privilege_method: Literal["sudo-n", "pkexec", "terminal"] = "sudo-n"
    protected_paths: list[str] = Field(default_factory=lambda: [
        "~/.ssh", "~/.gnupg", "~/.config/jarvis", "/etc", "/boot", "/usr", "/bin", "/sbin",
        "/lib", "/lib64", "/var/lib", "/root",
    ])
    extra_blocked_commands: list[str] = Field(default_factory=list)
    audit_retention_days: int = Field(180, ge=7, le=3650)
    web_fetch_allow_domains: list[str] = Field(default_factory=list)
    web_fetch_deny_domains: list[str] = Field(default_factory=list)


class RemoteSettings(BaseModel):
    enabled: bool = False
    bind_host: str = ""
    port: int = Field(8771, ge=1, le=65535)
    tls: bool = True
    allowed_hosts: list[str] = Field(default_factory=list)
    allow_high_risk: bool = False
    default_scopes: list[str] = Field(default_factory=lambda: ["chat", "status", "control"])
    rate_limit_per_minute: int = Field(120, ge=10, le=10000)
    pairing_code_ttl_s: int = Field(600, ge=60, le=3600)


class MonitorSettings(BaseModel):
    interval_s: float = Field(3.0, ge=1, le=60)
    idle_interval_s: float = Field(30.0, ge=5, le=600)
    disk_free_percent_warn: float = Field(10.0, ge=1, le=50)
    disk_free_gb_warn: float = Field(3.0, ge=0.1, le=500)
    mem_percent_warn: float = Field(92.0, ge=50, le=100)
    cpu_percent_warn: float = Field(95.0, ge=50, le=100)
    cpu_sustain_s: int = Field(90, ge=10, le=3600)
    temp_warn_c: float = Field(88.0, ge=40, le=120)
    alert_cooldown_s: int = Field(1800, ge=60, le=86400)
    watched_services: list[str] = Field(default_factory=list)
    history_every_s: int = Field(600, ge=60, le=86400)


class MemorySettings(BaseModel):
    enabled: bool = True
    auto_extract: bool = True
    inject_top_k: int = Field(6, ge=0, le=30)
    episodic_retention_days: int = Field(120, ge=1, le=3650)
    message_retention_days: int = Field(365, ge=1, le=3650)


class SystemSettings(BaseModel):
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_max_mb: int = Field(10, ge=1, le=500)
    log_backups: int = Field(3, ge=1, le=30)
    start_on_login: bool = False
    project_scan_roots: list[str] = Field(default_factory=lambda: ["~"])
    project_scan_depth: int = Field(4, ge=1, le=8)
    metrics_retention_days: int = Field(30, ge=1, le=3650)
    storage_warn_jarvis_home_mb: int = Field(2048, ge=100, le=100000)


class BackupSettings(BaseModel):
    enabled: bool = True
    interval_hours: int = Field(24, ge=1, le=720)
    keep: int = Field(7, ge=1, le=100)
    keep_manual: int = Field(10, ge=1, le=100)
    include_logs: bool = False
    directory: str = ""
    file_backup_retention_days: int = Field(30, ge=1, le=3650)


class UpdateSettings(BaseModel):
    check_on_start: bool = False
    remote: str = "origin"
    branch: str = ""
    run_tests_before_apply: bool = True
    test_command: str = ""


class AppearanceSettings(BaseModel):
    theme: Literal["stark", "mark-vii", "arctic", "stealth"] = "stark"
    accent: str = "#19e6ff"
    animations: bool = True
    reduce_motion: bool = False
    hud_intensity: float = Field(1.0, ge=0.2, le=1.5)
    compact: bool = False
    boot_animation: bool = True
    sounds: bool = True


class PluginSettings(BaseModel):
    enabled: dict[str, bool] = Field(default_factory=dict)
    config: dict[str, dict[str, Any]] = Field(default_factory=dict)


class Settings(BaseModel):
    version: int = 1
    server: ServerSettings = Field(default_factory=ServerSettings)
    ai: AISettings = Field(default_factory=AISettings)
    agents: AgentSettings = Field(default_factory=AgentSettings)
    voice: VoiceSettings = Field(default_factory=VoiceSettings)
    desktop: DesktopSettings = Field(default_factory=DesktopSettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)
    remote: RemoteSettings = Field(default_factory=RemoteSettings)
    monitor: MonitorSettings = Field(default_factory=MonitorSettings)
    memory: MemorySettings = Field(default_factory=MemorySettings)
    system: SystemSettings = Field(default_factory=SystemSettings)
    backup: BackupSettings = Field(default_factory=BackupSettings)
    updates: UpdateSettings = Field(default_factory=UpdateSettings)
    appearance: AppearanceSettings = Field(default_factory=AppearanceSettings)
    plugins: PluginSettings = Field(default_factory=PluginSettings)


# Environment overrides: JARVIS_<SECTION>__<KEY>=value (e.g. JARVIS_AI__MODEL=gpt-5)
ENV_PREFIX = "JARVIS_"


def deep_merge(base: dict, patch: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k not in _REPLACE_DICT_KEYS:
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


# Dict-valued settings that should be replaced wholesale rather than merged
# (so the user can remove entries).
_REPLACE_DICT_KEYS = {"app_aliases"}


def _coerce_env(raw: str) -> Any:
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return raw


def _sanitize(data: dict) -> Settings:
    """Validate section by section so one bad value doesn't reset everything."""
    clean: dict[str, Any] = {}
    for name, field in Settings.model_fields.items():
        if name not in data:
            continue
        value = data[name]
        if name == "version":
            clean[name] = value if isinstance(value, int) else 1
            continue
        model = field.annotation
        try:
            clean[name] = model.model_validate(value)  # type: ignore[union-attr]
        except ValidationError as exc:
            # Keep valid keys of the section, drop the invalid ones.
            good = {}
            bad_keys = {str(e["loc"][0]) for e in exc.errors() if e.get("loc")}
            if isinstance(value, dict):
                good = {k: v for k, v in value.items() if k not in bad_keys}
            log.warning("invalid settings in section %s: %s (reverted to defaults)", name, sorted(bad_keys))
            try:
                clean[name] = model.model_validate(good)  # type: ignore[union-attr]
            except ValidationError:
                clean[name] = model()  # type: ignore[operator]
    return Settings(**clean)


class SettingsManager:
    """Thread-safe settings holder with atomic persistence and change hooks."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        self._listeners: list[Callable[[Settings, Settings], None]] = []
        self._settings = self._load()

    def _load(self) -> Settings:
        data: dict[str, Any] = {}
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text("utf-8"))
                if not isinstance(data, dict):
                    data = {}
            except (OSError, ValueError) as exc:
                log.error("settings file unreadable (%s); using defaults and keeping a copy", exc)
                try:
                    self.path.rename(self.path.with_suffix(".corrupt.json"))
                except OSError:
                    pass
                data = {}
        # Environment overrides
        for key, raw in os.environ.items():
            if not key.startswith(ENV_PREFIX) or "__" not in key:
                continue
            section, _, field = key[len(ENV_PREFIX):].lower().partition("__")
            if section in Settings.model_fields and field:
                data.setdefault(section, {})
                if isinstance(data[section], dict):
                    data[section][field] = _coerce_env(raw)
        settings = _sanitize(data)
        return settings

    @property
    def current(self) -> Settings:
        with self._lock:
            return self._settings

    def as_dict(self) -> dict[str, Any]:
        return self.current.model_dump(mode="json")

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._settings.model_dump(mode="json"), indent=2), "utf-8")
            os.replace(tmp, self.path)

    def update(self, patch: dict[str, Any]) -> Settings:
        """Deep-merge ``patch`` and validate strictly (raises on invalid values)."""
        with self._lock:
            old = self._settings
            merged = deep_merge(old.model_dump(mode="json"), patch)
            new = Settings.model_validate(merged)
            self._settings = new
            self.save()
        for cb in list(self._listeners):
            try:
                cb(old, new)
            except Exception:  # pragma: no cover - listener bugs must not break saves
                log.exception("settings listener failed")
        return new

    def on_change(self, cb: Callable[[Settings, Settings], None]) -> None:
        self._listeners.append(cb)


def settings_schema() -> dict[str, Any]:
    return Settings.model_json_schema()
