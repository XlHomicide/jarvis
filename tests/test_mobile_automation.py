"""Mobile Command Automation: a paired device still auto-executes device_run for the desktop and for JARVIS's
own scheduled jobs by default; a request from the phone/web app only gets that same free pass while the
setting is on – off, it falls back to the command's real risk, so it needs approval like any other remote
request. The forbidden-pattern floor applies to every client regardless of the setting."""
import pytest

from agents.device_agent import _classify, mobile_automation_enabled, set_mobile_automation
from backend.services import kv
from core import devices
from security.auth import Principal


@pytest.fixture(autouse=True)
def _device(monkeypatch):
    monkeypatch.setattr(devices, "is_active", lambda device_id: device_id == "dev1")
    kv.set("mobile_automation_enabled", False)
    yield


def test_default_is_off():
    assert mobile_automation_enabled() is False


def test_desktop_always_gets_the_paired_device_free_pass():
    desktop = Principal(username="owner", client="desktop")
    risk, reason = _classify({"device_id": "dev1", "kind": "shell", "script": "ls"}, desktop)
    assert risk == "safe"


def test_system_principal_also_gets_the_free_pass():
    risk, _ = _classify({"device_id": "dev1", "kind": "shell", "script": "ls"}, Principal(username="jarvis", client="system"))
    assert risk == "safe"


def test_remote_is_downgraded_when_automation_is_off():
    remote = Principal(username="owner", client="remote")
    risk, reason = _classify({"device_id": "dev1", "kind": "shell", "script": "rm somefile"}, remote)
    assert risk != "safe"
    assert "Mobile Command Automation is off" in reason


def test_remote_gets_the_free_pass_once_automation_is_on():
    set_mobile_automation(True)
    remote = Principal(username="owner", client="remote")
    risk, _ = _classify({"device_id": "dev1", "kind": "shell", "script": "ls"}, remote)
    assert risk == "safe"


def test_turning_automation_off_again_restores_the_gate():
    set_mobile_automation(True)
    set_mobile_automation(False)
    remote = Principal(username="owner", client="remote")
    risk, _ = _classify({"device_id": "dev1", "kind": "python", "script": "print(1)"}, remote)
    assert risk != "safe"


def test_forbidden_pattern_blocks_every_client_either_way():
    for enabled in (False, True):
        set_mobile_automation(enabled)
        for principal in (Principal(username="owner", client="desktop"), Principal(username="owner", client="remote")):
            risk, _ = _classify({"device_id": "dev1", "kind": "shell", "script": "rm -rf /"}, principal)
            assert risk == "forbidden"


def test_non_active_device_is_never_free_regardless_of_the_setting():
    set_mobile_automation(True)
    desktop = Principal(username="owner", client="desktop")
    risk, _ = _classify({"device_id": "not-paired", "kind": "python", "script": "print(1)"}, desktop)
    assert risk != "safe"


def test_no_principal_keeps_today_behaviour_unchanged():
    """A call with no principal (e.g. called directly, not through the registry) must not suddenly need
    approval just because the new parameter is optional."""
    risk, _ = _classify({"device_id": "dev1", "kind": "shell", "script": "ls"})
    assert risk == "safe"


def test_turning_automation_off_cancels_queued_remote_jobs_but_not_desktop_ones():
    set_mobile_automation(True)
    remote_job = devices.dispatch("dev1", "shell", "echo 1", timeout=5, source="remote")
    desktop_job = devices.dispatch("dev1", "shell", "echo 2", timeout=5, source="desktop")
    set_mobile_automation(False)
    assert devices.get_job(remote_job["id"])["status"] == "cancelled"
    assert devices.get_job(desktop_job["id"])["status"] == "queued"


def test_turning_automation_on_does_not_touch_any_queued_jobs():
    set_mobile_automation(False)
    job = devices.dispatch("dev1", "shell", "echo 1", timeout=5, source="remote")
    set_mobile_automation(True)
    assert devices.get_job(job["id"])["status"] == "queued"
