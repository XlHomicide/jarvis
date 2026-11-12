"""AT-SPI accessibility inspection and interaction.

Uses the system ``pyatspi`` bindings (``sudo apt install python3-pyatspi``)
when available. Elements are addressed by a path string ``"a/c/c/..."`` of
child indexes from the desktop root so the AI can refer back to them.
All calls run in a worker thread because pyatspi is blocking.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

log = logging.getLogger("jarvis.atspi")

_pyatspi = None
_import_error = ""


def _load():
    global _pyatspi, _import_error
    if _pyatspi is not None or _import_error:
        return _pyatspi
    try:
        import pyatspi  # type: ignore

        _pyatspi = pyatspi
    except Exception as exc:  # pragma: no cover - environment dependent
        _import_error = f"{type(exc).__name__}: {exc}"
    return _pyatspi


def available() -> tuple[bool, str]:
    mod = _load()
    if mod is None:
        return False, f"pyatspi not importable ({_import_error}). Install python3-pyatspi and create the venv with --system-site-packages."
    return True, ""


def _node_info(acc, path: str) -> dict[str, Any]:
    info: dict[str, Any] = {"path": path}
    try:
        info["name"] = acc.name or ""
        info["role"] = acc.getRoleName()
        info["children"] = acc.childCount
    except Exception as exc:
        info["error"] = str(exc)
        return info
    try:
        states = acc.getState().getStates()
        mod = _load()
        names = []
        for st in states:
            n = mod.stateToString(st) if hasattr(mod, "stateToString") else str(st)
            if n in ("focused", "selected", "checked", "enabled", "visible", "showing", "editable", "focusable", "sensitive"):
                names.append(n)
        info["states"] = names
    except Exception:
        pass
    try:
        comp = acc.queryComponent()
        ext = comp.getExtents(0)  # screen coordinates
        info["bounds"] = [ext.x, ext.y, ext.width, ext.height]
    except Exception:
        pass
    try:
        act = acc.queryAction()
        info["actions"] = [act.getName(i) for i in range(act.nActions)]
    except Exception:
        pass
    try:
        txt = acc.queryText()
        content = txt.getText(0, min(txt.characterCount, 300))
        if content:
            info["text"] = content
    except Exception:
        pass
    return info


def _resolve_path(path: str):
    mod = _load()
    desktop = mod.Registry.getDesktop(0)
    node = desktop
    if not path:
        return desktop
    for part in path.split("/"):
        idx = int(part)
        node = node.getChildAtIndex(idx)
        if node is None:
            raise LookupError(f"no element at path {path}")
    return node


def _list_apps_sync() -> list[dict[str, Any]]:
    mod = _load()
    desktop = mod.Registry.getDesktop(0)
    out = []
    for i in range(desktop.childCount):
        try:
            app = desktop.getChildAtIndex(i)
            if app is None:
                continue
            out.append({"path": str(i), "name": app.name, "windows": app.childCount})
        except Exception:
            continue
    return out


def _find_sync(app_name: str, name: str, role: str, max_nodes: int, max_results: int) -> list[dict[str, Any]]:
    mod = _load()
    desktop = mod.Registry.getDesktop(0)
    results: list[dict[str, Any]] = []
    visited = 0
    app_name_l, name_l, role_l = app_name.lower(), name.lower(), role.lower()
    for i in range(desktop.childCount):
        app = desktop.getChildAtIndex(i)
        if app is None:
            continue
        if app_name_l and app_name_l not in (app.name or "").lower():
            continue
        stack = [(app, str(i), 0)]
        while stack and visited < max_nodes and len(results) < max_results:
            node, path, depth = stack.pop()
            visited += 1
            try:
                nname = (node.name or "").lower()
                nrole = node.getRoleName().lower()
            except Exception:
                continue
            if (not name_l or name_l in nname) and (not role_l or role_l in nrole) and (name_l or role_l) and depth > 0:
                results.append(_node_info(node, path))
            if depth < 30:
                try:
                    count = node.childCount
                except Exception:
                    count = 0
                for c in range(min(count, 400) - 1, -1, -1):
                    try:
                        child = node.getChildAtIndex(c)
                    except Exception:
                        child = None
                    if child is not None:
                        stack.append((child, f"{path}/{c}", depth + 1))
    return results


def _tree_sync(path: str, depth: int, max_nodes: int) -> dict[str, Any]:
    root = _resolve_path(path)
    count = [0]

    def walk(node, p, d):
        count[0] += 1
        info = _node_info(node, p)
        if d < depth and count[0] < max_nodes:
            kids = []
            try:
                n = node.childCount
            except Exception:
                n = 0
            for c in range(min(n, 60)):
                try:
                    ch = node.getChildAtIndex(c)
                except Exception:
                    ch = None
                if ch is not None and count[0] < max_nodes:
                    kids.append(walk(ch, f"{p}/{c}" if p else str(c), d + 1))
            if kids:
                info["items"] = kids
        return info

    return walk(root, path, 0)


def _act_sync(path: str, action: str, text: str | None) -> dict[str, Any]:
    node = _resolve_path(path)
    if action == "set_text":
        try:
            et = node.queryEditableText()
            et.setTextContents(text or "")
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": f"element is not editable: {exc}"}
    if action == "focus":
        try:
            ok = node.queryComponent().grabFocus()
            return {"ok": bool(ok)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
    try:
        act = node.queryAction()
    except Exception:
        return {"ok": False, "error": "element exposes no actions"}
    names = [act.getName(i) for i in range(act.nActions)]
    wanted = action.lower()
    for i, n in enumerate(names):
        if n.lower() == wanted or (wanted in ("click", "press", "activate") and n.lower() in ("click", "press", "activate", "jump", "open")):
            ok = act.doAction(i)
            return {"ok": bool(ok), "action": n}
    return {"ok": False, "error": f"action '{action}' not available; element supports {names}"}


class AtspiService:
    def __init__(self, timeout: float = 15.0):
        self.timeout = timeout

    def status(self) -> dict[str, Any]:
        ok, err = available()
        return {"available": ok, "error": err}

    async def _run(self, fn, *args):
        ok, err = available()
        if not ok:
            raise RuntimeError(err)
        return await asyncio.wait_for(asyncio.to_thread(fn, *args), timeout=self.timeout)

    async def list_apps(self) -> list[dict[str, Any]]:
        return await self._run(_list_apps_sync)

    async def find(self, app: str = "", name: str = "", role: str = "", max_results: int = 25) -> list[dict[str, Any]]:
        return await self._run(_find_sync, app, name, role, 6000, max_results)

    async def tree(self, path: str = "", depth: int = 3, max_nodes: int = 250) -> dict[str, Any]:
        return await self._run(_tree_sync, path, depth, max_nodes)

    async def act(self, path: str, action: str = "click", text: str | None = None) -> dict[str, Any]:
        return await self._run(_act_sync, path, action, text)
