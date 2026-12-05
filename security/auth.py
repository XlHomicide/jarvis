"""Authentication: Argon2 password hashing, JWT sessions and the local desktop token.

Clients and their trust level:
  * ``desktop`` – the Electron app on this machine. Authenticates with a random
    token stored in ~/.config/jarvis-core/desktop.token (0600) and is only
    accepted from loopback addresses.
  * ``remote``  – the web app (iPhone, other devices). Username + password →
    short-lived JWT. Remote sessions get a restricted permission profile.
"""
from __future__ import annotations

import hmac
import time
import uuid
from dataclasses import dataclass

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from core.config import settings
from database.db import db, now

_ph = PasswordHasher()
TOKEN_TTL = 60 * 60 * 24 * 7  # 7 days
MAX_FAILED = 5
LOCKOUT_WINDOW = 15 * 60
LOOPBACK = {"127.0.0.1", "::1", "localhost"}


@dataclass
class Principal:
    username: str
    client: str  # "desktop" | "remote" | "system"
    role: str = "owner"
    jti: str | None = None

    @property
    def is_local(self) -> bool:
        return self.client in ("desktop", "system")


SYSTEM = Principal(username="jarvis", client="system")


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return _ph.verify(hashed, pw)
    except (VerifyMismatchError, InvalidHashError):
        return False


def user_count() -> int:
    return db.one("SELECT COUNT(*) AS n FROM users")["n"]


def create_user(username: str, password: str, role: str = "owner") -> int:
    if len(password) < 10:
        raise ValueError("Password must be at least 10 characters")
    if not username.isidentifier() and not username.replace("-", "").replace(".", "").isalnum():
        raise ValueError("Username may contain letters, digits, '.', '-' and '_'")
    return db.insert("users", username=username, password_hash=hash_password(password), role=role, created_at=now())


def set_password(username: str, password: str) -> None:
    if len(password) < 10:
        raise ValueError("Password must be at least 10 characters")
    db.execute("UPDATE users SET password_hash=? WHERE username=?", (hash_password(password), username))


def _locked_out(username: str, ip: str) -> bool:
    since = now() - LOCKOUT_WINDOW
    row = db.one(
        "SELECT COUNT(*) AS n FROM login_attempts WHERE ok=0 AND ts>? AND (username=? OR ip=?)",
        (since, username, ip),
    )
    return row["n"] >= MAX_FAILED


def login(username: str, password: str, ip: str) -> str:
    if _locked_out(username, ip):
        raise PermissionError("Too many failed attempts. Try again in 15 minutes.")
    user = db.one("SELECT * FROM users WHERE username=?", (username,))
    ok = bool(user and verify_password(password, user["password_hash"]))
    db.insert("login_attempts", username=username, ip=ip, ok=int(ok), ts=now())
    if not ok:
        time.sleep(0.5)
        raise PermissionError("Invalid username or password")
    db.execute("UPDATE users SET last_login=? WHERE id=?", (now(), user["id"]))
    return issue_token(user["username"], user["role"])


def issue_token(username: str, role: str, client: str = "remote") -> str:
    t = int(time.time())
    payload = {"sub": username, "role": role, "client": client, "iat": t, "exp": t + TOKEN_TTL, "jti": uuid.uuid4().hex}
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def revoke(jti: str) -> None:
    db.execute("INSERT OR IGNORE INTO revoked_tokens(jti, revoked_at) VALUES(?,?)", (jti, now()))


def authenticate(token: str | None, client_ip: str) -> Principal | None:
    if not token:
        return None
    if hmac.compare_digest(token, settings.desktop_token):
        if client_ip in LOOPBACK:
            return Principal(username="owner", client="desktop")
        return None  # desktop token is never valid from the network
    try:
        data = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    if db.one("SELECT 1 FROM revoked_tokens WHERE jti=?", (data.get("jti"),)):
        return None
    if not db.one("SELECT 1 FROM users WHERE username=?", (data["sub"],)):
        return None
    return Principal(username=data["sub"], client="remote", role=data.get("role", "owner"), jti=data.get("jti"))
