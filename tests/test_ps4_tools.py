"""PS4 tool modules: optional, honest status, no sudo, no pulling over the owner's work, verified launch."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import modules  # noqa: F401
from core.orchestration.registry import registry
from modules import manager, ps4_tools
from modules.base import ModuleError


@pytest.fixture(params=["bo2-injector", "arise-rtm"])
def mod(request):
    return manager.get(request.param)


def test_registered_and_disabled_by_default(mod, monkeypatch):
    from backend.services import kv
    monkeypatch.setattr(kv, "get", lambda k, d=None: None if k.endswith(".enabled") else d)
    assert mod.enabled is False
    ok, why = manager.available(mod.id)
    assert not ok and "disabled" in why
    assert registry.tools[mod.launch_tool].is_available()[0] is False


def test_no_ai_tool_touches_the_console():
    names = [n for n, t in registry.tools.items() if t.agent == "ps4_tools"]
    assert sorted(names) == ["open_arise_rtm", "open_bo2_injector"]


def test_shell_mentioning_the_tool_is_not_counted_as_open(mod):
    marker = f"{mod.path()}/publish/AriseOutfitRtm.Gui -m bo2inject"
    p = subprocess.Popen(["sleep", "5", marker])
    try:
        assert p.pid not in mod.running_pids()
    finally:
        p.kill(); p.wait()


def test_bo2_install_never_runs_sudo(monkeypatch):
    monkeypatch.setattr(ps4_tools, "_missing_debs", lambda pkgs: ["libxcb-cursor0"])
    calls = []
    monkeypatch.setattr(ps4_tools, "run_logged", lambda argv, *a, **k: calls.append(argv))
    with pytest.raises(ModuleError, match="sudo apt-get install -y libxcb-cursor0"):
        ps4_tools.bo2.install(lambda m: None)
    assert calls == []
    assert ps4_tools.bo2.install_plan()["needs_sudo"] is True


def _repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    for cmd in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(r), *cmd], check=True)
    (r / "a.txt").write_text("1")
    subprocess.run(["git", "-C", str(r), "add", "."], check=True)
    subprocess.run(["git", "-C", str(r), "commit", "-qm", "init"], check=True)
    return r


@pytest.mark.parametrize("m", [ps4_tools.bo2, ps4_tools.arise])
def test_update_refuses_uncommitted_changes(m, tmp_path, monkeypatch):
    r = _repo(tmp_path)
    (r / "a.txt").write_text("my unsaved work")
    monkeypatch.setattr(type(m), "path", lambda self: r)
    with pytest.raises(ModuleError, match="uncommitted changes"):
        m.update(lambda x: None)
    assert (r / "a.txt").read_text() == "my unsaved work"


def _fake_app(tmp_path, monkeypatch, script):
    d = tmp_path / "app"
    d.mkdir()
    (d / "run.sh").write_text(f"#!/bin/sh\n{script}\n")
    (d / "run.sh").chmod(0o755)
    m = ps4_tools.bo2
    monkeypatch.setattr(type(m), "path", lambda self: d)
    monkeypatch.setattr(type(m), "check_installed", lambda self: (True, "ok"))
    monkeypatch.setattr(ps4_tools, "MODULES_DIR", tmp_path / "mods")
    return m


def test_launch_verifies_the_app_is_running(tmp_path, monkeypatch):
    m = _fake_app(tmp_path, monkeypatch, "exec sleep 30")
    monkeypatch.setattr(type(m), "running_pids", lambda self: [])
    monkeypatch.setattr(type(m), "window_title", lambda self: "BO2 PS4 Injector")
    res = m.launch()
    try:
        assert res["started"] is True and res["window_shown"] is True
        assert Path(f"/proc/{res['pid']}").exists()
    finally:
        subprocess.run(["kill", str(res["pid"])])


def test_launch_without_window_is_not_reported_as_shown(tmp_path, monkeypatch):
    m = _fake_app(tmp_path, monkeypatch, "exec sleep 60")
    monkeypatch.setattr(type(m), "running_pids", lambda self: [])
    monkeypatch.setattr(type(m), "window_title", lambda self: None)
    monkeypatch.setattr(ps4_tools, "LAUNCH_WAIT_S", 1.5)   # short wait; never patch the global clock (other threads use it)
    res = m.launch()
    try:
        assert res["started"] is True and res["window_shown"] is False and "not appeared yet" in res["note"]
    finally:
        subprocess.run(["kill", str(res["pid"])])


def test_launch_reports_a_crash_instead_of_success(tmp_path, monkeypatch):
    m = _fake_app(tmp_path, monkeypatch, "echo 'qt.qpa.plugin: could not load xcb' >&2; exit 1")
    monkeypatch.setattr(type(m), "running_pids", lambda self: [])
    with pytest.raises(ModuleError, match="exited at once.*could not load xcb"):
        m.launch()


def test_launch_does_not_open_twice(tmp_path, monkeypatch):
    m = _fake_app(tmp_path, monkeypatch, "exec sleep 30")
    monkeypatch.setattr(type(m), "running_pids", lambda self: [4242])
    res = m.launch()
    assert res["already_open"] is True and res["opened"] is False and res["pids"] == [4242]


# ---- Side Applications workspace
def test_state_running_then_closed_by_jarvis(tmp_path, monkeypatch):
    m = _fake_app(tmp_path, monkeypatch, "exec sleep 60")
    monkeypatch.setattr(type(m), "window_title", lambda self: "BO2 PS4 Injector")
    monkeypatch.setattr(ps4_tools, "LAUNCH_WAIT_S", 1.5)
    res = m.launch()
    monkeypatch.setattr(type(m), "running_pids", lambda self: [res["pid"]] if Path(f"/proc/{res['pid']}").exists()
                        and "sleep" in Path(f"/proc/{res['pid']}/cmdline").read_text() else [])
    assert m.app_state()["state"] == "running"
    out = m.stop()
    assert out["stopped"] is True
    m._proc.wait(timeout=5)
    assert m.app_state()["state"] == "stopped"


def test_crash_is_reported(tmp_path, monkeypatch):
    m = _fake_app(tmp_path, monkeypatch, "sleep 2; echo 'Segmentation fault' >&2; exit 139")
    monkeypatch.setattr(type(m), "window_title", lambda self: "x")
    monkeypatch.setattr(type(m), "running_pids", lambda self: [])
    m.launch()
    m._proc.wait(timeout=10)
    st = m.app_state()
    assert st["state"] == "crashed" and st["last_exit"] == 139
    assert any("Segmentation fault" in l for l in m.logs()["jarvis_capture"]["lines"])


def test_stop_never_touches_other_processes(tmp_path, monkeypatch):
    other = subprocess.Popen(["sleep", "30"])
    try:
        m = _fake_app(tmp_path, monkeypatch, "exit 0")
        monkeypatch.setattr(type(m), "running_pids", lambda self: [])
        assert m.stop() == {"stopped": False, "detail": "not running"}
        assert other.poll() is None
    finally:
        other.kill(); other.wait()


def test_bo2_settings_come_from_its_own_config(tmp_path, monkeypatch):
    cfg = tmp_path / "c.toml"
    cfg.write_text('[console]\nhost = "10.0.0.5"\n[games.bo2]\nname = "Black Ops II"\ntitle_ids = ["CUSA00001"]\nsupported_versions = ["01.11"]\n')
    monkeypatch.setenv("BO2INJECT_CONFIG", str(cfg))
    s = ps4_tools.bo2.app_settings()
    assert s["config_file"] == str(cfg) and s["console"]["host"] == "10.0.0.5"
    assert s["games"]["bo2"] == {"name": "Black Ops II", "title_ids": ["CUSA00001"], "supported_versions": ["01.11"]}


def test_sideapp_controls_are_desktop_only():
    from fastapi.testclient import TestClient
    from backend.api.app import app
    from security import auth
    if not auth.db.one("SELECT 1 FROM users WHERE username='remoteowner'"):
        auth.create_user("remoteowner", "remote-password-123")
    R = {"Authorization": f"Bearer {auth.issue_token('remoteowner', 'owner', 'remote')}"}
    with TestClient(app, client=("100.64.0.9", 5000)) as c:
        assert c.get("/api/sideapps", headers=R).status_code == 200            # viewing works from the iPhone
        for action in ("open", "stop", "focus", "diagnose"):
            assert c.post(f"/api/sideapps/bo2-injector/{action}", headers=R).status_code == 403
        assert c.get("/api/sideapps/nope", headers=R).status_code == 404


def test_window_found_by_title_when_toolkit_sets_no_pid(monkeypatch):
    m = ps4_tools.arise
    monkeypatch.setattr(type(m), "running_pids", lambda self: [4242])
    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        out = ""
        if argv[:4] == ["xdotool", "search", "--onlyvisible", "--name"]:
            out = "777\n"
        elif argv[:2] == ["xdotool", "getwindowname"]:
            out = "KISHIN REMASTERED — KISHIN RTM 1.0.0 | Kali Linux Edition\n"
        return subprocess.CompletedProcess(argv, 0, out, "")
    monkeypatch.setattr(ps4_tools.subprocess, "run", fake_run)
    assert m.window_title() == "KISHIN REMASTERED — KISHIN RTM 1.0.0 | Kali Linux Edition"
    monkeypatch.setattr(type(m), "running_pids", lambda self: [])
    calls.clear()
    assert m.window_title() is None and calls == []          # no title match unless the app's own process runs


def test_screen_pid_is_verified_not_trusted(tmp_path, monkeypatch):
    m = ps4_tools.bo2
    monkeypatch.setattr(type(m), "_screen_file", lambda self: tmp_path / "screen.json")
    (tmp_path / "screen.json").write_text(json.dumps({"pid": os.getpid(), "password": "x"}))
    assert m.screen_pid() is None and m.screen_info() is None    # a pid that is not this app's Xvnc is ignored
    assert m.stop_screen() is False                               # …and never signalled


def test_open_inside_jarvis_passes_where(monkeypatch):
    seen = {}
    monkeypatch.setattr(ps4_tools.arise, "launch", lambda where="desktop": seen.setdefault("where", where) and {"started": True})
    ps4_tools.open_arise_rtm({"where": "jarvis"})
    assert seen["where"] == "jarvis"


def test_screen_relay_and_password_desktop_only():
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    from backend.api.app import app
    from security import auth
    if not auth.db.one("SELECT 1 FROM users WHERE username='remoteowner'"):
        auth.create_user("remoteowner", "remote-password-123")
    tok = auth.issue_token("remoteowner", "owner", "remote")
    with TestClient(app, client=("100.64.0.9", 5000)) as remote:
        h = {"Authorization": f"Bearer {tok}"}
        assert remote.get("/api/sideapps/arise-rtm/screen", headers=h).status_code == 403
        assert remote.post("/api/sideapps/arise-rtm/open?where=jarvis", headers=h).status_code == 403
        with pytest.raises(WebSocketDisconnect) as e:
            with remote.websocket_connect(f"/api/sideapps/arise-rtm/screen/ws?token={tok}") as w:
                w.receive_bytes()
        assert e.value.code == 4403


def test_rtm_launch_sets_dotnet_root_for_service_environment(monkeypatch, tmp_path):
    """Regression: the systemd service has no DOTNET_ROOT, so the published app exited with code 150 ('framework not found')."""
    from modules import ps4_tools
    fake = tmp_path / ".dotnet"
    fake.mkdir()
    (fake / "dotnet").write_text("")
    monkeypatch.setattr(ps4_tools, "_dotnet", lambda: str(fake / "dotnet"))
    env = ps4_tools.arise.launch_env()
    assert env["DOTNET_ROOT"] == str(fake)


def test_crash_is_explained_from_the_apps_own_output(monkeypatch, tmp_path):
    from modules import ps4_tools
    log = tmp_path / "app.log"
    log.write_text("You must install or update .NET to run this application.\nThe framework 'Microsoft.NETCore.App', version '8.0.0' was not found.\n")
    monkeypatch.setattr(ps4_tools.arise, "log_path", lambda: log)
    msg = ps4_tools.arise.explain_crash(150)
    assert ".NET 8 runtime was not found" in msg and "150" in msg
    log.write_text("Segmentation fault\n")
    assert "see the log" in ps4_tools.arise.explain_crash(139)


def test_hidden_window_counts_as_open(monkeypatch):
    from modules import ps4_tools
    calls = []

    def fake_windows(self, visible_only=True):
        calls.append(visible_only)
        return [] if visible_only else [("1", "BO2 PS4 Injector 1.0.0")]
    monkeypatch.setattr(ps4_tools.DesktopApp, "_windows", fake_windows)
    assert ps4_tools.bo2.window_title() == "BO2 PS4 Injector 1.0.0 (minimised or hidden)" and calls == [True, False]
