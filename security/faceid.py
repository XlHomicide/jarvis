"""Face ID (WebAuthn passkeys) for approving privileged requests from the owner's iPhone.

* A device is added only with a one-time 6-digit code shown on the desktop app (valid 10 minutes, 5 tries), so a
  stolen iPhone session alone cannot enrol its own passkey.
* Approving a privileged request from the iPhone needs a fresh Face ID check (WebAuthn assertion with user
  verification required) bound to that one request: a single-use challenge, valid 2 minutes. The browser never sees a
  secret; the server keeps only each device's public key and signature counter.
* Five failed checks lock Face ID approvals for 15 minutes. Denying never needs Face ID.
* WebAuthn only runs on a secure origin: the tailnet HTTPS name (tailscale serve) – or localhost for tests. JARVIS is
  never exposed publicly for this.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import subprocess
import threading
import time
from urllib.parse import urlparse

from database.db import db, now

ENROL_TTL = 600
ENROL_TRIES = 5
CHALLENGE_TTL = 120
FAIL_LIMIT = 5
LOCK_S = 15 * 60

_lock = threading.Lock()
_enrol: dict = {}                          # {"hash": sha256(code), "expires": t, "tries": n}
_challenges: dict[str, dict] = {}          # challenge(b64url) -> {purpose, aid, user, expires, rp_id, origin}
_tailnet: list[str | None] = []


class FaceIDError(Exception):
    pass


def _schema() -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS webauthn_credentials (
        id INTEGER PRIMARY KEY, username TEXT NOT NULL, credential_id TEXT NOT NULL UNIQUE, public_key TEXT NOT NULL,
        sign_count INTEGER NOT NULL DEFAULT 0, name TEXT, rp_id TEXT NOT NULL, created_at REAL NOT NULL, last_used REAL)""")


_tailnet_retry: list[float] = [0.0]


def tailnet_name() -> str | None:
    """This computer's tailnet HTTPS name (e.g. kali.tailxxxx.ts.net), from Tailscale. A found name is cached; a failed
    lookup (Tailscale slow or down) is retried after 30 s instead of disabling Face ID until the next restart."""
    if _tailnet and _tailnet[0]:
        return _tailnet[0]
    if time.time() < _tailnet_retry[0]:
        return None
    name = None
    try:
        out = subprocess.run(["tailscale", "status", "--self", "--json"], capture_output=True, text=True, timeout=20)
        d = json.loads(out.stdout)
        certs = d.get("CertDomains") or []
        name = certs[0] if certs else (d.get("Self", {}).get("DNSName") or "").rstrip(".") or None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    _tailnet[:] = [name]
    if not name:
        _tailnet_retry[0] = time.time() + 30
    return name


def relying_party(origin: str | None) -> tuple[str, str]:
    """(rp_id, origin) for a request's Origin header – only the tailnet HTTPS name or localhost are accepted."""
    if not origin:
        raise FaceIDError("Face ID needs the JARVIS app opened from its secure address.")
    u = urlparse(origin)
    host = u.hostname or ""
    if host == "localhost" and u.scheme in ("http", "https"):
        return host, origin
    if u.scheme == "https" and host and host == tailnet_name():
        return host, origin
    raise FaceIDError(f"Face ID only works from https://{tailnet_name() or '<tailnet name>'} (the iPhone app), not {origin}.")


# ---------------------------------------------------------------- lockout
def _failures() -> dict:
    from backend.services import kv
    return kv.get("faceid_failures", {}) or {}


def locked_until(username: str) -> float | None:
    f = _failures().get(username) or {}
    until = f.get("locked_until") or 0
    return until if until > time.time() else None


def _failed(username: str) -> None:
    from backend.services import kv
    f = _failures()
    me = f.get(username) or {"count": 0}
    me["count"] = me.get("count", 0) + 1
    if me["count"] >= FAIL_LIMIT:
        me = {"count": 0, "locked_until": time.time() + LOCK_S}
    f[username] = me
    kv.set("faceid_failures", f)


def _succeeded(username: str) -> None:
    from backend.services import kv
    f = _failures()
    if username in f:
        f.pop(username)
        kv.set("faceid_failures", f)


# ---------------------------------------------------------------- devices
def devices() -> list[dict]:
    _schema()
    return db.query("SELECT id, username, name, rp_id, created_at, last_used FROM webauthn_credentials ORDER BY id")


def remove(dev_id: int) -> bool:
    _schema()
    return bool(db.execute("DELETE FROM webauthn_credentials WHERE id=?", (dev_id,)))


def new_enrol_code() -> dict:
    """Desktop only: a one-time code the owner types on the iPhone to add its Face ID."""
    code = f"{secrets.randbelow(1_000_000):06d}"
    with _lock:
        _enrol.clear()
        _enrol.update(hash=hashlib.sha256(code.encode()).hexdigest(), expires=time.time() + ENROL_TTL, tries=0)
    return {"code": code, "expires_in": ENROL_TTL}


def _take_code(code: str) -> None:
    with _lock:
        if not _enrol or time.time() > _enrol["expires"]:
            _enrol.clear()
            raise FaceIDError("No valid code – create one on the desktop app (Settings → Face ID).")
        _enrol["tries"] += 1
        ok = hmac.compare_digest(_enrol["hash"], hashlib.sha256((code or "").strip().encode()).hexdigest())
        if not ok:
            if _enrol["tries"] >= ENROL_TRIES:
                _enrol.clear()
                raise FaceIDError("Too many wrong codes – create a new one on the desktop app.")
            raise FaceIDError("Wrong code.")
        _enrol.clear()                          # single use


def _new_challenge(purpose: str, user: str, rp_id: str, origin: str, aid: int | None = None) -> bytes:
    ch = secrets.token_bytes(32)
    from webauthn.helpers import bytes_to_base64url
    with _lock:
        for k in [k for k, v in _challenges.items() if v["expires"] < time.time()]:
            _challenges.pop(k)
        _challenges[bytes_to_base64url(ch)] = {"purpose": purpose, "user": user, "rp_id": rp_id, "origin": origin,
                                               "aid": aid, "expires": time.time() + CHALLENGE_TTL}
    return ch


def _use_challenge(credential: dict, purpose: str, user: str, aid: int | None = None) -> tuple[bytes, dict]:
    from webauthn.helpers import base64url_to_bytes
    try:
        client = json.loads(base64url_to_bytes(credential["response"]["clientDataJSON"]))
        key = client["challenge"]
    except (KeyError, TypeError, ValueError):
        raise FaceIDError("Malformed Face ID response.") from None
    with _lock:
        c = _challenges.pop(key, None)         # single use, whatever the outcome
    if not c or c["expires"] < time.time() or c["purpose"] != purpose or c["user"] != user or c["aid"] != aid:
        raise FaceIDError("This Face ID request expired or does not match – try again.")
    return base64url_to_bytes(key), c


def register_options(user: str, code: str, origin: str | None) -> str:
    import webauthn
    from webauthn.helpers.structs import (AuthenticatorAttachment, AuthenticatorSelectionCriteria,
                                          PublicKeyCredentialDescriptor, ResidentKeyRequirement,
                                          UserVerificationRequirement)
    from webauthn.helpers import base64url_to_bytes
    _schema()
    rp_id, org = relying_party(origin)
    _take_code(code)
    existing = [PublicKeyCredentialDescriptor(id=base64url_to_bytes(r["credential_id"]))
                for r in db.query("SELECT credential_id FROM webauthn_credentials WHERE username=? AND rp_id=?", (user, rp_id))]
    opts = webauthn.generate_registration_options(
        rp_id=rp_id, rp_name="JARVIS", user_name=user, user_id=hashlib.sha256(user.encode()).digest()[:16],
        challenge=_new_challenge("register", user, rp_id, org),
        authenticator_selection=AuthenticatorSelectionCriteria(authenticator_attachment=AuthenticatorAttachment.PLATFORM,
                                                               resident_key=ResidentKeyRequirement.PREFERRED,
                                                               user_verification=UserVerificationRequirement.REQUIRED),
        exclude_credentials=existing)
    return webauthn.options_to_json(opts)


def register_verify(user: str, credential: dict, name: str) -> dict:
    import webauthn
    from webauthn.helpers import bytes_to_base64url
    _schema()
    challenge, c = _use_challenge(credential, "register", user)
    try:
        v = webauthn.verify_registration_response(credential=credential, expected_challenge=challenge,
                                                  expected_rp_id=c["rp_id"], expected_origin=c["origin"],
                                                  require_user_verification=True)
    except Exception as exc:
        raise FaceIDError(f"Face ID registration failed: {exc}") from None
    did = db.insert("webauthn_credentials", username=user, credential_id=bytes_to_base64url(v.credential_id),
                    public_key=bytes_to_base64url(v.credential_public_key), sign_count=v.sign_count,
                    name=(name or "iPhone")[:60], rp_id=c["rp_id"], created_at=now())
    return {"id": did, "name": (name or "iPhone")[:60]}


def approve_options(user: str, aid: int, origin: str | None) -> str:
    import webauthn
    from webauthn.helpers import base64url_to_bytes
    from webauthn.helpers.structs import PublicKeyCredentialDescriptor, UserVerificationRequirement
    _schema()
    if locked_until(user):
        raise FaceIDError("Face ID approvals are locked for a while after repeated failures.")
    rp_id, org = relying_party(origin)
    creds = db.query("SELECT credential_id FROM webauthn_credentials WHERE username=? AND rp_id=?", (user, rp_id))
    if not creds:
        raise FaceIDError("No Face ID device is set up for this account – add one in Settings → Face ID.")
    opts = webauthn.generate_authentication_options(
        rp_id=rp_id, challenge=_new_challenge("approve", user, rp_id, org, aid),
        allow_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(r["credential_id"])) for r in creds],
        user_verification=UserVerificationRequirement.REQUIRED)
    return webauthn.options_to_json(opts)


def verify_for_approval(user: str, aid: int, credential: dict) -> None:
    """Raises FaceIDError unless ``credential`` is a valid, user-verified (Face ID) assertion for this request."""
    import webauthn
    from webauthn.helpers import base64url_to_bytes
    _schema()
    if locked_until(user):
        raise FaceIDError("Face ID approvals are locked for a while after repeated failures.")
    try:
        challenge, c = _use_challenge(credential, "approve", user, aid)
        row = db.one("SELECT * FROM webauthn_credentials WHERE credential_id=? AND username=? AND rp_id=?",
                     (credential.get("id") or credential.get("rawId"), user, c["rp_id"]))
        if not row:
            raise FaceIDError("This Face ID device is not registered.")
        try:
            v = webauthn.verify_authentication_response(
                credential=credential, expected_challenge=challenge, expected_rp_id=c["rp_id"],
                expected_origin=c["origin"], credential_public_key=base64url_to_bytes(row["public_key"]),
                credential_current_sign_count=row["sign_count"], require_user_verification=True)
        except Exception as exc:
            raise FaceIDError(f"Face ID check failed: {exc}") from None
    except FaceIDError:
        _failed(user)
        raise
    db.execute("UPDATE webauthn_credentials SET sign_count=?, last_used=? WHERE id=?", (v.new_sign_count, now(), row["id"]))
    _succeeded(user)


def reset_for_tests() -> None:
    with _lock:
        _enrol.clear()
        _challenges.clear()
    _tailnet.clear()
    _tailnet_retry[0] = 0.0
    if os.environ.get("JARVIS_FACEID_TAILNET"):
        _tailnet.append(os.environ["JARVIS_FACEID_TAILNET"])
