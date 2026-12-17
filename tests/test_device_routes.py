"""End-to-end: the real /api/devices HTTP endpoints a companion script talks to – pair, get approved,
authenticate with its own token, and run a real job round trip, exactly as companion/jarvis_companion.py does."""
import hashlib

from fastapi.testclient import TestClient

from backend.api.app import app
from core.config import settings
from database.db import db

H = {"Authorization": f"Bearer {settings.desktop_token}"}


def client():
    return TestClient(app, client=("127.0.0.1", 5000))


def test_pair_approve_authenticate_and_run_a_job_over_http():
    db.execute("UPDATE approvals SET status='rejected' WHERE status='pending'")
    token = "companion-secret-123"
    with client() as c:
        r = c.post("/api/devices/pair/start", json={
            "name": "http-test-device", "os": "Linux", "arch": "x86_64", "python_version": "3.12.0",
            "token_hash": hashlib.sha256(token.encode()).hexdigest(),
        })
        assert r.status_code == 200, r.text
        device_id, approval_id = r.json()["device_id"], r.json()["approval_id"]

        assert c.get(f"/api/devices/pair/{device_id}/status").json()["status"] == "pending"
        # the device cannot authenticate while pairing is pending, even with the right token
        assert c.get(f"/api/devices/jobs?device_id={device_id}", headers={"Authorization": f"Bearer {token}"}).status_code == 401

        decided = c.post(f"/api/approvals/{approval_id}", json={"approve": True}, headers=H)
        assert decided.status_code == 200, decided.text
        assert c.get(f"/api/devices/pair/{device_id}/status").json()["status"] == "active"

        DH = {"Authorization": f"Bearer {token}"}
        assert c.get(f"/api/devices/jobs?device_id={device_id}", headers=DH).json() == {}  # nothing queued yet

        from core import devices
        job = devices.dispatch(device_id, "shell", "echo hi", timeout=5)

        got = c.get(f"/api/devices/jobs?device_id={device_id}", headers=DH).json()
        assert got["id"] == job["id"] and got["status"] == "claimed"

        done = c.post(f"/api/devices/jobs/{job['id']}/complete?device_id={device_id}",
                       json={"result": {"stdout": "hi\n", "exit_code": 0}}, headers=DH)
        assert done.status_code == 200, done.text
        assert done.json()["status"] == "done"

        listed = c.get("/api/devices", headers=H).json()
        assert any(d["device_id"] == device_id and d["status"] == "active" for d in listed)
        assert all("token_hash" not in d for d in listed)  # never exposed over the API


def test_list_and_revoke_require_owner_auth():
    """GET /api/devices and POST /{id}/revoke list/control every paired device – they must never be reachable
    without a real JARVIS session (they used to have no auth dependency at all)."""
    with client() as c:
        assert c.get("/api/devices").status_code == 401
        assert c.post("/api/devices/some-id/revoke").status_code == 401
        assert c.get("/api/devices", headers=H).status_code == 200


def test_wrong_device_token_is_rejected():
    db.execute("UPDATE approvals SET status='rejected' WHERE status='pending'")
    with client() as c:
        r = c.post("/api/devices/pair/start", json={
            "name": "wrong-token-device", "token_hash": hashlib.sha256(b"right").hexdigest(),
        })
        device_id, approval_id = r.json()["device_id"], r.json()["approval_id"]
        c.post(f"/api/approvals/{approval_id}", json={"approve": True}, headers=H)
        bad = c.get(f"/api/devices/jobs?device_id={device_id}", headers={"Authorization": "Bearer wrong"})
        assert bad.status_code == 401
