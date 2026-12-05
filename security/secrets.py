"""Encrypted credential storage.

Secrets entered in the Settings UI (API keys, phone numbers, IMAP password…) are
encrypted with a Fernet key kept in ~/.config/jarvis-core/secrets.key (mode 0600)
and stored in the ``secrets`` table. The key never enters the repository.
"""
from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

from core.config import settings
from database.db import db, now


class SecretStore:
    def __init__(self) -> None:
        self._fernet: Fernet | None = None

    @property
    def fernet(self) -> Fernet:
        if self._fernet is None:
            path = settings.fernet_key_path
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(Fernet.generate_key())
                path.chmod(0o600)
            self._fernet = Fernet(path.read_bytes().strip())
        return self._fernet

    def set(self, key: str, value: str) -> None:
        if not value:
            db.execute("DELETE FROM secrets WHERE key=?", (key,))
            return
        token = self.fernet.encrypt(value.encode())
        db.execute(
            "INSERT INTO secrets(key, value, updated_at) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, token, now()),
        )

    def get(self, key: str) -> str:
        try:
            row = db.one("SELECT value FROM secrets WHERE key=?", (key,))
        except Exception:
            return ""
        if not row:
            return ""
        try:
            return self.fernet.decrypt(row["value"]).decode()
        except InvalidToken:
            return ""

    def configured(self) -> dict[str, bool]:
        from core.config import SECRET_KEYS, settings as s
        return {k: bool(self.get(k) or getattr(s, k, "")) for k in sorted(SECRET_KEYS)}


secret_store = SecretStore()


def mask(value: str) -> str:
    if not value:
        return ""
    return value[:3] + "…" + value[-4:] if len(value) > 10 else "••••"
