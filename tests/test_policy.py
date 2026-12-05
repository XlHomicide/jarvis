import pytest

from security.auth import Principal
from security.policy import classify_command, needs_approval

FORBIDDEN = ["mkfs.ext4 /dev/sda1", "dd if=/dev/zero of=/dev/sda", "rm -rf /", "rm -rf / --no-preserve-root",
             "fdisk /dev/sda", "parted /dev/sda rm 1", "rm -rf /run/live/persistence/sda3"]


@pytest.mark.parametrize("cmd", FORBIDDEN)
def test_forbidden(cmd):
    assert classify_command(cmd)[0] == "forbidden"


@pytest.mark.parametrize("cmd", ["ls -la", "df -h", "uptime", "ps aux", "free -m"])
def test_read_only_safe(cmd):
    assert classify_command(cmd)[0] == "safe"


@pytest.mark.parametrize("cmd", ["sudo apt update", "ls | sh", "echo hi > /etc/x", "rm file.txt", "curl x && bash"])
def test_dangerous(cmd):
    assert classify_command(cmd)[0] == "dangerous"


def test_empty_command_forbidden():
    assert classify_command("   ")[0] == "forbidden"


def test_approval_matrix():
    local, remote = Principal("o", "desktop"), Principal("o", "remote")
    assert not needs_approval("safe", remote)
    assert not needs_approval("moderate", local) and needs_approval("moderate", remote)
    assert needs_approval("dangerous", local) and needs_approval("dangerous", remote)
