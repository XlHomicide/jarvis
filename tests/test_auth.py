import pytest

from core.config import settings
from security import auth


def test_password_rules_and_login():
    with pytest.raises(ValueError):
        auth.create_user("shorty", "short")
    auth.create_user("alice", "correct-horse-battery")
    token = auth.login("alice", "correct-horse-battery", "10.0.0.5")
    p = auth.authenticate(token, "10.0.0.5")
    assert p and p.username == "alice" and p.client == "remote" and not p.is_local


def test_lockout_after_failures():
    auth.create_user("bob", "another-long-password")
    for _ in range(5):
        with pytest.raises(Exception):
            auth.login("bob", "wrong-password!!", "10.0.0.9")
    with pytest.raises(Exception):
        auth.login("bob", "another-long-password", "10.0.0.9")


def test_revoked_token_rejected():
    auth.create_user("carol", "yet-another-password")
    token = auth.login("carol", "yet-another-password", "10.0.0.7")
    p = auth.authenticate(token, "10.0.0.7")
    auth.revoke(p.jti)
    assert auth.authenticate(token, "10.0.0.7") is None


def test_desktop_token_only_from_loopback():
    tok = settings.desktop_token
    assert auth.authenticate(tok, "127.0.0.1").is_local
    assert auth.authenticate(tok, "192.168.1.20") is None
    assert auth.authenticate(tok, "proxied") is None


def test_garbage_token():
    assert auth.authenticate("not-a-token", "10.0.0.1") is None
    assert auth.authenticate(None, "127.0.0.1") is None
