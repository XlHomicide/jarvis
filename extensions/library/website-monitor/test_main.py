from jarvis_ext import PermissionDenied, TestAPI

import main


class Api(TestAPI):
    def __init__(self, statuses, perms=("network", "notify")):
        super().__init__(permissions=list(perms))
        self.statuses, self.notes = statuses, []

    def http_get(self, url, params=None, timeout=15):
        self.require("network")
        s = self.statuses[url]
        if isinstance(s, Exception):
            raise s
        return {"status": s, "elapsed_ms": 42}

    def notify(self, title, body="", level="info"):
        self.require("notify")
        self.notes.append((title, body, level))
        return {}


def make(statuses, **kw):
    api = Api(statuses, **kw)
    main.register(api)
    return api


def test_check_up_and_normalises_url():
    r = make({"https://example.com": 200}).invoke("website_check", {"url": "example.com"})
    assert r == {"url": "https://example.com", "up": True, "status": 200, "ms": 42}


def test_check_down_on_error_and_5xx():
    api = make({"https://a.test": 503, "https://b.test": TimeoutError("timed out")})
    assert api.invoke("website_check", {"url": "https://a.test"})["up"] is False
    r = api.invoke("website_check", {"url": "https://b.test"})
    assert r["up"] is False and "timed out" in r["error"]


def test_watch_and_alert_on_change():
    api = make({"https://a.test": 200})
    api.invoke("website_watch", {"url": "https://a.test"})
    assert api.invoke("website_check_all")["down"] == []
    assert api.notes == []            # first check establishes state, no alert
    api.statuses["https://a.test"] = 500
    r = api.invoke("website_check_all")
    assert r["down"] == ["https://a.test"] and api.notes[0][0] == "Website DOWN"


def test_remove_unknown_raises():
    api = make({})
    try:
        api.invoke("website_watch", {"url": "https://nope.test", "action": "remove"})
    except ValueError:
        return
    raise AssertionError("expected ValueError")


def test_network_permission_required():
    api = make({"https://a.test": 200}, perms=())
    try:
        api.invoke("website_check", {"url": "https://a.test"})
    except PermissionDenied:
        return
    raise AssertionError("expected PermissionDenied")
