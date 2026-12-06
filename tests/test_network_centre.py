"""Network Command Centre: real readings from this machine, safe input handling, LAN scans limited to the own private
subnet, Tailscale strictly read-only, and the internet check naming where a failure is."""
import pytest

import agents  # noqa: F401
from core.computer_control import network as net
from core.orchestration.registry import registry
from security.auth import Principal

DESK = Principal(username="owner", client="desktop")
PHONE = Principal(username="owner", client="remote")


def test_interfaces_measured():
    net.interfaces()
    ifs = net.interfaces()
    lo = next(i for i in ifs if i["name"] == "lo")
    assert lo["kind"] == "loopback" and lo["up"] and lo["recv_bps"] is not None


@pytest.mark.parametrize("bad", ["-c 1 x", "--help", "a;rm -rf /", "$(id)", "", "a b"])
def test_hosts_can_never_become_options(bad):
    with pytest.raises(ValueError):
        net.check_host(bad)
    r = registry.execute("ping_host", {"host": bad}, DESK)
    assert not r["ok"]


def test_ping_and_dns_localhost():
    p = net.ping("127.0.0.1", 2)
    assert p["reachable"] and p["loss_percent"] == 0 and p["avg_ms"] >= 0
    assert "127.0.0.1" in net.dns_lookup("localhost")["addresses"]


def test_exposure_classification():
    assert net._exposure("127.0.0.1") == "this computer only"
    assert net._exposure("100.101.1.2") == "tailnet only"
    assert net._exposure("192.168.0.5") == "local network"
    assert net._exposure("0.0.0.0") == "all networks"


def test_connections_list_ports_once():
    c = net.connections()
    keys = [(x["proto"], x["port"], x["reachable_from"]) for x in c["listening"]]
    assert len(keys) == len(set(keys))


def test_lan_scan_only_own_private_subnet(monkeypatch):
    import ipaddress
    monkeypatch.setattr(net, "local_subnet", lambda: None)
    with pytest.raises(ValueError, match="only your own network"):
        net.lan_devices(scan=True)
    calls = []
    monkeypatch.setattr(net, "local_subnet", lambda: ipaddress.IPv4Network("192.168.50.0/24"))
    monkeypatch.setattr(net, "_run", lambda argv, timeout=15: (calls.append(argv), (0, "Nmap scan report for 192.168.50.7\nHost is up\n", ""))[1] if argv[0] == "nmap" else (0, "[]", ""))
    r = net.lan_devices(scan=True)
    assert calls[0][:2] == ["nmap", "-sn"] and calls[0][-1] == "192.168.50.0/24" and r["scan"]["hosts_up"] == 1 and any(d["ip"] == "192.168.50.7" for d in r["devices"])


def test_scan_needs_approval_from_phone_but_reading_does_not():
    t = registry.tools["lan_devices"]
    assert t.risk({"scan": True})[0] == "moderate" and t.risk({})[0] == "safe"
    from security import policy
    assert policy.needs_approval("moderate", PHONE)


def test_tailscale_tools_are_read_only(monkeypatch):
    calls = []
    monkeypatch.setattr(net, "_run", lambda argv, timeout=15: (calls.append(argv), (0, "{}", ""))[1])
    net.tailscale()
    ts = [c for c in calls if c[0] == "tailscale"]
    assert ts and all(c[1] == "status" or c[1:3] == ["serve", "status"] for c in ts)
    names = [n for n, t in registry.tools.items() if t.agent == "network"]
    assert all(registry.tools[n].risk == "safe" or callable(registry.tools[n].risk) for n in names)


def test_internet_check_names_the_failing_step(monkeypatch):
    monkeypatch.setattr(net, "gateway", lambda: {"ip": "192.168.0.1", "interface": "wlan0"})
    monkeypatch.setattr(net, "wifi", lambda rescan=False: {"available": True, "current": {"ssid": "x", "signal": 30}})
    monkeypatch.setattr(net, "dns_lookup", lambda n: {"resolved": True, "time_ms": 5, "servers": []})
    monkeypatch.setattr(net, "ping", lambda h, c=4: {"reachable": h != "1.1.1.1", "avg_ms": 2, "loss_percent": 0 if h != "1.1.1.1" else 100})
    f = net.internet_check()["findings"]
    assert "outage is at the router or your provider" in f[0] and any("signal is weak" in x for x in f)
    monkeypatch.setattr(net, "ping", lambda h, c=4: {"reachable": False, "loss_percent": 100})
    assert "router (192.168.0.1) isn't answering" in net.internet_check()["findings"][0]


def test_endpoints():
    from fastapi.testclient import TestClient
    from backend.api.app import app
    from core.config import settings
    h = {"Authorization": f"Bearer {settings.desktop_token}"}
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        assert {"interfaces", "gateway", "wifi", "tailscale"} <= set(c.get("/api/network/overview", headers=h).json())
        assert "exposed" in c.get("/api/network/connections", headers=h).json()
        assert "devices" in c.get("/api/network/devices", headers=h).json()
