"""Universal command execution: pairing is always owner-approved; a forbidden pattern is refused even from an
already-paired device; an unpaired device still needs a normal approval for a dangerous command."""
import hashlib
import threading
import time

import pytest

from core import devices
from core.orchestration.registry import registry
from database.db import db
from security.auth import Principal

OWNER = Principal(username="owner", client="desktop")


@pytest.fixture(autouse=True)
def _clean():
    db.execute("UPDATE approvals SET status='rejected' WHERE status='pending'")
    yield


def _pair(name="test-device") -> str:
    """Pair a device end to end, approving it as the desktop would, and return its device_id."""
    r = devices.start_pairing(name, "Linux", "x86_64", "3.12.0", hashlib.sha256(b"secret").hexdigest(), OWNER)
    registry.decide(r["approval_id"], True, OWNER)
    return r["device_id"]


def test_pairing_requires_owner_approval_and_activates_after_it():
    r = devices.start_pairing("laptop", "Linux", "x86_64", "3.12.0", hashlib.sha256(b"tok").hexdigest(), OWNER)
    assert devices.pairing_status(r["device_id"]) == "pending"
    assert not devices.is_active(r["device_id"])
    registry.decide(r["approval_id"], True, OWNER)
    assert devices.pairing_status(r["device_id"]) == "active"
    assert devices.is_active(r["device_id"])


def test_rejecting_the_approval_revokes_the_device():
    r = devices.start_pairing("rejected-device", "Linux", "x86_64", "3.12.0", hashlib.sha256(b"tok2").hexdigest(), OWNER)
    registry.decide(r["approval_id"], False, OWNER)
    assert devices.pairing_status(r["device_id"]) == "revoked"
    assert not devices.is_active(r["device_id"])


def test_authenticate_rejects_pending_or_wrong_token():
    r = devices.start_pairing("pending-device", "Linux", "x86_64", "3.12.0", hashlib.sha256(b"right").hexdigest(), OWNER)
    with pytest.raises(devices.DeviceError):
        devices.authenticate(r["device_id"], "right")  # still pending – no token works yet
    registry.decide(r["approval_id"], True, OWNER)
    with pytest.raises(devices.DeviceError):
        devices.authenticate(r["device_id"], "wrong")
    devices.authenticate(r["device_id"], "right")  # does not raise


def test_job_dispatch_claim_complete_round_trip():
    device_id = _pair("job-device")
    job = devices.dispatch(device_id, "shell", "echo hi", timeout=5)
    assert job["status"] == "queued"
    claimed = devices.claim_next(device_id)
    assert claimed["id"] == job["id"] and claimed["status"] == "claimed"
    assert devices.claim_next(device_id) is None  # already claimed, nothing else queued
    done = devices.complete(job["id"], device_id, result={"stdout": "hi\n", "exit_code": 0})
    assert done["status"] == "done" and done["result"]["stdout"] == "hi\n"


def test_progress_updates_live_output_without_finishing_the_job():
    device_id = _pair("progress-device")
    job = devices.dispatch(device_id, "shell", "echo hi", timeout=5)
    devices.claim_next(device_id)
    r = devices.progress(job["id"], device_id, "partial out\n", "")
    assert r["ok"] is True
    live = devices.get_job(job["id"])
    assert live["status"] == "claimed" and live["result"]["stdout"] == "partial out\n" and live["result"]["partial"] is True


def test_progress_is_ignored_once_the_job_is_done():
    device_id = _pair("progress-device-2")
    job = devices.dispatch(device_id, "shell", "echo hi", timeout=5)
    devices.claim_next(device_id)
    devices.complete(job["id"], device_id, result={"stdout": "hi\n", "exit_code": 0})
    r = devices.progress(job["id"], device_id, "late update\n", "")
    assert r["ok"] is False
    assert devices.get_job(job["id"])["result"]["stdout"] == "hi\n"  # not overwritten by the late ping


def test_progress_rejects_the_wrong_device():
    a, b = _pair("progress-a"), _pair("progress-b")
    job = devices.dispatch(a, "shell", "echo hi", timeout=5)
    devices.claim_next(a)
    with pytest.raises(devices.DeviceError):
        devices.progress(job["id"], b, "x", "")


def test_cancel_queued_only_cancels_matching_source_and_leaves_others_alone():
    device_id = _pair("cancel-queued-device")
    remote_job = devices.dispatch(device_id, "shell", "echo 1", timeout=5, source="remote")
    desktop_job = devices.dispatch(device_id, "shell", "echo 2", timeout=5, source="desktop")
    cancelled = devices.cancel_queued(source="remote")
    assert any(c["job_id"] == remote_job["id"] for c in cancelled)
    assert devices.get_job(remote_job["id"])["status"] == "cancelled"
    assert devices.get_job(desktop_job["id"])["status"] == "queued"  # untouched


def test_cancel_queued_never_touches_an_already_claimed_job():
    device_id = _pair("cancel-queued-device-2")
    job = devices.dispatch(device_id, "shell", "echo 1", timeout=5, source="remote")
    devices.claim_next(device_id)
    cancelled = devices.cancel_queued(source="remote")
    assert not any(c.get("job_id") == job["id"] and c.get("ok") for c in cancelled)
    assert devices.get_job(job["id"])["status"] == "claimed"


def test_cannot_complete_another_devices_job():
    a, b = _pair("device-a"), _pair("device-b")
    job = devices.dispatch(a, "shell", "echo hi", timeout=5)
    with pytest.raises(devices.DeviceError):
        devices.complete(job["id"], b, result={"ok": True})


def test_dispatch_refuses_an_unpaired_or_revoked_device():
    with pytest.raises(devices.DeviceError):
        devices.dispatch("nonexistent", "shell", "echo hi")


def test_device_run_tool_skips_approval_once_paired_but_forbidden_pattern_still_blocked():
    device_id = _pair("exec-device")

    def fake_companion():
        for _ in range(50):
            job = devices.claim_next(device_id)
            if job:
                devices.complete(job["id"], device_id, result={"stdout": "ran\n", "exit_code": 0})
                return
            time.sleep(0.1)
    threading.Thread(target=fake_companion, daemon=True).start()

    # a Python script is always "dangerous" unpaired (arbitrary code execution) – proves pairing, not the
    # command itself, is what skips the approval queue here
    r = registry.execute("device_run", {"device_id": device_id, "kind": "python", "script": "print('ran')", "timeout": 5}, OWNER)
    assert r["ok"] and r["result"]["stdout"] == "ran\n"

    forbidden = registry.execute("device_run", {"device_id": device_id, "kind": "shell", "script": "rm -rf /", "timeout": 5}, OWNER)
    assert forbidden.get("refused") and "protected pattern" in forbidden["error"]


def test_cancel_job_stops_a_queued_job_before_the_device_claims_it():
    device_id = _pair("cancel-device")
    job = devices.dispatch(device_id, "shell", "echo hi", timeout=5)
    cancelled = devices.cancel_job(job["id"])
    assert cancelled["ok"] and cancelled["status"] == "cancelled"
    assert devices.claim_next(device_id) is None  # the device never sees a cancelled job


def test_cancel_job_cannot_stop_one_already_claimed():
    device_id = _pair("cancel-device-2")
    job = devices.dispatch(device_id, "shell", "echo hi", timeout=5)
    devices.claim_next(device_id)
    result = devices.cancel_job(job["id"])
    assert result["ok"] is False


def test_cancel_job_rejects_an_unknown_id():
    with pytest.raises(devices.DeviceError):
        devices.cancel_job(999999)


def test_device_run_to_an_unpaired_device_still_needs_approval():
    r = devices.start_pairing("unapproved-device", "Linux", "x86_64", "3.12.0", hashlib.sha256(b"x").hexdigest(), OWNER)
    device_id = r["device_id"]  # still pending – never approved
    out = registry.execute("device_run", {"device_id": device_id, "kind": "python", "script": "print(1)"}, OWNER)
    assert out.get("pending_approval")
