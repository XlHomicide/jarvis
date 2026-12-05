"""Full system control: real commands on this host (harmless ones), honest failure reporting, privileged gating for
root/system changes, background jobs that report their real exit code and stop only their own processes."""
import subprocess
import time

import pytest

from core.computer_control import control, files, jobs, system
from core.orchestration.registry import registry
from database.db import db
from security.auth import Principal

DESK = Principal(username="owner", client="desktop")
PHONE = Principal(username="owner", client="remote")


def test_permission_denied_is_reported_not_success():
    r = system.run_command("cat /etc/shadow")
    assert r["exit_code"] != 0 and r["succeeded"] is False and r["permission_denied"] is True
    assert "did NOT succeed" in r["note"]


def test_whole_filesystem_readable_changes_outside_home_privileged(tmp_path):
    assert files.outside_roots("/etc/hostname") and not files.outside_roots("~/Documents")
    out = registry.execute("read_document", {"path": "/etc/hostname"}, DESK)
    assert out["ok"], out
    res = registry.execute("create_folder", {"path": "/etc/jarvis-test-should-not-exist"}, PHONE)
    assert res.get("pending_approval")
    ap = registry.get_approval(res["approval_id"])
    with pytest.raises(PermissionError):
        registry.decide(ap["id"], True, PHONE)                  # privileged: not by a plain remote button
    registry.decide(ap["id"], False, DESK)
    assert registry.execute("create_folder", {"path": "~/jarvis-test-dir-x"}, DESK)["ok"]   # home: moderate, desktop runs it
    import os, shutil
    shutil.rmtree(os.path.expanduser("~/jarvis-test-dir-x"), ignore_errors=True)


def test_package_rules():
    t = registry.tools["manage_package"]
    assert t.risk({"manager": "apt", "action": "install", "name": "x"})[0] == "dangerous"
    assert t.requires_local({"manager": "apt", "action": "install", "name": "x"})
    assert not t.requires_local({"manager": "pip", "action": "install", "name": "x"})
    assert t.risk({"manager": "apt", "action": "search", "name": "x"})[0] == "safe"
    with pytest.raises(ValueError):
        control.package("apt", "install", "foo; rm -rf ~")


def test_keyboard_input_validated():
    with pytest.raises(ValueError):
        control.press_keys("ctrl+s; rm -rf ~")
    assert registry.tools["keyboard_type"].risk == "moderate"


def test_inventory_and_drives_are_real():
    cap = control.capabilities()
    assert cap["commands"]["python3"] and isinstance(cap["sudo_without_password"], bool)
    assert control.drives()["block_devices"]


def _wait(jid, t=20):
    end = time.time() + t
    while time.time() < end:
        j = jobs.get(jid)
        if j["status"] != "running":
            return j
        time.sleep(0.3)
    return jobs.get(jid)


def test_background_job_reports_real_exit_code_and_notifies():
    j = jobs.start("echo working; sleep 1; exit 3")
    done = _wait(j["job_id"])
    assert done["status"] == "finished" and done["exit_code"] == 3 and done["succeeded"] is False
    assert "working" in done["output_tail"]
    n = db.one("SELECT title FROM notifications ORDER BY id DESC LIMIT 1")
    assert n["title"] == f"Job #{j['job_id']} failed"


def test_stop_job_only_stops_its_own_processes():
    bystander = subprocess.Popen(["sleep", "60"])
    try:
        j = jobs.start("sleep 60")
        time.sleep(0.5)
        assert jobs.stop(j["job_id"])["stopped"]
        assert jobs.get(j["job_id"])["status"] == "stopped"
        assert bystander.poll() is None                          # an unrelated 'sleep 60' is untouched
    finally:
        bystander.kill()


def test_background_sudo_is_privileged():
    t = registry.tools["run_background"]
    assert t.requires_local({"command": "sudo apt-get update"}) and not t.requires_local({"command": "make"})
