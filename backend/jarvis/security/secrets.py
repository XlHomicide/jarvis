"""Secret detection, log redaction and the encrypted credential store.

* ``redact(text)`` masks API keys / tokens / passwords before anything is
  logged, stored in memory or sent to the UI.
* ``contains_secret(text)`` is used to refuse storing credentials in ordinary
  memory.
* ``CredentialStore`` keeps secrets encrypted (Fernet / AES-128-CBC + HMAC)
  in ``JARVIS_HOME/secrets/credentials.enc``; the key file is chmod 600 and is
  never included in backups.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any

log = logging.getLogger("jarvis.secrets")

_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("openai_key", re.compile(r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{20,}")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})")),
    ("discord_token", re.compile(r"\b[MNO][A-Za-z\d_\-]{23,27}\.[A-Za-z\d_\-]{6}\.[A-Za-z\d_\-]{27,40}\b")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}")),
    ("aws_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("google_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----")),
    ("bearer", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9_\-\.=]{16,}")),
    ("jarvis_token", re.compile(r"\bjv[od]_[A-Za-z0-9_\-]{20,}")),
]

_ASSIGNMENT = re.compile(
    r"(?i)\b([A-Z0-9_\-]*(?:password|passwd|pwd|secret|token|api[_\-]?key|apikey|auth[_\-]?key|"
    r"client[_\-]?secret|private[_\-]?key|access[_\-]?key))(\s*[:=]\s*|\s+is\s+)([\"']?)([^\s\"',;]{4,})"
)


def redact(text: Any) -> Any:
    if not isinstance(text, str) or not text:
        return text
    out = text
    for _, pat in _SECRET_PATTERNS:
        out = pat.sub(lambda m: _mask(m.group(0)), out)
    out = _ASSIGNMENT.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}[REDACTED]", out)
    return out


def _mask(value: str) -> str:
    if len(value) <= 8:
        return "[REDACTED]"
    return f"{value[:4]}…[REDACTED]"


def find_secrets(text: str) -> list[str]:
    found = [name for name, pat in _SECRET_PATTERNS if pat.search(text or "")]
    if _ASSIGNMENT.search(text or ""):
        found.append("credential_assignment")
    return found


def contains_secret(text: str) -> bool:
    return bool(find_secrets(text))


def redact_obj(obj: Any, depth: int = 0) -> Any:
    """Recursively redact strings inside JSON-like structures."""
    if depth > 12:
        return obj
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if isinstance(k, str) and re.search(r"(?i)(password|secret|token|api[_-]?key)$", k) and isinstance(v, str) and v:
                out[k] = "[REDACTED]"
            else:
                out[k] = redact_obj(v, depth + 1)
        return out
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v, depth + 1) for v in obj]
    return obj


SENSITIVE_ENV = re.compile(r"(?i)(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|COOKIE|SESSION)")


def sanitized_env(base: dict[str, str] | None = None, keep: set[str] | None = None) -> dict[str, str]:
    """Environment for child processes with JARVIS' own secrets removed."""
    env = dict(base if base is not None else os.environ)
    keep = keep or set()
    for k in list(env):
        if k in keep:
            continue
        if SENSITIVE_ENV.search(k) and k not in {"SSH_AUTH_SOCK", "XAUTHORITY", "GPG_AGENT_INFO", "KEYTIMEOUT"}:
            env.pop(k, None)
    return env


def parse_env_file(path: Path) -> dict[str, str]:
    """Minimal .env parser (KEY=VALUE, optional quotes, # comments)."""
    out: dict[str, str] = {}
    try:
        lines = path.read_text("utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:]
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        elif " #" in val:
            val = val.split(" #", 1)[0].strip()
        if key:
            out[key] = val
    return out


class CredentialStore:
    """Encrypted key/value store for secrets."""

    def __init__(self, directory: Path):
        self.dir = directory
        self.dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.dir, 0o700)
        except OSError:
            pass
        self.key_path = self.dir / "master.key"
        self.data_path = self.dir / "credentials.enc"
        self._lock = threading.RLock()
        self._fernet = None
        self._cache: dict[str, str] | None = None
        self.available = True
        self.error = ""
        try:
            from cryptography.fernet import Fernet  # noqa: F401
        except Exception as exc:  # pragma: no cover - depends on system
            self.available = False
            self.error = f"cryptography package unavailable: {exc}"
            log.error(self.error)

    def _get_fernet(self):
        if self._fernet is not None:
            return self._fernet
        from cryptography.fernet import Fernet

        if not self.key_path.exists():
            key = Fernet.generate_key()
            fd = os.open(self.key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(key)
        key = self.key_path.read_bytes().strip()
        try:
            os.chmod(self.key_path, 0o600)
        except OSError:
            pass
        self._fernet = Fernet(key)
        return self._fernet

    def _load(self) -> dict[str, str]:
        if self._cache is not None:
            return self._cache
        if not self.available:
            self._cache = {}
            return self._cache
        if not self.data_path.exists():
            self._cache = {}
            return self._cache
        from cryptography.fernet import InvalidToken

        try:
            raw = self._get_fernet().decrypt(self.data_path.read_bytes())
            data = json.loads(raw.decode("utf-8"))
            self._cache = {str(k): str(v) for k, v in data.items()}
        except (InvalidToken, ValueError, OSError) as exc:
            log.error("credential store could not be decrypted: %s", type(exc).__name__)
            self.error = "credential store could not be decrypted (wrong key?)"
            self._cache = {}
        return self._cache

    def _save(self, data: dict[str, str]) -> None:
        token = self._get_fernet().encrypt(json.dumps(data).encode("utf-8"))
        tmp = self.data_path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(token)
        os.replace(tmp, self.data_path)
        self._cache = dict(data)

    def get(self, name: str, default: str | None = None) -> str | None:
        with self._lock:
            return self._load().get(name, default)

    def set(self, name: str, value: str) -> None:
        if not self.available:
            raise RuntimeError(self.error or "credential store unavailable")
        name = name.strip()
        if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,100}", name):
            raise ValueError("invalid credential name")
        with self._lock:
            data = dict(self._load())
            data[name] = value
            self._save(data)

    def delete(self, name: str) -> bool:
        with self._lock:
            data = dict(self._load())
            if name not in data:
                return False
            del data[name]
            self._save(data)
            return True

    def has(self, name: str) -> bool:
        return bool(self.get(name))

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            out = []
            for k, v in sorted(self._load().items()):
                hint = f"…{v[-4:]}" if len(v) >= 12 else "set"
                out.append({"name": k, "hint": hint, "length": len(v)})
            return out
