"""Cross-device project inspection (core/device_inspect.py): refuses an unauthorised directory, the generated
scan script never includes a matched secret's actual text, and it skips the same sensitive directories
core.serious_builds.HIDE already hides from build missions – recomputed for the device's own home at scan
time, not baked in from this machine."""
import json
import subprocess
import sys

import pytest

from core import device_inspect, devices


@pytest.fixture(autouse=True)
def _clear():
    from database.db import db
    db.execute("DELETE FROM device_authorized_paths")
    yield
    db.execute("DELETE FROM device_authorized_paths")


def test_authorize_and_list():
    assert device_inspect.list_authorized("dev1") == []
    device_inspect.authorize("dev1", "/home/kali/project")
    assert device_inspect.list_authorized("dev1") == ["/home/kali/project"]
    device_inspect.authorize("dev1", "/home/kali/project")  # idempotent
    assert device_inspect.list_authorized("dev1") == ["/home/kali/project"]


def test_refuses_unauthorised_path(monkeypatch):
    monkeypatch.setattr(devices, "is_active", lambda d: True)
    with pytest.raises(PermissionError):
        device_inspect.inspect("dev1", "/etc")


def test_refuses_an_inactive_device(monkeypatch):
    monkeypatch.setattr(devices, "is_active", lambda d: False)
    with pytest.raises(devices.DeviceError):
        device_inspect.inspect("dev1", "/anything")


def test_subdirectory_of_an_authorised_path_is_allowed(monkeypatch):
    monkeypatch.setattr(devices, "is_active", lambda d: True)
    device_inspect.authorize("dev1", "/home/kali/project")
    assert device_inspect._is_authorized("dev1", "/home/kali/project/sub/dir")
    assert not device_inspect._is_authorized("dev1", "/home/kali/other-project")


def test_scan_script_runs_for_real_and_finds_a_manifest_and_a_secret_pattern_without_the_value(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    (project / "requirements.txt").write_text("flask\n")
    (project / "config.py").write_text("KEY = 'sk-ant-FAKEVALUEFORTHISTEST12345'\n")
    (project / "big.bin").write_bytes(b"0" * (51 * 1024 * 1024))
    script = device_inspect.build_scan_script(str(project))
    out = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    report = json.loads(out.stdout.strip().splitlines()[-1])
    assert report["exists"] is True
    assert "requirements.txt" in report["manifests"]
    assert report["large_files"] and report["large_files"][0]["path"] == "big.bin"
    assert any(f["pattern"] == "Anthropic key" for f in report["secret_findings"])
    assert "sk-ant-FAKEVALUEFORTHISTEST12345" not in out.stdout


def test_scan_script_skips_hidden_directories(tmp_path):
    project = tmp_path / "proj"
    (project / ".ssh").mkdir(parents=True)
    (project / ".ssh" / "id_rsa").write_text("-----BEGIN OPENSSH PRIVATE KEY-----\nsecret\n")
    (project / "real.py").write_text("x = 1\n")
    script = device_inspect.build_scan_script(str(project))
    out = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=30,
                         env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"})
    assert out.returncode == 0, out.stderr
    report = json.loads(out.stdout.strip().splitlines()[-1])
    assert not any(".ssh" in f["path"] for f in report.get("secret_findings", []))
