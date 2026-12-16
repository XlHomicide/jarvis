import pytest

from security.auth import Principal
from security.policy import (
    GENERAL_AUTONOMY_LEVELS,
    classify_command,
    general_autonomy_level,
    needs_approval,
    set_general_autonomy_level,
)


@pytest.fixture
def autonomy_level():
    """Set the general autonomy level for one test, then always restore 'supervised'."""
    def _set(level):
        set_general_autonomy_level(level)
    yield _set
    set_general_autonomy_level("supervised")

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
    assert general_autonomy_level() == "supervised"  # default, unless another test left it changed
    assert not needs_approval("safe", remote)
    assert not needs_approval("moderate", local) and needs_approval("moderate", remote)
    assert needs_approval("dangerous", local) and needs_approval("dangerous", remote)


@pytest.mark.parametrize("level", ["autonomous", "full_autonomy"])
def test_autonomy_level_waives_moderate_never_dangerous(level, autonomy_level):
    local, remote = Principal("o", "desktop"), Principal("o", "remote")
    autonomy_level(level)
    assert not needs_approval("moderate", remote), f"{level} should waive moderate approval from remote too"
    assert not needs_approval("moderate", local)
    assert needs_approval("dangerous", remote), f"{level} must never waive dangerous actions"
    assert needs_approval("dangerous", local)


def test_set_general_autonomy_level_rejects_unknown_level():
    with pytest.raises(ValueError):
        set_general_autonomy_level("yolo")


def test_general_autonomy_levels_all_documented():
    assert set(GENERAL_AUTONOMY_LEVELS) == {"supervised", "autonomous", "full_autonomy"}
