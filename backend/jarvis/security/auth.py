"""Authentication: owner token, device pairing/tokens, rate limiting.

* The **owner token** is generated at first start and stored chmod 600 in
  ``JARVIS_HOME/secrets/owner.token``. Only local processes running as the
  user can read it; the launcher passes it to the HUD window.
* **Devices** (e.g. an iPhone) pair with a short-lived single-use code shown
  in the HUD and receive their own revocable token with limited scopes.
  Only SHA-256 hashes of device tokens are stored.
* No request is trusted based on its source address — every API call and
  WebSocket must present a token.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from jarvis.core.db import Database

ALL_SCOPES = {"chat", "status", "control", "approve", "voice", "admin"}
OWNER_SCOPES = ALL_SCOPES | {"owner"}


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass
class Principal:
    kind: str  # owner | device
    id: str
    name: str
    scopes: set[str] = field(default_factory=set)

    @property
    def is_owner(self) -> bool:
        return self.kind == "owner"

    def has(self, scope: str) -> bool:
        return "owner" in self.scopes or scope in self.scopes


class AuthManager:
    def __init__(self, db: Database, token_path: Path):
        self.db = db
        self.token_path = token_path
        self._owner_token = self._load_or_create_owner_token()
        self._owner_hash = _hash(self._owner_token)
        self._pair_lock = threading.Lock()

    def _load_or_create_owner_token(self) -> str:
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        if self.token_path.exists():
            tok = self.token_path.read_text("utf-8").strip()
            if len(tok) >= 32:
                try:
                    os.chmod(self.token_path, 0o600)
                except OSError:
                    pass
                return tok
        tok = "jvo_" + secrets.token_urlsafe(32)
        fd = os.open(self.token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(tok)
        return tok

    @property
    def owner_token(self) -> str:
        return self._owner_token

    def rotate_owner_token(self) -> str:
        try:
            self.token_path.unlink()
        except FileNotFoundError:
            pass
        self._owner_token = self._load_or_create_owner_token()
        self._owner_hash = _hash(self._owner_token)
        return self._owner_token

    # ------------------------------------------------------------ verify
    def authenticate(self, token: str | None, ip: str = "", user_agent: str = "") -> Principal | None:
        if not token:
            return None
        token = token.strip()
        h = _hash(token)
        if hmac.compare_digest(h, self._owner_hash):
            return Principal(kind="owner", id="owner", name="Owner", scopes=set(OWNER_SCOPES))
        if not token.startswith("jvd_"):
            return None
        row = self.db.query_one("SELECT * FROM devices WHERE token_hash=? AND revoked=0", (h,))
        if not row:
            return None
        now = time.time()
        if not row.get("last_seen") or now - row["last_seen"] > 30:
            self.db.execute("UPDATE devices SET last_seen=?, last_ip=?, user_agent=? WHERE id=?",
                            (now, ip[:64], user_agent[:200], row["id"]))
        scopes = set(json.loads(row["scopes"] or "[]")) & ALL_SCOPES
        return Principal(kind="device", id=row["id"], name=row["name"], scopes=scopes)

    # ----------------------------------------------------------- pairing
    def create_pairing_code(self, ttl_s: int = 600) -> dict:
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        code = "".join(secrets.choice(alphabet) for _ in range(8))
        now = time.time()
        self.db.execute("DELETE FROM pairing_codes WHERE expires_at < ? OR used=1", (now,))
        self.db.execute("INSERT INTO pairing_codes(code_hash, created_at, expires_at) VALUES(?,?,?)",
                        (_hash(code), now, now + ttl_s))
        return {"code": f"{code[:4]}-{code[4:]}", "expires_at": now + ttl_s, "ttl_s": ttl_s}

    def complete_pairing(self, code: str, device_name: str, scopes: list[str], user_agent: str = "") -> dict | None:
        norm = code.replace("-", "").replace(" ", "").upper()
        if len(norm) != 8:
            return None
        now = time.time()
        with self._pair_lock:
            row = self.db.query_one("SELECT * FROM pairing_codes WHERE code_hash=?", (_hash(norm),))
            if not row or row["used"] or row["expires_at"] < now:
                return None
            self.db.execute("UPDATE pairing_codes SET used=1 WHERE code_hash=?", (row["code_hash"],))
        token = "jvd_" + secrets.token_urlsafe(32)
        dev_id = uuid.uuid4().hex[:12]
        clean_scopes = sorted(set(scopes) & (ALL_SCOPES - {"admin"}))
        name = (device_name or "Device").strip()[:60] or "Device"
        self.db.execute(
            "INSERT INTO devices(id, name, token_hash, scopes, created_at, last_seen, user_agent) VALUES(?,?,?,?,?,?,?)",
            (dev_id, name, _hash(token), json.dumps(clean_scopes), now, now, user_agent[:200]),
        )
        return {"device_id": dev_id, "token": token, "scopes": clean_scopes, "name": name}

    def list_devices(self) -> list[dict]:
        rows = self.db.query("SELECT id, name, scopes, created_at, last_seen, last_ip, user_agent, revoked FROM devices ORDER BY created_at DESC")
        for r in rows:
            r["scopes"] = json.loads(r["scopes"] or "[]")
        return rows

    def revoke_device(self, device_id: str) -> bool:
        cur = self.db.execute("UPDATE devices SET revoked=1 WHERE id=?", (device_id,))
        return cur.rowcount > 0

    def update_device_scopes(self, device_id: str, scopes: list[str]) -> bool:
        clean = sorted(set(scopes) & ALL_SCOPES)
        cur = self.db.execute("UPDATE devices SET scopes=? WHERE id=?", (json.dumps(clean), device_id))
        return cur.rowcount > 0


class RateLimiter:
    """Token-bucket rate limiter keyed by an arbitrary string."""

    def __init__(self, per_minute: int, burst: int | None = None):
        self.rate = per_minute / 60.0
        self.capacity = float(burst or max(5, per_minute // 3))
        self._buckets: dict[str, list[float]] = defaultdict(lambda: [self.capacity, time.monotonic()])
        self._lock = threading.Lock()

    def configure(self, per_minute: int) -> None:
        self.rate = per_minute / 60.0
        self.capacity = float(max(5, per_minute // 3))

    def allow(self, key: str, cost: float = 1.0) -> bool:
        now = time.monotonic()
        with self._lock:
            tokens, last = self._buckets[key]
            tokens = min(self.capacity, tokens + (now - last) * self.rate)
            if tokens >= cost:
                self._buckets[key] = [tokens - cost, now]
                return True
            self._buckets[key] = [tokens, now]
            if len(self._buckets) > 10000:
                self._buckets.clear()
            return False
