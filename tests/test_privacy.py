"""NordVPN (official-CLI wrapper, tested against a stateful stand-in executable that prints the client's real output format)
and Tor (the real tor binary)."""
import json
import os
import shutil
import stat
import subprocess
import time

import pytest

from core import nordvpn, privacy, tor_manager, vpn

FAKE = r'''#!/usr/bin/env python3
import json, os, sys
S = os.environ["NORD_STATE"]
st = json.load(open(S)) if os.path.exists(S) else {"connected": False, "logged_in": True, "fail": None}
a = sys.argv[1:]
def save(): json.dump(st, open(S, "w"))
if a[:1] == ["status"]:
    if not st["logged_in"]: print("You are not logged in."); sys.exit(1)
    if st["connected"]:
        print("Status: Connected\nHostname: uk1234.nordvpn.com\nIP: 10.1.2.3\nCountry: %s\nCity: London\nCurrent technology: NORDLYNX\nCurrent protocol: UDP\nTransfer: 1 MiB received, 1 MiB sent\nUptime: 5 minutes 3 seconds" % st.get("country", "United Kingdom"))
    else: print("Status: Disconnected")
elif a[:1] == ["countries"]: print("\r-\r  \rFrance Germany Netherlands United_Kingdom United_States")
elif a[:1] == ["groups"]: print("Double_VPN Onion_Over_VPN P2P")
elif a[:1] == ["cities"]: print("London Manchester")
elif a[:1] == ["connect"]:
    if st["fail"]: print(st["fail"]); sys.exit(1)
    if not st["logged_in"]: print("You are not logged in."); sys.exit(1)
    args = [x for x in a[1:] if not x.startswith("--")]
    st["connected"] = True; st["country"] = (args[-1] if args else "United_Kingdom").replace("_", " "); st["args"] = a[1:]; save()
    print("You are connected to %s!" % st["country"])
elif a[:1] == ["disconnect"]: st["connected"] = False; save(); print("You are disconnected from NordVPN.")
elif a[:1] == ["account"]: print("Account Information:\nEmail Address: x@example.com\nVPN Service: Active" if st["logged_in"] else "You are not logged in.")
elif a[:1] == ["settings"]: print("Technology: NORDLYNX\nKill Switch: %s\nAuto-connect: disabled" % ("enabled" if st.get("ks") else "disabled"))
elif a[:1] == ["set"]:
    if a[1] == "killswitch": st["ks"] = a[2] == "on"; save(); print("Kill Switch is set to '%s' successfully." % a[2])
else: print("unknown command", a); sys.exit(1)
'''


@pytest.fixture
def nord(tmp_path, monkeypatch):
    exe = tmp_path / "nordvpn"
    exe.write_text(FAKE)
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("NORD_STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(vpn, "public_ip", lambda *a, **k: next(ips))
    ips = iter(["1.1.1.1", "9.9.9.9"] * 20)
    monkeypatch.setattr(tor_manager, "status", lambda verify=False: {"running": False, "connected": False})
    monkeypatch.setattr(vpn, "profiles", lambda: [])
    return tmp_path / "state.json"


def test_not_installed_is_detected(monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    st = nordvpn.status()
    assert st["installed"] is False and "not installed" in st["error"]
    with pytest.raises(nordvpn.NordError, match="not installed"):
        nordvpn.connect("Germany")
    assert nordvpn.diagnose()["checks"][0]["ok"] is False


def test_status_disconnected_then_connected(nord):
    assert nordvpn.status()["connected"] is False
    r = nordvpn.connect("Germany")
    assert r["connected"] and r["protected"] and r["ip_before"] != r["ip_after"]
    st = nordvpn.status()
    assert st["connected"] and st["country"] == "Germany" and st["server"] == "uk1234.nordvpn.com" and st["uptime"].startswith("5 minutes")


def test_country_aliases_resolve_to_client_names(nord):
    assert nordvpn.resolve("UK") == "United_Kingdom"
    assert nordvpn.resolve("germany") == "Germany"
    assert nordvpn.resolve("united states") == "United_States"
    nordvpn.connect("UK")
    assert nordvpn.status()["country"] == "United Kingdom"


def test_group_flag_passed(nord):
    nordvpn.connect("Germany", group="P2P")
    assert json.loads(nord.read_text())["args"][:2] == ["--group", "P2P"]


def test_connect_failure_reports_real_client_error(nord):
    nord.write_text(json.dumps({"connected": False, "logged_in": True, "fail": "Whoops! Cannot reach System Daemon."}))
    with pytest.raises(nordvpn.NordError, match="Cannot reach System Daemon"):
        nordvpn.connect("Germany")
    assert privacy.history("nordvpn", 1)[0]["ok"] == 0


def test_not_logged_in_detected(nord):
    nord.write_text(json.dumps({"connected": False, "logged_in": False, "fail": None}))
    assert nordvpn.status().get("needs_login") is True
    assert nordvpn.account()["logged_in"] is False


def test_disconnect_is_verified(nord):
    nordvpn.connect("Germany")
    assert nordvpn.disconnect()["disconnected"] and nordvpn.status()["connected"] is False


def test_catalogue_cleans_spinner_output(nord):
    c = nordvpn.catalogue()
    assert "United_Kingdom" in c["countries"] and "P2P" in c["groups"] and not any("\r" in x for x in c["countries"])
    assert nordvpn.cities("United Kingdom") == ["London", "Manchester"]


def test_killswitch_goes_through_official_client_only(nord):
    nordvpn.set_option("killswitch", "on")
    assert "enabled" in nordvpn.settings()["raw"].lower()
    with pytest.raises(nordvpn.NordError):
        nordvpn.set_option("killswitch", "maybe")
    with pytest.raises(nordvpn.NordError):
        nordvpn.set_option("rm -rf", "on")


def test_hostile_server_names_rejected(nord):
    for bad in ("Germany; rm -rf /", "$(id)", "a|b"):
        with pytest.raises(nordvpn.NordError):
            nordvpn.connect(bad.replace(" ", "_") if False else bad)


def test_nordvpn_refuses_while_tor_runs(nord, monkeypatch):
    monkeypatch.setattr(tor_manager, "status", lambda verify=False: {"running": True})
    with pytest.raises(privacy.ConflictError, match="Tor is running"):
        nordvpn.connect("Germany")
    assert nordvpn.connect("Germany", force=True)["connected"]            # explicit owner override


def test_installer_is_never_executed_by_jarvis(monkeypatch):
    import inspect
    src = inspect.getsource(nordvpn)
    assert "install.sh" in src and "subprocess" in src
    assert not any(isinstance(x, str) and "INSTALL_COMMAND" in x for x in [inspect.getsource(nordvpn._run)])
    class R:
        content = b"#!/bin/sh\necho hi\n"; text = "#!/bin/sh\necho hi\n"
        def raise_for_status(self): pass
    import httpx
    monkeypatch.setattr(httpx, "get", lambda *a, **k: R())
    out = nordvpn.installer_script()
    assert out["script"].startswith("#!/bin/sh") and len(out["sha256"]) == 64          # text for the user to read, hash shown


# ------------------------------------------------------------------ Tor
def test_tor_config_validation():
    with pytest.raises(tor_manager.TorError):
        tor_manager.set_config({"socks_port": 80})
    with pytest.raises(tor_manager.TorError):
        tor_manager.set_config({"socks_port": 9200, "control_port": 9200})
    with pytest.raises(tor_manager.TorError):
        tor_manager.set_config({"exit_countries": ["gbr"]})
    with pytest.raises(tor_manager.TorError):
        tor_manager.set_config({"bridges": ["not a bridge line"]})
    assert tor_manager.set_config({"exit_countries": ["GB", "de"]})["exit_countries"] == ["gb", "de"]
    tor_manager.set_config({"exit_countries": []})


@pytest.mark.skipif(not shutil.which("tor"), reason="tor not installed")
def test_torrc_is_valid_and_private():
    tor_manager.set_config({"socks_port": 9150, "control_port": 9151, "exit_countries": ["nl"], "strict_exit": False})
    ok, why = tor_manager.verify_config()
    txt = tor_manager.TORRC.read_text()
    assert ok, why
    assert "SocksPort 127.0.0.1:9150" in txt and "ControlPort 127.0.0.1:9151" in txt and "CookieAuthentication 1" in txt and "ExitNodes {nl}" in txt
    assert oct(tor_manager.TORRC.stat().st_mode)[-3:] == "600" and "0.0.0.0" not in txt        # loopback only, owner-only file
    tor_manager.set_config({"exit_countries": []})


def test_tor_pid_check_not_fooled_by_foreign_process(tmp_path):
    tor_manager.TOR_DIR.mkdir(parents=True, exist_ok=True)
    tor_manager.PIDFILE.write_text(str(os.getpid()))                       # a live process that is not our tor
    assert tor_manager._pid() is None
    tor_manager.PIDFILE.unlink()


def test_started_but_not_bootstrapped_is_not_connected(monkeypatch):
    monkeypatch.setattr(tor_manager, "installed", lambda: "/usr/sbin/tor")
    monkeypatch.setattr(tor_manager, "_pid", lambda: 123)
    monkeypatch.setattr(tor_manager, "bootstrap", lambda: {"progress": 40, "summary": "Loading relay descriptors", "source": "control port"})
    monkeypatch.setattr(tor_manager, "system_service", lambda: {})
    st = tor_manager.status(verify=True)
    assert st["running"] is True and st["connected"] is False and st["bootstrap"]["progress"] == 40


def test_bootstrapped_but_failed_verification_is_not_connected(monkeypatch):
    monkeypatch.setattr(tor_manager, "installed", lambda: "/usr/sbin/tor")
    monkeypatch.setattr(tor_manager, "_pid", lambda: 123)
    monkeypatch.setattr(tor_manager, "bootstrap", lambda: {"progress": 100, "source": "control port"})
    monkeypatch.setattr(tor_manager, "circuits", lambda: [])
    monkeypatch.setattr(tor_manager, "system_service", lambda: {})
    monkeypatch.setattr(tor_manager, "check_exit_cached", lambda force=False: {"verified": False, "detail": "The check service says this traffic is NOT coming from Tor."})
    assert tor_manager.status(verify=True)["connected"] is False


def test_tor_refuses_to_start_over_vpn(monkeypatch):
    from core import nordvpn as nv
    monkeypatch.setattr(nv, "status", lambda: {"connected": True})
    monkeypatch.setattr(tor_manager, "installed", lambda: "/usr/sbin/tor")
    with pytest.raises(privacy.ConflictError, match="NordVPN is connected"):
        tor_manager.start()


def _net_ok():
    return subprocess.run(["curl", "-s", "-m", "6", "-o", "/dev/null", "https://check.torproject.org/api/ip"]).returncode == 0


@pytest.mark.skipif(not shutil.which("tor") or not _net_ok(), reason="needs the tor binary and internet access")
def test_real_tor_lifecycle_bootstrap_and_verification():
    from core import nordvpn as nv
    tor_manager.set_config({"socks_port": 19150, "control_port": 19151, "exit_countries": []})
    try:
        assert tor_manager.start()["started"]
        end = time.time() + 120
        while time.time() < end and tor_manager.bootstrap()["progress"] < 100:
            time.sleep(1.5)
        assert tor_manager.bootstrap()["progress"] == 100
        st = tor_manager.status(verify=True)
        assert st["connected"] and st["verification"]["verified"] and st["exit_ip"]
        assert tor_manager.restart()["started"]
        assert tor_manager.stop()["stopped"]
        assert tor_manager.status()["running"] is False and not tor_manager._port_open(19150)
    finally:
        tor_manager.stop()
        tor_manager.set_config({"socks_port": 9150, "control_port": 9151})
