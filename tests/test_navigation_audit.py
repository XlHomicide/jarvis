"""Structural audit: one navigation config, no duplicate pages/routes/tools/modules, no broken links."""
from scripts import audit
from core.intelligence import ui_apps


def test_audit_is_clean():
    assert audit.run() == []


def test_hub_has_exactly_the_requested_items_in_order():
    ordered = [a.hub_label for a in sorted((a for a in ui_apps.APPS if a.hub is not None), key=lambda a: a.hub)]
    assert ordered == ["Dashboard", "AI Assistant", "Voice Centre", "Kali Terminal", "JARVIS City", "Agent HQ", "Modules", "Downloads",
                       "VPN Centre", "NEXUS Exchange", "Discord Bot Factory", "PS4 Tools", "Settings", "System Monitor"]


def test_served_config_is_single_source_and_has_no_second_settings_entry():
    lst = ui_apps.listing("desktop")
    visible = [a for a in lst if a["nav"]]
    assert len({a["route"] for a in visible}) == len(visible)
    assert [a["route"] for a in visible].count("settings") == 1


def test_rtm_lives_only_inside_ps4_tools():
    assert ui_apps.find("rtm tool").route == "sideapps"
    assert not any(a.route == "rtm" for a in ui_apps.APPS)
