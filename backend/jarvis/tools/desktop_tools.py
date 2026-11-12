"""Desktop control tools: applications, windows, input, screen, accessibility."""

from __future__ import annotations

import base64
import os
import shlex
import shutil
from pathlib import Path
from typing import Any, Literal

from jarvis.ai.tools import RiskAssessment, ToolContext, ToolResult, tool
from jarvis.security.command_policy import Risk
from jarvis.services.desktop import DesktopUnavailable


def _res(d: dict[str, Any]) -> ToolResult:
    ok = bool(d.get("ok"))
    return ToolResult(ok, d.get("summary", ""), {k: v for k, v in d.items() if k not in ("ok", "summary", "error")},
                      error=d.get("error", ""), verified=d.get("verified"))


def _guard(fn):
    async def wrapper(ctx, *a, **kw):
        try:
            return await fn(ctx, *a, **kw)
        except DesktopUnavailable as exc:
            return ToolResult.fail(str(exc))
    wrapper.__name__ = fn.__name__
    wrapper.__signature__ = __import__("inspect").signature(fn)  # type: ignore[attr-defined]
    wrapper.__annotations__ = fn.__annotations__
    return wrapper


@tool("desktop_info", "Display server (X11/Wayland), desktop environment and available automation tools.", "desktop")
async def desktop_info(ctx: ToolContext) -> ToolResult:
    info = ctx.app.desktop.redetect()
    return ToolResult(True, f"{info.session_type} session on {info.desktop or 'unknown desktop'}, backend {info.backend}",
                      {**info.to_dict(), "atspi": ctx.app.atspi.status()})


@tool("list_applications", "Search installed desktop applications by name/keyword (empty query lists all).", "desktop")
async def list_applications(ctx: ToolContext, query: str = "") -> ToolResult:
    if query:
        rows = [dict(a.to_dict(), score=round(s, 2)) for s, a in ctx.app.desktop.apps.search(query, 15)]
    else:
        rows = [a.to_dict() for a in ctx.app.desktop.apps.all()]
    return ToolResult(True, f"{len(rows)} application(s)", [{k: r[k] for k in ("id", "name", "executable", "comment") if k in r} for r in rows[:300]])


@tool("launch_application", "Open an application by natural name (e.g. 'discord', 'terminal', 'chrome', 'vs code'), "
      "optionally with files/URLs. Verifies the window actually appears.", "desktop", Risk.LOW, mutates=False, timeout=40,
      params={"name": "application name as the user said it", "files": "files or URLs to open with it",
              "new_instance": "open another window even if already running"})
@_guard
async def launch_application(ctx: ToolContext, name: str, files: list[str] | None = None, args: list[str] | None = None,
                             new_instance: bool = False) -> ToolResult:
    s = ctx.app.settings.current.desktop
    files = [os.path.expanduser(f) for f in (files or [])]
    res = await ctx.app.desktop.launch(name, s.app_aliases, args=args, files=files, new_instance=new_instance,
                                       verify_timeout=s.launch_verify_timeout)
    return _res(res)


@tool("close_application", "Close an application gracefully (or force-terminate it).", "desktop", Risk.MEDIUM, timeout=30,
      summary=lambda a: f"close {a.get('name')}" + (" (force)" if a.get("force") else ""))
@_guard
async def close_application(ctx: ToolContext, name: str, force: bool = False) -> ToolResult:
    return _res(await ctx.app.desktop.close_app(name, force=force))


@tool("restart_application", "Close and relaunch an application, verifying it comes back.", "desktop", Risk.MEDIUM, timeout=60,
      summary=lambda a: f"restart {a.get('name')}")
@_guard
async def restart_application(ctx: ToolContext, name: str) -> ToolResult:
    closed = await ctx.app.desktop.close_app(name, force=True)
    s = ctx.app.settings.current.desktop
    launched = await ctx.app.desktop.launch(name, s.app_aliases, new_instance=True, verify_timeout=s.launch_verify_timeout)
    ok = bool(launched.get("ok"))
    return ToolResult(ok, f"{name} restarted" if ok else "", {"close": closed, "launch": launched},
                      error="" if ok else launched.get("error", "relaunch failed"), verified=launched.get("verified"))


@tool("list_windows", "List open windows (id, title, class, process, geometry, which is active).", "desktop")
@_guard
async def list_windows(ctx: ToolContext, query: str = "") -> ToolResult:
    wins = await (ctx.app.desktop.find_windows(query) if query else ctx.app.desktop.list_windows())
    return ToolResult(True, f"{len(wins)} window(s)", [w.to_dict() for w in wins])


def _win_risk(ctx: ToolContext, args: dict[str, Any]) -> RiskAssessment:
    if args.get("action") == "close":
        return RiskAssessment(Risk.MEDIUM, ["closing a window may discard unsaved work"], f"close window {args.get('window')}")
    return RiskAssessment(Risk.LOW, [], f"{args.get('action')} window {args.get('window')}")


@tool("window_action", "Focus, minimise, maximise, unmaximise, fullscreen, move/resize or close a window. "
      "'window' may be a window id (0x...), a PID or an app/title search.", "desktop", Risk.LOW, risk_fn=_win_risk, mutates=False)
@_guard
async def window_action(ctx: ToolContext, window: str,
                        action: Literal["focus", "minimize", "maximize", "unmaximize", "fullscreen", "move_resize", "close", "restore"],
                        geometry: list[int] | None = None) -> ToolResult:
    wins = await ctx.app.desktop.find_windows(window)
    if not wins:
        return ToolResult.fail(f"No window matches '{window}'.")
    target = wins[0]
    res = await ctx.app.desktop.window_action(target.id, action, geometry)
    return ToolResult(bool(res.get("ok")), f"{action} → '{target.title}'", {"window": target.to_dict(), **res},
                      error=res.get("error", ""), verified=res.get("verified"))


@tool("open_path", "Open a file, folder or URL with its default application (e.g. Downloads folder, a PDF, a website).", "desktop",
      Risk.LOW, mutates=False, timeout=30)
@_guard
async def open_path(ctx: ToolContext, target: str) -> ToolResult:
    t = target.strip()
    special = {"downloads": "~/Downloads", "documents": "~/Documents", "desktop": "~/Desktop", "home": "~",
               "pictures": "~/Pictures", "music": "~/Music", "videos": "~/Videos", "trash": "trash:///"}
    t = special.get(t.lower().replace("my ", "").replace(" folder", "").strip(), t)
    return _res(await ctx.app.desktop.open_path(t))


@tool("open_project", "Open a registered project in the file manager or code editor.", "desktop", Risk.LOW, mutates=False, timeout=40)
@_guard
async def open_project(ctx: ToolContext, project: str, with_app: Literal["file_manager", "editor", "terminal"] = "file_manager") -> ToolResult:
    try:
        p = ctx.app.projects.require(project)
    except KeyError as exc:
        return ToolResult.fail(str(exc))
    if with_app == "file_manager":
        return _res(await ctx.app.desktop.open_path(p["path"]))
    if with_app == "terminal":
        return await _open_terminal(ctx, p["path"], None)
    s = ctx.app.settings.current.desktop
    editor = s.editor_command or ("code" if shutil.which("code") else ("codium" if shutil.which("codium") else "text editor"))
    return _res(await ctx.app.desktop.launch(editor, s.app_aliases, files=[p["path"]], new_instance=True,
                                             verify_timeout=s.launch_verify_timeout))


def _terminal_argv(ctx: ToolContext, cwd: str | None, command: str | None) -> list[str]:
    s = ctx.app.settings.current.desktop
    if s.terminal_command:
        base = shlex.split(s.terminal_command)
    else:
        base = next(([t] for t in ("qterminal", "xfce4-terminal", "gnome-terminal", "konsole", "kitty", "alacritty",
                                   "terminator", "x-terminal-emulator", "xterm") if shutil.which(t)), [])
    if not base:
        raise DesktopUnavailable("No terminal emulator found.")
    exe = os.path.basename(base[0])
    argv = list(base)
    if cwd:
        if exe == "qterminal":
            argv += ["-w", cwd]
        elif exe in ("xfce4-terminal", "gnome-terminal", "terminator"):
            argv += [f"--working-directory={cwd}"]
        elif exe == "konsole":
            argv += ["--workdir", cwd]
        elif exe in ("kitty",):
            argv += ["--directory", cwd]
        elif exe == "alacritty":
            argv += ["--working-directory", cwd]
    if command:
        inner = f"{command}; echo; echo '[JARVIS] command finished — press Enter to close'; read -r _"
        if exe == "gnome-terminal":
            argv += ["--", "bash", "-c", inner]
        elif exe == "xfce4-terminal":
            argv += ["-x", "bash", "-c", inner]
        elif exe in ("kitty", "alacritty"):
            argv += ["-e", "bash", "-c", inner] if exe == "alacritty" else ["bash", "-c", inner]
        elif exe == "qterminal":
            argv += ["-e", f"bash -c {shlex.quote(inner)}"]
        else:
            argv += ["-e", "bash", "-c", inner]
    return argv


async def _open_terminal(ctx: ToolContext, cwd: str | None, command: str | None) -> ToolResult:
    cwd = os.path.expanduser(cwd) if cwd else str(Path.home())
    if not os.path.isdir(cwd):
        return ToolResult.fail(f"Directory not found: {cwd}")
    argv = _terminal_argv(ctx, cwd, command)
    names = [os.path.basename(argv[0]), "terminal"]
    res = await ctx.app.desktop.spawn_and_verify(argv, "Terminal", names,
                                                 ctx.app.settings.current.desktop.launch_verify_timeout,
                                                 launcher_role=True)
    return _res(res)


def _terminal_risk(ctx: ToolContext, args: dict[str, Any]) -> RiskAssessment:
    cmd = args.get("command")
    if not cmd:
        return RiskAssessment(Risk.LOW, [], "open a terminal" + (f" in {args.get('cwd')}" if args.get("cwd") else ""))
    a = ctx.app.command_policy.analyze(cmd)
    return RiskAssessment(max(a.risk, Risk.MEDIUM) if a.risk > Risk.LOW else Risk.MEDIUM, a.reasons,
                          f"open a terminal and run: {cmd}")


@tool("open_terminal", "Open a visible terminal window, optionally in a directory and running a command (useful for interactive "
      "programs or commands needing your sudo password).", "desktop", Risk.LOW, risk_fn=_terminal_risk, mutates=False, timeout=40)
@_guard
async def open_terminal(ctx: ToolContext, cwd: str | None = None, command: str | None = None) -> ToolResult:
    return await _open_terminal(ctx, cwd, command)


@tool("mouse_action", "Move the mouse / click / double-click / scroll at screen coordinates.", "desktop", Risk.MEDIUM,
      summary=lambda a: f"mouse {a.get('action')} at ({a.get('x')}, {a.get('y')})")
@_guard
async def mouse_action(ctx: ToolContext, action: Literal["move", "click", "double_click", "down", "up", "scroll_up", "scroll_down"],
                       x: int | None = None, y: int | None = None, button: int = 1, clicks: int = 1) -> ToolResult:
    if not ctx.app.settings.current.desktop.allow_input_control:
        return ToolResult.fail("Mouse/keyboard control is disabled in Settings → Desktop.")
    res = await ctx.app.desktop.mouse(action, x, y, button=button, clicks=clicks)
    return ToolResult(bool(res.get("ok")), f"mouse {action}", res, error=res.get("error", ""), verified=res.get("ok"))


async def _kbd_risk(ctx: ToolContext, args: dict[str, Any]) -> RiskAssessment:
    text = args.get("text") or ""
    keys = args.get("keys") or ""
    summary = f"type {text[:60]!r}" if text else f"press {keys}"
    risk, reasons = Risk.MEDIUM, ["sends keystrokes to the desktop"]
    try:
        win = None
        if args.get("window"):
            wins = await ctx.app.desktop.find_windows(args["window"])
            win = wins[0] if wins else None
        else:
            win = await ctx.app.desktop.active_window()
        if win and win.is_terminal and text and ("\n" in text or "Return" in keys or "KP_Enter" in keys):
            for line in [x for x in text.splitlines() if x.strip()]:
                a = ctx.app.command_policy.analyze(line)
                if a.risk > risk:
                    risk = a.risk
                reasons += [f"typed into terminal: {r}" for r in a.reasons]
            summary = f"type command(s) into terminal '{win.title}': {text.strip()[:80]}"
    except DesktopUnavailable:
        pass
    return RiskAssessment(risk, reasons, summary)


@tool("keyboard_input", "Type text and/or press key combos (e.g. 'ctrl+l', 'Return', 'alt+F4') in the focused or given window. "
      "Text typed into a terminal is safety-checked as a command.", "desktop", Risk.MEDIUM, risk_fn=_kbd_risk)
@_guard
async def keyboard_input(ctx: ToolContext, text: str | None = None, keys: str | None = None, window: str | None = None) -> ToolResult:
    if not ctx.app.settings.current.desktop.allow_input_control:
        return ToolResult.fail("Mouse/keyboard control is disabled in Settings → Desktop.")
    wid = None
    if window:
        wins = await ctx.app.desktop.find_windows(window)
        if not wins:
            return ToolResult.fail(f"No window matches '{window}'")
        wid = wins[0].id
    res = await ctx.app.desktop.keyboard(text=text, keys=keys, window_id=wid)
    return ToolResult(bool(res.get("ok")), "keystrokes sent", res, error=res.get("error", ""), verified=None)


@tool("take_screenshot", "Capture the screen, a window or a region to a PNG file.", "desktop", timeout=30)
@_guard
async def take_screenshot(ctx: ToolContext, window: str | None = None, region: list[int] | None = None) -> ToolResult:
    wid = None
    if window:
        wins = await ctx.app.desktop.find_windows(window)
        if not wins:
            return ToolResult.fail(f"No window matches '{window}'")
        wid = wins[0].id
    res = await ctx.app.desktop.screenshot(window_id=wid, region=region)
    return ToolResult(bool(res.get("ok")), f"screenshot saved to {res.get('path')}" if res.get("ok") else "", res,
                      error=res.get("error", ""), verified=res.get("ok"))


@tool("describe_screen", "Take a screenshot and use vision AI to describe what's on screen or answer a question about it "
      "(e.g. find where a button is).", "desktop", timeout=120)
@_guard
async def describe_screen(ctx: ToolContext, question: str = "Describe what is on the screen.") -> ToolResult:
    if not ctx.app.llm.configured():
        return ToolResult.fail("Vision needs the OpenAI API to be configured.")
    shot = await ctx.app.desktop.screenshot()
    if not shot.get("ok"):
        return ToolResult.fail(shot.get("error", "screenshot failed"))
    path = Path(shot["path"])
    img = path.read_bytes()
    if len(img) > 15_000_000:
        return ToolResult.fail("screenshot too large for vision analysis")
    url = "data:image/png;base64," + base64.b64encode(img).decode()
    prompt = (f"{question}\nThe screenshot is {shot['width']}x{shot['height']} pixels. If asked to locate something, "
              "give approximate pixel coordinates (x, y) of its centre.")
    comp = await ctx.app.llm.complete([{"role": "user", "content": prompt, "images": [url]}],
                                      model=ctx.app.llm.model("vision"), agent=ctx.agent, max_output_tokens=1200)
    return ToolResult(True, comp.text[:300], {"answer": comp.text, "screenshot": str(path),
                                               "size": [shot["width"], shot["height"]]})


@tool("accessibility_find", "Find UI elements via AT-SPI accessibility (by app name, element name and/or role such as "
      "'push button', 'menu item', 'text'). Returns element paths usable with accessibility_action.", "desktop", timeout=30)
async def accessibility_find(ctx: ToolContext, app: str = "", name: str = "", role: str = "") -> ToolResult:
    try:
        if not app and not name and not role:
            rows = await ctx.app.atspi.list_apps()
            return ToolResult(True, f"{len(rows)} accessible applications", rows)
        rows = await ctx.app.atspi.find(app, name, role)
        return ToolResult(True, f"{len(rows)} element(s) found", rows)
    except Exception as exc:
        return ToolResult.fail(f"AT-SPI unavailable: {exc}")


@tool("accessibility_tree", "Inspect the accessibility tree below an element path ('' = all apps).", "desktop", timeout=30)
async def accessibility_tree(ctx: ToolContext, path: str = "", depth: int = 3) -> ToolResult:
    try:
        return ToolResult(True, data=await ctx.app.atspi.tree(path, max(1, min(depth, 6))))
    except Exception as exc:
        return ToolResult.fail(f"AT-SPI error: {exc}")


@tool("accessibility_action", "Perform an action on an accessible element: click/press/activate, focus, or set_text.", "desktop",
      Risk.MEDIUM, timeout=30, summary=lambda a: f"{a.get('action')} UI element {a.get('path')}")
async def accessibility_action(ctx: ToolContext, path: str, action: str = "click", text: str | None = None) -> ToolResult:
    try:
        res = await ctx.app.atspi.act(path, action, text)
    except Exception as exc:
        return ToolResult.fail(f"AT-SPI error: {exc}")
    return ToolResult(bool(res.get("ok")), f"{action} performed" if res.get("ok") else "", res, error=res.get("error", ""),
                      verified=res.get("ok"))
