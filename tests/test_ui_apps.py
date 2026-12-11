"""On-demand navigation and JARVIS applications: voice/text commands are understood instantly, sent only to the device
that asked, unbuilt applications are named honestly, and the AI knows which application is open."""
import pytest

import agents  # noqa: F401
from core.events import bus
from core.intelligence import ui_apps
from core.orchestration.registry import registry
from security.auth import Principal

DESK = Principal(username="owner", client="desktop")
PHONE = Principal(username="owner", client="remote")


@pytest.mark.parametrize("text,want", [
    ("JARVIS, open sidebar.", {"action": "sidebar", "visible": True}),
    ("open the sidebar", {"action": "sidebar", "visible": True}),
    ("Jarvis, hide sidebar", {"action": "sidebar", "visible": False}),
    ("JARVIS, close navigation.", {"action": "sidebar", "visible": False}),
    ("JARVIS, return to main assistant.", {"action": "open", "app": "assistant"}),
    ("JARVIS, close this application.", {"action": "close"}),
    ("JARVIS, pull up System Monitor.", {"action": "open", "app": "system"}),
    ("JARVIS, open System Control Centre.", {"action": "open", "app": "system"}),
    ("JARVIS, open File Commander.", {"action": "open", "app": "files"}),
    ("JARVIS, show me my AI models.", {"action": "open", "app": "ai-models"}),
    ("open the calendar please", {"action": "open", "app": "calendar"}),
    ("JARVIS, pull up Developer Studio.", {"action": "open", "app": "devstudio"}),
    ("JARVIS, open Network Centre.", {"action": "open", "app": "network"}),
    ("show me my network", {"action": "open", "app": "network"}),
    ("JARVIS, open Media Studio.", {"action": "open", "app": "media"}),
    ("open the mobile command centre", {"action": "open", "app": "mobile"}),
    ("show my paired devices", {"action": "open", "app": "mobile"}),
    ("open my phone calls", {"action": "open", "app": "calls"}),
    ("open the security centre", {"action": "open", "app": "security"}),
    ("open database manager", {"action": "open", "app": "database"}),
    ("open automation studio", {"action": "open", "app": "automation"}),
    ("show my automations", {"action": "open", "app": "automation"}),
])
def test_commands_understood(text, want):
    assert ui_apps.parse(text) == want


@pytest.mark.parametrize("text", [
    "open System Monitor and tell me why my computer is running slowly",      # mixed request → the AI
    "what's using all my RAM?", "show me the files in Downloads", "open firefox", "approve 12",
    "close the firefox window",
])
def test_everything_else_goes_to_the_ai(text):
    assert ui_apps.parse(text) is None


def _events():
    got = []
    q = bus.subscribe()
    return q, got


def test_navigation_goes_only_to_the_requesting_device(monkeypatch):
    sent = []
    monkeypatch.setattr(ui_apps.bus, "publish", lambda ev, data: sent.append((ev, data)))
    assert ui_apps.handle("open file commander", "remote") == "Opening File Commander."
    assert sent[-1] == ("ui.command", {"client": "remote", "action": "open", "app": "files", "route": "files"})
    assert ui_apps.handle("open the sidebar", "desktop") == "Opening JARVIS City – every application is a building."   # there is no sidebar: it opens the city
    assert sent[-1] == ("ui.command", {"client": "desktop", "action": "open", "app": "city", "route": "city"})
    n = len(sent)
    monkeypatch.setitem(ui_apps.PLANNED, "holodeck", "Holodeck")
    assert "isn't built yet" in ui_apps.handle("open the holodeck", "desktop") and len(sent) == n    # nothing fake opened


def test_close_returns_to_assistant_and_names_the_app(monkeypatch):
    sent = []
    monkeypatch.setattr(ui_apps.bus, "publish", lambda ev, data: sent.append((ev, data)))
    ui_apps.set_open("desktop", "system")
    assert ui_apps.handle("close this application", "desktop") == "Closed System Monitor. Back to the main assistant."
    assert sent[-1][1]["route"] == "command"


def test_ai_context_and_tools(monkeypatch):
    sent = []
    monkeypatch.setattr(ui_apps.bus, "publish", lambda ev, data: sent.append((ev, data)))
    ui_apps.set_open("desktop", "files")
    assert "desktop: File Commander" in ui_apps.open_apps()
    r = registry.execute("open_jarvis_app", {"app": "System Monitor"}, PHONE)
    ui = [d for ev, d in sent if ev == "ui.command"]
    assert r["ok"] and r["result"]["opened"] and ui[-1]["client"] == "remote" and ui[-1]["route"] == "system"
    monkeypatch.setitem(ui_apps.PLANNED, "holodeck", "Holodeck")      # an app that isn't built is named honestly
    r = registry.execute("open_jarvis_app", {"app": "Holodeck"}, DESK)
    assert r["ok"] and r["result"]["opened"] is False and "not built yet" in r["result"]["detail"]
    assert registry.tools["open_jarvis_app"].risk == "safe"           # showing a screen grants nothing


def test_chat_handles_navigation_without_the_ai(monkeypatch):
    from core.intelligence import engine
    monkeypatch.setattr(engine, "_run_loop", lambda *a, **k: pytest.fail("the AI must not be called"))
    cid = engine.new_conversation("desktop", "nav")
    r = engine.chat("JARVIS, open File Commander.", DESK, cid)
    assert r["reply"] == "Opening File Commander." and r["model"] == "jarvis:interface"


def test_every_registry_route_is_a_real_page():
    import re
    from pathlib import Path
    views = Path(__file__).resolve().parent.parent / "web/frontend/js/views.js"
    keys = set(re.search(r"export const views = \{([^}]*)\}", views.read_text()).group(1).replace(" ", "").split(","))
    assert {a.route for a in ui_apps.APPS} <= keys
