"""Desktop control on a real X server with XFCE's window manager (xfwm4).

Run with: JARVIS_RUN_DESKTOP=1 pytest backend/tests/test_desktop.py
Requires: Xvfb, xfwm4, xdotool, wmctrl, x11-utils, xterm, imagemagick, dbus-x11.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from jarvis.ai.tools import ToolContext

pytestmark = pytest.mark.desktop


@pytest.fixture(scope="module")
def xdisplay():
    for tool in ("Xvfb", "xfwm4", "xdotool", "wmctrl", "xterm"):
        if not shutil.which(tool):
            pytest.skip(f"{tool} not installed")
    num = next(n for n in range(90, 140) if not Path(f"/tmp/.X11-unix/X{n}").exists())
    disp = f":{num}"
    xvfb = subprocess.Popen(["Xvfb", disp, "-screen", "0", "1600x900x24", "-nolisten", "tcp"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1)
    env_backup = {k: os.environ.get(k) for k in ("DISPLAY", "XDG_SESSION_TYPE", "DBUS_SESSION_BUS_ADDRESS", "WAYLAND_DISPLAY")}
    os.environ["DISPLAY"] = disp
    os.environ["XDG_SESSION_TYPE"] = "x11"
    os.environ.pop("WAYLAND_DISPLAY", None)
    out = subprocess.run(["dbus-launch", "--sh-syntax"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        if line.startswith("DBUS_SESSION_BUS_ADDRESS="):
            os.environ["DBUS_SESSION_BUS_ADDRESS"] = line.split("=", 1)[1].strip().rstrip(";").strip("'")
        if line.startswith("DBUS_SESSION_BUS_PID="):
            dbus_pid = int(line.split("=", 1)[1].strip().rstrip(";"))
    wm = subprocess.Popen(["xfwm4", "--compositor=off"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        if subprocess.run(["wmctrl", "-m"], capture_output=True).returncode == 0:
            break
        time.sleep(0.1)
    yield disp
    subprocess.run(["pkill", "-f", f"xterm.*{disp}"], capture_output=True)
    wm.terminate()
    xvfb.terminate()
    try:
        os.kill(dbus_pid, 15)
    except Exception:
        pass
    for k, v in env_backup.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


@pytest.fixture()
def desk(xdisplay, started):
    ctx, loop = started
    ctx.desktop.redetect("auto")
    ctx.settings.update({"desktop": {"launch_verify_timeout": 10}})
    yield ctx, loop
    subprocess.run(["pkill", "-x", "xterm"], capture_output=True)
    subprocess.run(["pkill", "-f", "xfce4-terminal"], capture_output=True)


def ui(ctx):
    return ToolContext(app=ctx, agent="user", origin="ui")


def test_session_detection(desk):
    ctx, _ = desk
    info = ctx.desktop.info
    assert info.session_type == "x11" and info.backend == "x11" and info.tools["xdotool"] and info.tools["wmctrl"]


def test_launch_verify_focus_maximise_minimise_close(desk):
    ctx, loop = desk
    ex = lambda n, a: loop.run_until_complete(ctx.tools.execute(n, a, ui(ctx)))  # noqa: E731
    r = ex("launch_application", {"name": "xterm"})
    assert r.ok and r.verified and r.data["status"] == "window_opened", r
    wid = r.data["window"]["id"]
    # launching again focuses the existing window instead of opening a duplicate
    r2 = ex("launch_application", {"name": "xterm"})
    assert r2.ok and r2.data["status"] == "already_running"
    wins = ex("list_windows", {"query": "xterm"}).data
    assert len(wins) == 1 and wins[0]["id"] == wid
    m = ex("window_action", {"window": wid, "action": "maximize"})
    assert m.ok and m.verified is True
    u = ex("window_action", {"window": wid, "action": "unmaximize"})
    assert u.ok and u.verified is True
    mv = ex("window_action", {"window": wid, "action": "move_resize", "geometry": [100, 120, 700, 400]})
    assert mv.ok
    mn = ex("window_action", {"window": wid, "action": "minimize"})
    assert mn.ok and mn.verified is True
    f = ex("window_action", {"window": wid, "action": "focus"})
    assert f.ok and f.verified is True
    c = loop.run_until_complete(ctx.tools.execute("close_application", {"name": "xterm"}, ui(ctx)))
    assert c.ok and c.verified, c
    assert not ex("list_windows", {"query": "xterm"}).data


def test_natural_language_terminal_role(desk):
    ctx, loop = desk
    r = loop.run_until_complete(ctx.tools.execute("launch_application", {"name": "terminal", "new_instance": True}, ui(ctx)))
    assert r.ok and r.data["status"] in ("window_opened", "launcher_exited", "process_running"), r
    assert r.verified or r.data["status"] != "window_opened"


def test_keyboard_typing_reaches_application(desk, tmp_path):
    """Real keystrokes: xterm reads a line and writes it to a file."""
    ctx, loop = desk
    out = tmp_path / "typed.txt"
    res = loop.run_until_complete(ctx.desktop.spawn_and_verify(
        ["xterm", "-title", "jarvis-typing-test", "-e", "bash", "-c", f"read line; echo \"$line\" > {out}; sleep 1"],
        "xterm", ["jarvis-typing-test", "xterm"], 10))
    assert res["ok"] and res["verified"], res
    time.sleep(0.5)
    r = loop.run_until_complete(ctx.tools.execute("keyboard_input", {"text": "hello from jarvis\n", "window": "jarvis-typing-test"}, ui(ctx)))
    assert r.ok
    for _ in range(50):
        if out.exists() and out.read_text().strip():
            break
        time.sleep(0.1)
    assert out.read_text().strip() == "hello from jarvis"


def test_typing_commands_into_terminal_is_risk_checked(desk):
    ctx, loop = desk
    res = loop.run_until_complete(ctx.desktop.spawn_and_verify(["xterm", "-title", "risk-test", "-e", "sleep", "60"], "xterm", ["risk-test"], 10))
    assert res["ok"]
    spec = ctx.tools.get("keyboard_input")
    a = loop.run_until_complete(ctx.tools.assess(spec, ui(ctx), {"text": "rm -rf ~/Documents\n", "window": "risk-test"}))
    assert a.risk.name == "HIGH" and any("terminal" in r for r in a.reasons)
    b = loop.run_until_complete(ctx.tools.assess(spec, ui(ctx), {"text": "ls -la\n", "window": "risk-test"}))
    assert b.risk.name == "MEDIUM"


def test_mouse_and_screenshot(desk):
    ctx, loop = desk
    m = loop.run_until_complete(ctx.tools.execute("mouse_action", {"action": "move", "x": 321, "y": 234}, ui(ctx)))
    assert m.ok and m.data["position"] == {"x": 321, "y": 234}
    shot = loop.run_until_complete(ctx.desktop.spawn_and_verify(["xterm", "-title", "shot", "-bg", "navy", "-e", "sleep", "60"], "xterm", ["shot"], 10))
    assert shot["ok"]
    s = loop.run_until_complete(ctx.tools.execute("take_screenshot", {}, ui(ctx)))
    assert s.ok and s.data["width"] == 1600 and s.data["height"] == 900 and Path(s.data["path"]).stat().st_size > 1000
    w = loop.run_until_complete(ctx.tools.execute("take_screenshot", {"window": "shot"}, ui(ctx)))
    assert w.ok and 0 < w.data["width"] < 1600


def test_app_discovery_and_failure_reporting(desk):
    ctx, loop = desk
    apps = loop.run_until_complete(ctx.tools.execute("list_applications", {"query": "terminal"}, ui(ctx)))
    assert apps.ok and apps.data
    r = loop.run_until_complete(ctx.tools.execute("launch_application", {"name": "definitely not an app"}, ui(ctx)))
    assert not r.ok and "couldn't find" in r.error
    bad = loop.run_until_complete(ctx.desktop.spawn_and_verify(["bash", "-c", "echo boom >&2; exit 3"], "boom", ["boom"], 4))
    assert not bad["ok"] and bad["exit_code"] == 3 and "boom" in bad["stderr"]


def test_offline_voice_style_command_opens_terminal(desk):
    ctx, loop = desk
    r = loop.run_until_complete(ctx.orchestrator.handle_message("Hey JARVIS, open xterm"))
    assert r["mode"] in ("fast_path", "offline") and ("open" in r["reply"].lower() or "running" in r["reply"].lower()), r
    assert loop.run_until_complete(ctx.desktop.find_windows("xterm"))


def test_accessibility_tree_if_available(desk):
    ctx, loop = desk
    st = ctx.atspi.status()
    if not st["available"] or not shutil.which("xfce4-terminal"):
        pytest.skip(f"AT-SPI unavailable: {st['error']}")
    env = dict(os.environ, NO_AT_BRIDGE="0", GTK_MODULES="gail:atk-bridge")
    p = subprocess.Popen(["xfce4-terminal", "--disable-server", "--title", "a11y-test"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        apps = []
        for _ in range(30):
            time.sleep(0.3)
            try:
                apps = loop.run_until_complete(ctx.atspi.list_apps())
            except Exception:
                apps = []
            if any("terminal" in (a["name"] or "").lower() for a in apps):
                break
        if not any("terminal" in (a["name"] or "").lower() for a in apps):
            pytest.skip("GTK app did not register on the accessibility bus in this environment")
        found = loop.run_until_complete(ctx.atspi.find(app="terminal", role="menu"))
        assert isinstance(found, list)
    finally:
        p.terminate()
