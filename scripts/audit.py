"""Structural audit of JARVIS: finds duplicate navigation entries, duplicate/conflicting routes, orphan pages, duplicate
tool and module registrations and broken links. Exit code 1 if anything is found. Run: python -m scripts.audit"""
from __future__ import annotations

import os
import re
import sys
from collections import Counter
from pathlib import Path

os.environ.setdefault("JARVIS_OFFLINE_TESTS", "1")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _walk(routes, prefix=""):
    for r in routes:
        sub = getattr(r, "router", None) or (r if hasattr(r, "routes") and not hasattr(r, "path") else None)
        if sub is not None and hasattr(sub, "routes") and not hasattr(r, "methods"):
            yield from _walk(sub.routes, prefix + (getattr(r, "prefix", "") or ""))
        elif hasattr(r, "path"):
            yield prefix + r.path, sorted(getattr(r, "methods", None) or ["WS"])


def run() -> list[str]:
    problems: list[str] = []
    import agents  # noqa: F401
    import modules  # noqa: F401
    from backend.api.app import app
    from core.intelligence import ui_apps
    from core.orchestration.registry import registry
    from modules.manager import manager

    # ---- navigation registry
    apps = ui_apps.APPS
    for field in ("id", "route", "name"):
        for val, n in Counter(getattr(a, field) for a in apps).items():
            if n > 1 and not (field == "route" and val == "settings"):
                problems.append(f"nav: duplicate {field} '{val}' x{n}")
    vis = [a for a in apps if a.nav]
    for route, n in Counter(a.route for a in vis).items():
        if n > 1:
            problems.append(f"nav: route '{route}' appears {n} times in the visible navigation")
    hubs = [a for a in apps if a.hub is not None]
    for pos, n in Counter(a.hub for a in hubs).items():
        if n > 1:
            problems.append(f"hub: position {pos} used {n} times")
    # ---- views vs routes
    views_src = (ROOT / "web/frontend/js/views.js").read_text()
    keys = set(re.search(r"export const views = \{([^}]*)\}", views_src).group(1).replace(" ", "").replace("\n", "").split(","))
    keys.discard("")
    routes = {a.route for a in apps}
    for r in sorted(routes - keys):
        problems.append(f"nav: route '{r}' has no page in views.js")
    for r in sorted(keys - routes):
        problems.append(f"views: page '{r}' is not reachable from the navigation registry (orphan or duplicate page)")
    # ---- frontend: hard-coded navigation lists must not exist
    app_js = (ROOT / "web/frontend/js/app.js").read_text()
    if re.search(r"const NAV\s*=\s*\[", app_js):
        problems.append("frontend: app.js still contains its own hard-coded NAV list")
    hub_js = (ROOT / "web/frontend/js/hub.js").read_text()
    if re.search(r"const NODES\s*=\s*\[", hub_js):
        problems.append("frontend: hub.js still contains its own hard-coded node list")
    for f in (ROOT / "web/frontend/js").glob("*.js"):
        txt = f.read_text()
        for m in re.finditer(r'href:\s*[`"\']#/([a-z0-9_-]+)', txt):
            if m.group(1) not in routes:
                problems.append(f"link: {f.name} links to unknown page '#/{m.group(1)}'")
        for m in re.finditer(r'location\.hash\s*=\s*[`"\']#/([a-z0-9_-]+)', txt):
            if m.group(1) not in routes:
                problems.append(f"link: {f.name} navigates to unknown page '#/{m.group(1)}'")
    # ---- backend endpoints
    seen = Counter()
    for path, methods in _walk(app.routes):
        for m in methods:
            seen[(m, path)] += 1
    for (m, p), n in seen.items():
        if n > 1:
            problems.append(f"api: {m} {p} registered {n} times")
    # ---- tools / modules
    for name, n in registry.duplicates.items():
        problems.append(f"tools: '{name}' registered {n + 1} times (later registration silently replaced the earlier one)")
    for mid, n in manager.duplicates.items():
        problems.append(f"modules: '{mid}' registered {n + 1} times")
    return problems


if __name__ == "__main__":
    p = run()
    print("\n".join(p) if p else "audit clean")
    sys.exit(1 if p else 0)
