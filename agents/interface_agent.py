"""INTERFACE AGENT – opens and closes JARVIS applications and the on-demand navigation panel on the requesting device.
Navigation only changes what is shown; it never grants a permission (see core/intelligence/ui_apps.py)."""
from __future__ import annotations

from core.intelligence import ui_apps
from core.orchestration.registry import registry

I = "interface"


@registry.tool(I, "open_jarvis_app",
               "Open a JARVIS application on the owner's screen (the device the request came from), e.g. 'System Control "
               "Centre', 'File Commander', 'AI Model Manager', 'Diagnostics', 'Modules', 'PS4 Tools', 'Calendar', "
               "'Main Assistant'. Returns what was opened, or that the application does not exist yet.",
               {"type": "object", "properties": {"app": {"type": "string"}}, "required": ["app"]})
def open_jarvis_app(a, ctx):
    app = ui_apps.find(a["app"])
    if not app:
        p = ui_apps.planned(a["app"])
        return {"opened": False, "detail": f"{p} is not built yet." if p else f"No JARVIS application called '{a['app']}'.",
                "available": [x.name for x in ui_apps.APPS]}
    return {"opened": True, "app": app.name, "said": ui_apps.navigate({"action": "open", "app": app.id}, ctx.principal.client)}


@registry.tool(I, "close_jarvis_app", "Close the open JARVIS application and return to the main assistant.")
def close_jarvis_app(a, ctx):
    return {"said": ui_apps.navigate({"action": "close"}, ctx.principal.client)}


@registry.tool(I, "jarvis_navigation", "Show or hide the JARVIS navigation panel (there is no permanent sidebar).",
               {"type": "object", "properties": {"visible": {"type": "boolean"}}, "required": ["visible"]})
def jarvis_navigation(a, ctx):
    return {"said": ui_apps.navigate({"action": "sidebar", "visible": bool(a["visible"])}, ctx.principal.client)}
