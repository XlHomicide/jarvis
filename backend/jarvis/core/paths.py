"""Filesystem locations used by JARVIS.

Runtime data (database, logs, backups, secrets) lives in ``JARVIS_HOME``
(default ``~/.local/share/jarvis``) so the source tree stays clean and the
data directory can be pointed at USB/persistence storage if desired.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

INSTALL_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = INSTALL_ROOT / "backend"
PACKAGE_ROOT = BACKEND_ROOT / "jarvis"
FRONTEND_DIR = INSTALL_ROOT / "frontend"
BUILTIN_PLUGINS_DIR = INSTALL_ROOT / "plugins"
MIGRATIONS_DIR = PACKAGE_ROOT / "core" / "migrations"


def default_home() -> Path:
    env = os.environ.get("JARVIS_HOME")
    if env:
        return Path(env).expanduser().resolve()
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "share"
    return (base / "jarvis").resolve()


@dataclass(frozen=True)
class Paths:
    home: Path

    @property
    def db(self) -> Path:
        return self.home / "jarvis.db"

    @property
    def settings(self) -> Path:
        return self.home / "settings.json"

    @property
    def logs(self) -> Path:
        return self.home / "logs"

    @property
    def bot_logs(self) -> Path:
        return self.home / "logs" / "bots"

    @property
    def backups(self) -> Path:
        return self.home / "backups"

    @property
    def file_backups(self) -> Path:
        return self.home / "backups" / "files"

    @property
    def secrets(self) -> Path:
        return self.home / "secrets"

    @property
    def owner_token(self) -> Path:
        return self.home / "secrets" / "owner.token"

    @property
    def models(self) -> Path:
        return self.home / "models"

    @property
    def screenshots(self) -> Path:
        return self.home / "screenshots"

    @property
    def user_plugins(self) -> Path:
        return self.home / "plugins"

    @property
    def tls(self) -> Path:
        return self.home / "secrets" / "tls"

    @property
    def tmp(self) -> Path:
        return self.home / "tmp"

    @property
    def env_file(self) -> Path:
        return self.home / ".env"

    def ensure(self) -> None:
        for p in (self.home, self.logs, self.bot_logs, self.backups, self.file_backups,
                  self.models, self.screenshots, self.user_plugins, self.tmp):
            p.mkdir(parents=True, exist_ok=True)
        self.secrets.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.secrets, 0o700)
        except OSError:
            pass


def get_paths(home: Path | None = None) -> Paths:
    return Paths(home=(home or default_home()))
