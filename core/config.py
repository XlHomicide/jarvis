"""Central configuration for JARVIS.

Values come from (lowest to highest priority):
  1. defaults below
  2. ~/.config/jarvis-core/jarvis.env  (or the repo .env during development)
  3. process environment
  4. encrypted secrets stored in the database (set from the Settings UI)

API keys are never stored in the repository.
"""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
VERSION = (ROOT_DIR / "VERSION").read_text().strip() if (ROOT_DIR / "VERSION").exists() else "0.0.0"

CONFIG_DIR = Path(os.environ.get("JARVIS_CONFIG_DIR", Path.home() / ".config" / "jarvis-core"))
DATA_DIR = Path(os.environ.get("JARVIS_DATA_DIR", Path.home() / ".local" / "share" / "jarvis-core"))

for _env in (CONFIG_DIR / "jarvis.env", ROOT_DIR / ".env"):
    if _env.exists():
        load_dotenv(_env, override=False)


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def _ensure_secret_file(path: Path, nbytes: int = 48) -> str:
    """Create (once) a random secret readable only by the owner."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(secrets.token_urlsafe(nbytes))
        path.chmod(0o600)
    return path.read_text().strip()


@dataclass
class Settings:
    host: str = field(default_factory=lambda: _env("JARVIS_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: int(_env("JARVIS_PORT", "8777")))
    public_base_url: str = field(default_factory=lambda: _env("JARVIS_PUBLIC_URL", ""))

    openai_api_key: str = field(default_factory=lambda: _env("OPENAI_API_KEY"))
    openai_model: str = field(default_factory=lambda: _env("OPENAI_MODEL", "gpt-4.1-mini"))
    openai_research_model: str = field(default_factory=lambda: _env("OPENAI_RESEARCH_MODEL", "gpt-4.1-mini"))

    fish_api_key: str = field(default_factory=lambda: _env("FISH_AUDIO_API_KEY"))
    fish_voice_id: str = field(default_factory=lambda: _env("FISH_AUDIO_VOICE_ID"))
    fish_tts_model: str = field(default_factory=lambda: _env("FISH_AUDIO_MODEL", "s2.1-pro-free"))

    twilio_account_sid: str = field(default_factory=lambda: _env("TWILIO_ACCOUNT_SID"))
    twilio_auth_token: str = field(default_factory=lambda: _env("TWILIO_AUTH_TOKEN"))
    twilio_from_number: str = field(default_factory=lambda: _env("TWILIO_FROM_NUMBER"))
    owner_phone_number: str = field(default_factory=lambda: _env("JARVIS_OWNER_PHONE"))

    imap_host: str = field(default_factory=lambda: _env("JARVIS_IMAP_HOST"))
    imap_user: str = field(default_factory=lambda: _env("JARVIS_IMAP_USER"))
    imap_password: str = field(default_factory=lambda: _env("JARVIS_IMAP_PASSWORD"))

    data_dir: Path = DATA_DIR
    config_dir: Path = CONFIG_DIR

    @property
    def db_path(self) -> Path:
        return self.data_dir / "jarvis.db"

    @property
    def jwt_secret(self) -> str:
        return _ensure_secret_file(self.config_dir / "jwt.secret")

    @property
    def desktop_token_path(self) -> Path:
        return self.config_dir / "desktop.token"

    @property
    def desktop_token(self) -> str:
        return _ensure_secret_file(self.desktop_token_path, 32)

    @property
    def fernet_key_path(self) -> Path:
        return self.config_dir / "secrets.key"

    @property
    def recycle_dir(self) -> Path:
        return self.data_dir / "recycle"

    @property
    def backup_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def audio_dir(self) -> Path:
        return self.data_dir / "audio"


settings = Settings()
for _d in (settings.data_dir, settings.config_dir, settings.recycle_dir, settings.backup_dir,
           settings.log_dir, settings.audio_dir):
    _d.mkdir(parents=True, exist_ok=True)
try:
    settings.config_dir.chmod(0o700)
except OSError:
    pass


SECRET_KEYS = {
    "openai_api_key", "fish_api_key", "fish_voice_id", "twilio_account_sid", "twilio_auth_token",
    "twilio_from_number", "owner_phone_number", "imap_host", "imap_user", "imap_password", "openai_model",
    "anthropic_api_key", "gemini_api_key", "custom_ai_api_key",
    "openrouter_api_key", "deepseek_api_key", "groq_api_key", "mistral_api_key", "finnhub_api_key",
}
PROVIDER_KEY_PREFIX = "provider_key."          # keys of providers the owner adds (stored encrypted like the built-in ones)


def get(name: str) -> str:
    """Resolve a setting, preferring values saved from the UI (encrypted in the DB)."""
    if name in SECRET_KEYS or name.startswith(PROVIDER_KEY_PREFIX):
        from security.secrets import secret_store  # lazy import: avoids cycle
        value = secret_store.get(name)
        if value:
            return value
    return str(getattr(settings, name, "") or "")
