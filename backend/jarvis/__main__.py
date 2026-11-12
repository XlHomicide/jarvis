"""JARVIS command-line interface.

    jarvis serve [--port N] [--recovery] [--no-ui]   start JARVIS (HUD at http://127.0.0.1:8770)
    jarvis ui                                      open the HUD window
    jarvis launch                                  start JARVIS if needed and open the HUD (desktop shortcut)
    jarvis doctor [--json]                         inspect this machine (no secrets printed)
    jarvis set-key                                 store the OpenAI API key (encrypted)
    jarvis import-env PATH                         import OPENAI_API_KEY from an old install's .env
    jarvis ask "text"                              talk to a running JARVIS
    jarvis listen                                  toggle voice listening (bind to a hotkey)
    jarvis status | stop | emergency-stop | resume
    jarvis backup [create|list|validate NAME|restore NAME]
    jarvis rollback [UPDATE_ID]                    undo the last self-update
    jarvis token [--rotate]                        print the HUD URL with the owner token
    jarvis version
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

from jarvis import __version__


def _paths():
    from jarvis.core.paths import get_paths

    p = get_paths()
    p.ensure()
    return p


def _settings():
    from jarvis.core.config import SettingsManager

    return SettingsManager(_paths().settings).current


def _token() -> str:
    p = _paths().owner_token
    if not p.exists():
        from jarvis.core.db import Database
        from jarvis.security.auth import AuthManager

        db = Database(_paths().db)
        db.connect()
        db.migrate()
        AuthManager(db, p)
        db.close()
    return p.read_text().strip()


def _base_url() -> str:
    s = _settings()
    host = "127.0.0.1" if s.server.host in ("0.0.0.0", "127.0.0.1") else s.server.host
    return f"http://{host}:{s.server.port}"


def _api(method: str, path: str, body: dict | None = None, timeout: float = 600) -> dict:
    req = urllib.request.Request(_base_url() + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {_token()}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")
        raise SystemExit(f"JARVIS returned HTTP {exc.code}: {detail[:300]}")
    except urllib.error.URLError:
        raise SystemExit(f"JARVIS is not running at {_base_url()} (start it with: jarvis serve)")


def ui_url() -> str:
    return f"{_base_url()}/#token={_token()}"


def open_ui(url: str | None = None) -> bool:
    """Open the HUD in an app-mode window (Chromium/Chrome/Brave/Edge) or a normal browser."""
    url = url or ui_url()
    profile = _paths().home / "ui-profile"
    from jarvis.services.desktop.session import detect

    env = dict(os.environ)
    env.update(detect().env())
    for exe in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "brave-browser", "microsoft-edge"):
        path = shutil.which(exe)
        if path:
            subprocess.Popen([path, f"--app={url}", f"--user-data-dir={profile}", "--class=JARVIS", "--name=JARVIS",
                              "--window-size=1600,960", "--no-first-run", "--no-default-browser-check",
                              "--disable-features=Translate"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
            return True
    electron = Path(__file__).resolve().parents[2] / "desktop" / "electron"
    if (electron / "node_modules" / ".bin" / "electron").exists():
        subprocess.Popen([str(electron / "node_modules" / ".bin" / "electron"), str(electron), url], env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    for exe in ("firefox-esr", "firefox"):
        path = shutil.which(exe)
        if path:
            subprocess.Popen([path, "--new-window", url], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
            return True
    opener = shutil.which("xdg-open")
    if opener:
        subprocess.Popen([opener, url], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    return False


def cmd_serve(args: argparse.Namespace) -> None:
    from jarvis.app import serve
    from jarvis.app_context import AppContext
    from jarvis.core.logging import setup_logging

    paths = _paths()
    s = _settings()
    setup_logging(paths.logs, s.system.log_level, s.system.log_max_mb, s.system.log_backups, console=not args.quiet)
    ctx = AppContext(paths, recovery=args.recovery)
    open_after = s.server.open_ui_on_start and not args.no_ui

    def on_ready(host: str, port: int) -> None:
        print(f"\n  JARVIS {__version__} online — HUD: http://127.0.0.1:{port}/   (open with: jarvis ui)\n", flush=True)
        if args.recovery:
            print("  RECOVERY MODE: plugins, voice and bot supervision are disabled.\n", flush=True)
        if open_after:
            open_ui(f"http://127.0.0.1:{port}/#token={ctx.auth.owner_token}")

    try:
        asyncio.run(serve(ctx, args.host, args.port, on_ready=on_ready))
    except KeyboardInterrupt:
        pass


def cmd_doctor(args: argparse.Namespace) -> None:
    from jarvis.doctor import format_report, inspect_env

    r = inspect_env(scan_home=not args.no_scan)
    print(json.dumps(r, indent=2, default=str) if args.json else format_report(r))


def cmd_set_key(args: argparse.Namespace) -> None:
    from jarvis.security.secrets import CredentialStore

    key = os.environ.get("JARVIS_NEW_KEY") or getpass.getpass("OpenAI API key (input hidden): ").strip()
    if not key.startswith("sk-") or len(key) < 20:
        raise SystemExit("That doesn't look like an OpenAI API key (expected sk-...).")
    CredentialStore(_paths().secrets).set("OPENAI_API_KEY", key)
    print("Stored (encrypted) in", _paths().secrets / "credentials.enc")


def cmd_import_env(args: argparse.Namespace) -> None:
    from jarvis.security.secrets import CredentialStore, parse_env_file

    p = Path(os.path.expanduser(args.path))
    if p.is_dir():
        p = p / ".env"
    if not p.exists():
        raise SystemExit(f"{p} not found")
    data = parse_env_file(p)
    print(f"Found {len(data)} variables in {p}: {', '.join(sorted(data))}  (values not shown)")
    key = data.get("OPENAI_API_KEY")
    if not key:
        raise SystemExit("No OPENAI_API_KEY in that file.")
    if not args.yes and input("Import OPENAI_API_KEY into JARVIS' encrypted store? [y/N] ").strip().lower() != "y":
        raise SystemExit("Cancelled.")
    CredentialStore(_paths().secrets).set("OPENAI_API_KEY", key)
    print("OPENAI_API_KEY imported. The original file was not modified.")


def cmd_ask(args: argparse.Namespace) -> None:
    r = _api("POST", "/api/chat", {"message": " ".join(args.text), "wait": True})
    print(r.get("reply", r))


def cmd_listen(args: argparse.Namespace) -> None:
    r = _api("POST", "/api/voice/ptt/toggle", {})
    if not r.get("ok"):
        print(r.get("error", r))


def cmd_status(args: argparse.Namespace) -> None:
    r = _api("GET", "/api/status")
    print(f"JARVIS {r['version']} — up {r['uptime_s'] // 60} min — emergency stop: {r['emergency_stop']}")
    for k, v in r["subsystems"].items():
        print(f"  {k:<10} {v['status']:<12} {v['detail']}")


def cmd_stop(args: argparse.Namespace) -> None:
    print(_api("POST", "/api/system/shutdown", {}).get("message"))


def cmd_emergency(args: argparse.Namespace) -> None:
    print(_api("POST", "/api/security/emergency-stop", {}))


def cmd_resume(args: argparse.Namespace) -> None:
    print(_api("POST", "/api/security/resume", {}))


def _offline_ctx():
    from jarvis.core.config import SettingsManager
    from jarvis.core.db import Database

    paths = _paths()
    db = Database(paths.db)
    db.connect()
    db.migrate()
    return paths, db, SettingsManager(paths.settings)


def cmd_backup(args: argparse.Namespace) -> None:
    from jarvis.services.backups import BackupService

    paths, db, settings = _offline_ctx()
    svc = BackupService(paths, db, settings)
    action = args.action or "list"
    if action == "create":
        r = svc.create(args.name or "manual")
        print(f"Created {r['path']} ({r['size']} bytes) valid={r['valid']}")
    elif action == "list":
        for b in svc.list():
            print(f"{b['name']:<50} {b['size']:>10}  {b['kind']}")
    elif action == "validate":
        print(json.dumps(svc.validate(args.name), indent=2, default=str))
    elif action == "restore":
        if not args.yes and input(f"Restore {args.name}? Current data is backed up first. [y/N] ").strip().lower() != "y":
            raise SystemExit("Cancelled.")
        print(json.dumps(svc.restore(args.name), indent=2, default=str))
    db.close()


def cmd_rollback(args: argparse.Namespace) -> None:
    from jarvis.services.updater import Updater

    paths, db, settings = _offline_ctx()
    r = asyncio.run(Updater(db, settings, paths).rollback(args.update_id))
    print(json.dumps(r, indent=2))
    db.close()


def cmd_token(args: argparse.Namespace) -> None:
    if args.rotate:
        from jarvis.core.db import Database
        from jarvis.security.auth import AuthManager

        db = Database(_paths().db)
        db.connect()
        AuthManager(db, _paths().owner_token).rotate_owner_token()
        db.close()
        print("Owner token rotated (restart JARVIS for it to take effect).")
    print(ui_url())


def _running() -> bool:
    try:
        with urllib.request.urlopen(_base_url() + "/api/health", timeout=2) as r:
            return json.loads(r.read().decode()).get("name") == "JARVIS"
    except (OSError, ValueError):
        return False


def cmd_launch(args: argparse.Namespace) -> None:
    """Desktop-shortcut entry point: open the HUD, starting JARVIS first if needed."""
    if _running():
        if not open_ui():
            print(ui_url())
        return
    log = _paths().logs / "console.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "ab") as fh:
        subprocess.Popen([sys.executable, "-m", "jarvis", "serve", "--quiet"], stdout=fh, stderr=fh, stdin=subprocess.DEVNULL,
                         start_new_session=True, env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])})
    # the server opens the HUD itself once it is ready (Settings → Server → open UI on start);
    # if that is disabled, open it here after the server answers
    if not _settings().server.open_ui_on_start:
        import time

        for _ in range(60):
            time.sleep(0.5)
            if _running():
                open_ui()
                return
        print(f"JARVIS did not start; see {log}")


def cmd_ui(args: argparse.Namespace) -> None:
    if not open_ui():
        print("No browser found. Open this URL manually:\n" + ui_url())


def main(argv: list[str] | None = None) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    ap = argparse.ArgumentParser(prog="jarvis", description="JARVIS — personal AI operating system")
    sub = ap.add_subparsers(dest="cmd")
    sp = sub.add_parser("serve", help="start JARVIS")
    sp.add_argument("--host")
    sp.add_argument("--port", type=int)
    sp.add_argument("--recovery", action="store_true", help="safe mode: no plugins, voice or bot supervision")
    sp.add_argument("--no-ui", action="store_true")
    sp.add_argument("--quiet", action="store_true")
    sp.set_defaults(fn=cmd_serve)
    dp = sub.add_parser("doctor", help="inspect this machine")
    dp.add_argument("--json", action="store_true")
    dp.add_argument("--no-scan", action="store_true", help="skip scanning home for other JARVIS installs")
    dp.set_defaults(fn=cmd_doctor)
    sub.add_parser("set-key", help="store OpenAI API key").set_defaults(fn=cmd_set_key)
    ip = sub.add_parser("import-env", help="import OPENAI_API_KEY from an old .env")
    ip.add_argument("path")
    ip.add_argument("-y", "--yes", action="store_true")
    ip.set_defaults(fn=cmd_import_env)
    ak = sub.add_parser("ask", help="send a message to running JARVIS")
    ak.add_argument("text", nargs="+")
    ak.set_defaults(fn=cmd_ask)
    sub.add_parser("listen", help="toggle voice listening").set_defaults(fn=cmd_listen)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    sub.add_parser("stop").set_defaults(fn=cmd_stop)
    sub.add_parser("emergency-stop").set_defaults(fn=cmd_emergency)
    sub.add_parser("resume").set_defaults(fn=cmd_resume)
    bp = sub.add_parser("backup")
    bp.add_argument("action", nargs="?", choices=["create", "list", "validate", "restore"])
    bp.add_argument("name", nargs="?")
    bp.add_argument("-y", "--yes", action="store_true")
    bp.set_defaults(fn=cmd_backup)
    rp = sub.add_parser("rollback")
    rp.add_argument("update_id", nargs="?")
    rp.set_defaults(fn=cmd_rollback)
    tp = sub.add_parser("token")
    tp.add_argument("--rotate", action="store_true")
    tp.set_defaults(fn=cmd_token)
    sub.add_parser("ui").set_defaults(fn=cmd_ui)
    sub.add_parser("launch", help="open the HUD, starting JARVIS if needed (desktop shortcut)").set_defaults(fn=cmd_launch)
    sub.add_parser("version").set_defaults(fn=lambda a: print(f"JARVIS {__version__}"))
    args = ap.parse_args(argv)
    if not getattr(args, "fn", None):
        ap.print_help()
        return
    args.fn(args)


if __name__ == "__main__":
    main()
