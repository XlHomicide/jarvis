"""JARVIS Tool Intelligence – the unified read-only catalogue.

These tests pin that the catalogue composes all three sources (AI tools, modules, installed binaries) with the
brief's metadata fields, that it is read-only (no tool is executed, no heavy health refresh is forced), and that the
summary counts are consistent."""
from core import tool_registry
from core.orchestration.registry import registry


def test_catalogue_has_all_sections_and_summary():
    import agents  # noqa: F401  ensure tools are registered
    import modules  # noqa: F401  ensure modules are registered
    c = tool_registry.catalogue()
    assert set(c) == {"summary", "agents", "modules", "ai_tools", "binaries"}
    s = c["summary"]
    assert s["ai_tools"] == len(c["ai_tools"]) == len(registry.tools)
    assert s["agents"] == len(c["agents"]) == len(registry.agents)
    assert s["modules"] == len(c["modules"])
    assert s["binaries"] == len(c["binaries"])


def test_ai_tool_entry_carries_brief_fields():
    c = tool_registry.catalogue()
    assert c["ai_tools"], "there should be registered AI tools"
    t = c["ai_tools"][0]
    for field in ("name", "description", "category", "permissions", "installation_status", "available"):
        assert field in t
    assert "risk" in t["permissions"] and "desktop_only_approval" in t["permissions"]


def test_osint_and_cyber_binaries_are_catalogued():
    c = tool_registry.catalogue()
    names = {b["name"] for b in c["binaries"]}
    sources = {b["source"] for b in c["binaries"]}
    assert "OSINT Centre" in sources and "Cybersecurity Centre" in sources
    assert any("Sherlock" == n or n.startswith("Sherlock") for n in names)
    for b in c["binaries"]:
        assert "installed" in b and "installation_status" in b and "category" in b


def test_module_entry_fields_present_if_any_module():
    c = tool_registry.catalogue()
    for m in c["modules"]:
        for field in ("id", "name", "repository", "installed_version", "installation_status", "dependencies",
                      "configuration", "capabilities", "permissions"):
            assert field in m, field


def test_catalogue_is_readonly_no_heavy_refresh(monkeypatch):
    # manager.health must be called WITHOUT a forced refresh (refresh defaults to False)
    import modules  # noqa: F401
    from modules.manager import manager
    calls = []
    real = manager.health

    def spy(mid, refresh=False, deep=None):
        calls.append(refresh)
        return real(mid)

    monkeypatch.setattr(manager, "health", spy)
    tool_registry.catalogue()
    assert calls and not any(calls), "catalogue must not force a heavy health refresh"
