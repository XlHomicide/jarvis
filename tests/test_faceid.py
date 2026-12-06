"""Face ID approvals: real WebAuthn verification against a software authenticator (P-256, spec-conformant data).
Enrolment needs the desktop code; privileged approvals from the iPhone need a fresh, request-bound Face ID check."""
import base64
import hashlib
import json
import os
import struct

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from core.orchestration.registry import Registry
import core.orchestration.registry as regmod
from database.db import db
from security import auth, faceid

TAILNET = "kali.example.ts.net"
ORIGIN = f"https://{TAILNET}"


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class SoftAuthenticator:
    """Minimal platform authenticator: 'none' attestation, user verified (= Face ID passed) unless told otherwise."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cred_id = os.urandom(32)
        self.count = 0

    def _cose(self):
        n = self.key.public_key().public_numbers()
        return cbor2.dumps({1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")})

    def create(self, options, origin=ORIGIN):
        o = json.loads(options)
        cdj = json.dumps({"type": "webauthn.create", "challenge": o["challenge"], "origin": origin}).encode()
        auth_data = (hashlib.sha256(o["rp"]["id"].encode()).digest() + bytes([0x45]) + struct.pack(">I", self.count)
                     + b"\0" * 16 + struct.pack(">H", len(self.cred_id)) + self.cred_id + self._cose())
        att = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        return {"id": b64u(self.cred_id), "rawId": b64u(self.cred_id), "type": "public-key",
                "response": {"clientDataJSON": b64u(cdj), "attestationObject": b64u(att)}, "clientExtensionResults": {}}

    def get(self, options, origin=ORIGIN, verified=True, rp_id=TAILNET, challenge=None):
        o = json.loads(options)
        self.count += 1
        cdj = json.dumps({"type": "webauthn.get", "challenge": challenge or o["challenge"], "origin": origin}).encode()
        flags = 0x05 if verified else 0x01
        auth_data = hashlib.sha256(rp_id.encode()).digest() + bytes([flags]) + struct.pack(">I", self.count)
        sig = self.key.sign(auth_data + hashlib.sha256(cdj).digest(), ec.ECDSA(hashes.SHA256()))
        return {"id": b64u(self.cred_id), "rawId": b64u(self.cred_id), "type": "public-key",
                "response": {"clientDataJSON": b64u(cdj), "authenticatorData": b64u(auth_data), "signature": b64u(sig)},
                "clientExtensionResults": {}}


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("JARVIS_FACEID_TAILNET", TAILNET)
    faceid.reset_for_tests()
    faceid._schema()
    db.execute("DELETE FROM webauthn_credentials")
    from backend.services import kv
    kv.set("faceid_failures", {})
    db.execute("UPDATE approvals SET status='rejected' WHERE status='pending'")
    r = Registry()
    r.agent("t", "Test", "test")
    ran = []

    @r.tool("t", "root_thing", "privileged", risk="dangerous", local_approval_only=lambda a: True)
    def root_thing(a):
        ran.append(1)
        return "done as root"
    monkeypatch.setattr(regmod, "registry", r)
    from backend.api.app import app  # noqa: F401  (load the app before its routers)
    import backend.api.faceid_routes as fr
    import backend.api.app as appmod
    monkeypatch.setattr(fr, "registry", r)
    monkeypatch.setattr(appmod, "registry", r)
    if not db.one("SELECT 1 FROM users WHERE username='remoteowner'"):
        auth.create_user("remoteowner", "remote-password-123")
    from backend.api.app import app
    from core.config import settings
    phone = TestClient(app, client=("100.64.0.9", 5000), headers={"Origin": ORIGIN,
                       "Authorization": f"Bearer {auth.issue_token('remoteowner', 'owner', 'remote')}"})
    desk = TestClient(app, client=("127.0.0.1", 5000), headers={"Authorization": f"Bearer {settings.desktop_token}"})
    yield r, ran, phone, desk
    faceid.reset_for_tests()


def enrol(phone, desk, a=None):
    a = a or SoftAuthenticator()
    code = desk.post("/api/faceid/enrol-code").json()["code"]
    opts = phone.post("/api/faceid/register/options", json={"code": code}).json()["options"]
    assert phone.post("/api/faceid/register/verify", json={"credential": a.create(opts), "name": "Test iPhone"}).status_code == 200
    return a


def test_enrol_needs_desktop_code(env):
    r, ran, phone, desk = env
    assert phone.post("/api/faceid/enrol-code").status_code == 403                 # the phone cannot make its own code
    assert phone.post("/api/faceid/register/options", json={"code": "123456"}).status_code == 400
    a = enrol(phone, desk)
    devs = phone.get("/api/faceid").json()["devices"]
    assert [d["name"] for d in devs] == ["Test iPhone"] and phone.get("/api/faceid").json()["secure_origin"]
    assert phone.delete(f"/api/faceid/devices/{devs[0]['id']}").status_code == 403   # removing: desktop only


def test_code_is_single_use_and_limited(env):
    r, ran, phone, desk = env
    code = desk.post("/api/faceid/enrol-code").json()["code"]
    for _ in range(4):
        assert phone.post("/api/faceid/register/options", json={"code": "000000" if code != "000000" else "111111"}).status_code == 400
    assert phone.post("/api/faceid/register/options", json={"code": "999999" if code != "999999" else "888888"}).status_code == 400
    assert "No valid code" in phone.post("/api/faceid/register/options", json={"code": code}).json()["detail"]


def test_privileged_approval_with_face_id(env):
    r, ran, phone, desk = env
    a = enrol(phone, desk)
    aid = r.execute("root_thing", {}, auth.Principal(username="remoteowner", client="remote"))["approval_id"]
    assert phone.post(f"/api/approvals/{aid}", json={"approve": True}).status_code == 403   # plain button: refused
    assert r.pending()[0]["privileged"] is True
    opts = phone.post(f"/api/faceid/approve/{aid}/options").json()["options"]
    res = phone.post(f"/api/faceid/approve/{aid}", json={"credential": a.get(opts)})
    assert res.status_code == 200 and res.json()["result"]["ok"] and ran == [1]
    assert r.get_approval(aid)["decided_via"] == "faceid"


def test_face_id_rejects_unverified_replayed_or_wrong_request(env):
    r, ran, phone, desk = env
    a = enrol(phone, desk)
    p = auth.Principal(username="remoteowner", client="remote")
    a1, a2 = r.execute("root_thing", {}, p)["approval_id"], r.execute("root_thing", {}, p)["approval_id"]
    opts = phone.post(f"/api/faceid/approve/{a1}/options").json()["options"]
    assert phone.post(f"/api/faceid/approve/{a1}", json={"credential": a.get(opts, verified=False)}).status_code == 403  # no Face ID
    opts = phone.post(f"/api/faceid/approve/{a1}/options").json()["options"]
    assert phone.post(f"/api/faceid/approve/{a2}", json={"credential": a.get(opts)}).status_code == 403   # bound to #a1
    opts = phone.post(f"/api/faceid/approve/{a1}/options").json()["options"]
    cred = a.get(opts)
    assert phone.post(f"/api/faceid/approve/{a1}", json={"credential": cred}).status_code == 200
    assert phone.post(f"/api/faceid/approve/{a2}", json={"credential": cred}).status_code == 403          # replay
    stranger = SoftAuthenticator()
    opts = phone.post(f"/api/faceid/approve/{a2}/options").json()["options"]
    assert phone.post(f"/api/faceid/approve/{a2}", json={"credential": stranger.get(opts)}).status_code == 403
    assert ran == [1]


def test_lockout_after_failures(env):
    r, ran, phone, desk = env
    a = enrol(phone, desk)
    aid = r.execute("root_thing", {}, auth.Principal(username="remoteowner", client="remote"))["approval_id"]
    for _ in range(faceid.FAIL_LIMIT):
        opts = phone.post(f"/api/faceid/approve/{aid}/options").json()["options"]
        phone.post(f"/api/faceid/approve/{aid}", json={"credential": a.get(opts, verified=False)})
    res = phone.post(f"/api/faceid/approve/{aid}/options")
    assert res.status_code == 400 and "locked" in res.json()["detail"] and ran == []


def test_wrong_origin_refused(env):
    r, ran, phone, desk = env
    code = desk.post("/api/faceid/enrol-code").json()["code"]
    res = phone.post("/api/faceid/register/options", json={"code": code}, headers={"Origin": "https://evil.example"})
    assert res.status_code == 400 and "only works from" in res.json()["detail"]


def test_typed_approve_still_cannot_do_privileged_from_phone(env):
    r, ran, phone, desk = env
    from core.intelligence import approval_commands as ac
    r.execute("root_thing", {}, auth.Principal(username="remoteowner", client="remote"))
    reply = ac.handle("approve", auth.Principal(username="remoteowner", client="remote"), "remote", voice=False)
    assert "Face ID" in reply and ran == []


def test_failed_tailnet_lookup_is_retried(monkeypatch):
    from security import faceid as fid
    import subprocess as sp
    fid._tailnet.clear(); fid._tailnet_retry[0] = 0.0
    outs = [sp.TimeoutExpired("tailscale", 20), type("P", (), {"stdout": '{"CertDomains": ["kali.example.ts.net"]}'})()]

    def run(*a, **k):
        o = outs.pop(0)
        if isinstance(o, Exception):
            raise o
        return o
    monkeypatch.setattr(fid.subprocess, "run", run)
    assert fid.tailnet_name() is None
    fid._tailnet_retry[0] = 0.0                       # 30 s later
    assert fid.tailnet_name() == "kali.example.ts.net"
    fid.reset_for_tests()
