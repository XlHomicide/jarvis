"""Discord bot management centre.

A bot can be controlled three ways (auto-detected, configurable):
  * **systemd** unit (user or system scope)
  * **docker** container
  * **managed** — JARVIS supervises the process itself (log capture,
    crash detection, optional auto-restart with back-off and restart-loop
    protection)

A bot is reported *online* only when its process is verifiably running (and
its optional health check passes) — never on assumption.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shlex
import shutil
import signal
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import psutil

from jarvis.core.db import Database
from jarvis.core.events import EventBus
from jarvis.core.logging import tail_log
from jarvis.security.secrets import parse_env_file, redact
from jarvis.services.projects import find_entrypoint, find_venv, _looks_like_discord_bot
from jarvis.services.terminal import run_exec

log = logging.getLogger("jarvis.bots")

KNOWN_BOT_NAMES = ("omnix", "psntoolbot", "psn", "royaldee", "giveaway")

ERROR_SIGNATURES: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(r"401 Unauthorized|Improper token|LoginFailure|invalid token", re.I), "auth",
     "Discord rejected the bot token (401). The token in the bot's .env is invalid, revoked or regenerated — "
     "reset it in the Discord Developer Portal and update the .env file."),
    (re.compile(r"PrivilegedIntentsRequired|privileged intent", re.I), "intents",
     "The bot requests privileged intents (members/presence/message content) that aren't enabled in the Developer Portal."),
    (re.compile(r"database is locked", re.I), "db_lock",
     "SQLite 'database is locked': another process/connection holds a write lock. Typical fixes: enable WAL mode, "
     "use a single shared connection, add a busy_timeout, and make sure two instances of the bot aren't running."),
    (re.compile(r"ModuleNotFoundError: No module named '([^']+)'", re.I), "missing_module",
     "A Python dependency is missing from the bot's environment."),
    (re.compile(r"ImportError: cannot import name '([^']+)'", re.I), "import_error",
     "An import failed — usually a version mismatch (e.g. discord.py vs py-cord installed together)."),
    (re.compile(r"429 Too Many Requests|rate limited|You are being rate limited", re.I), "rate_limit",
     "Discord is rate-limiting the bot (429). Check for loops sending messages or repeated logins/restarts."),
    (re.compile(r"ClientConnectorError|Cannot connect to host|getaddrinfo failed|Temporary failure in name resolution", re.I),
     "network", "Network failure reaching Discord or an API (DNS/connectivity)."),
    (re.compile(r"Address already in use|Errno 98", re.I), "port", "A port the bot needs is already in use (another instance?)."),
    (re.compile(r"PermissionError|Permission denied", re.I), "permission", "A file or directory permission problem."),
    (re.compile(r"KeyError: '([A-Z_]+)'|environment variable .* not set|NoneType.*token", re.I), "config",
     "A required configuration/environment value is missing."),
    (re.compile(r"403 Forbidden|Missing Permissions|Missing Access", re.I), "discord_perms",
     "The bot lacks Discord permissions for an action in a server/channel (403)."),
    (re.compile(r"SyntaxError|IndentationError", re.I), "syntax", "The code has a syntax error."),
    (re.compile(r"MemoryError|Killed", re.I), "oom", "The process ran out of memory or was killed by the OOM killer."),
]


@dataclass
class ManagedProcess:
    bot_id: int
    process: asyncio.subprocess.Process
    started: float
    log_path: Path
    task: asyncio.Task | None = None
    stopping: bool = False


@dataclass
class RestartTracker:
    times: deque = field(default_factory=lambda: deque(maxlen=10))
    crash_looping: bool = False
    backoff: float = 2.0


class BotManager:
    def __init__(self, db: Database, bus: EventBus, log_dir: Path):
        self.db = db
        self.bus = bus
        self.log_dir = log_dir
        self.managed: dict[int, ManagedProcess] = {}
        self.restarts: dict[int, RestartTracker] = {}
        self.notify: Callable[..., Any] | None = None
        self._watch_task: asyncio.Task | None = None
        self._last_status: dict[int, str] = {}

    # ----------------------------------------------------------- registry
    def _row(self, row: dict[str, Any] | None) -> dict[str, Any] | None:
        if not row:
            return None
        for k in ("command", "health", "meta"):
            if row.get(k):
                try:
                    row[k] = json.loads(row[k])
                except ValueError:
                    pass
        return row

    def list(self) -> list[dict[str, Any]]:
        return [self._row(r) for r in self.db.query("SELECT * FROM bots ORDER BY name")]  # type: ignore[misc]

    def get(self, ident: int | str) -> dict[str, Any] | None:
        if isinstance(ident, int) or str(ident).isdigit():
            return self._row(self.db.query_one("SELECT * FROM bots WHERE id=?", (int(ident),)))
        row = self.db.query_one("SELECT * FROM bots WHERE name=? COLLATE NOCASE", (ident,))
        if not row:
            low = str(ident).lower().replace(" ", "").replace("bot", "")
            for r in self.db.query("SELECT * FROM bots"):
                n = r["name"].lower().replace(" ", "").replace("bot", "")
                if low and (low in n or n in low):
                    row = r
                    break
        return self._row(row)

    def require(self, ident: int | str) -> dict[str, Any]:
        b = self.get(ident)
        if not b:
            names = [r["name"] for r in self.db.query("SELECT name FROM bots")]
            raise KeyError(f"No registered bot '{ident}'. Registered: {', '.join(names) or 'none'}. "
                           "Use discover_bots to find bot projects, then register_bot.")
        return b

    def register(self, name: str, project_path: str = "", command: list[str] | str | None = None, cwd: str = "",
                 systemd_unit: str = "", systemd_scope: str = "user", docker_container: str = "", log_path: str = "",
                 env_file: str = "", auto_restart: bool = False, health: dict[str, Any] | None = None,
                 start_on_launch: bool = False) -> dict[str, Any]:
        proj = Path(os.path.expanduser(project_path)).resolve() if project_path else None
        if proj and not proj.is_dir():
            raise FileNotFoundError(f"project directory not found: {proj}")
        if isinstance(command, str):
            command = shlex.split(command)
        if not command and proj and not systemd_unit and not docker_container:
            entry = find_entrypoint(proj)
            venv = find_venv(proj)
            if entry and entry.endswith(".py"):
                py = str(venv / "bin" / "python") if venv else "python3"
                command = [py, "-u", entry]
            elif entry == "npm start":
                command = ["npm", "start"]
        if not env_file and proj and (proj / ".env").exists():
            env_file = str(proj / ".env")
        if not (command or systemd_unit or docker_container):
            raise ValueError("Provide a launch command, a systemd unit or a docker container for this bot.")
        values = (name, str(proj) if proj else "", json.dumps(command or []), cwd or (str(proj) if proj else ""),
                  env_file, systemd_unit, systemd_scope, docker_container, log_path, 1 if auto_restart else 0,
                  1 if start_on_launch else 0, json.dumps(health or {}))
        existing = self.get(name)
        if existing:
            self.db.execute("UPDATE bots SET name=?, project_path=?, command=?, cwd=?, env_file=?, systemd_unit=?, "
                            "systemd_scope=?, docker_container=?, log_path=?, auto_restart=?, start_on_launch=?, health=? WHERE id=?",
                            values + (existing["id"],))
            return self.get(existing["id"])  # type: ignore[return-value]
        cur = self.db.execute(
            "INSERT INTO bots(name, project_path, command, cwd, env_file, systemd_unit, systemd_scope, docker_container, "
            "log_path, auto_restart, start_on_launch, health, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            values + (time.time(),))
        return self.get(cur.lastrowid)  # type: ignore[return-value]

    def update(self, ident: int | str, **fields: Any) -> dict[str, Any]:
        bot = self.require(ident)
        allowed = {"auto_restart", "start_on_launch", "enabled", "log_path", "env_file", "systemd_unit", "systemd_scope",
                   "docker_container", "cwd"}
        for k, v in fields.items():
            if k in allowed and v is not None:
                if isinstance(v, bool):
                    v = 1 if v else 0
                self.db.execute(f"UPDATE bots SET {k}=? WHERE id=?", (v, bot["id"]))
            elif k == "command" and v:
                self.db.execute("UPDATE bots SET command=? WHERE id=?", (json.dumps(shlex.split(v) if isinstance(v, str) else v), bot["id"]))
            elif k == "health" and isinstance(v, dict):
                self.db.execute("UPDATE bots SET health=? WHERE id=?", (json.dumps(v), bot["id"]))
        return self.require(bot["id"])

    def remove(self, ident: int | str) -> bool:
        bot = self.get(ident)
        if not bot:
            return False
        self.db.execute("DELETE FROM bots WHERE id=?", (bot["id"],))
        return True

    def event(self, bot_id: int, kind: str, detail: str = "") -> None:
        self.db.execute("INSERT INTO bot_events(bot_id, ts, kind, detail) VALUES(?,?,?,?)", (bot_id, time.time(), kind, detail[:2000]))
        self.bus.publish("bot.event", {"bot_id": bot_id, "kind": kind, "detail": redact(detail)[:500]})

    def events(self, ident: int | str, limit: int = 50) -> list[dict[str, Any]]:
        bot = self.require(ident)
        return self.db.query("SELECT * FROM bot_events WHERE bot_id=? ORDER BY ts DESC LIMIT ?", (bot["id"], limit))

    # ---------------------------------------------------------- discovery
    async def discover(self, roots: list[str], depth: int = 4) -> dict[str, Any]:
        def scan() -> list[dict[str, Any]]:
            found: list[dict[str, Any]] = []
            for root in roots:
                base = Path(os.path.expanduser(root)).resolve()
                if not base.is_dir():
                    continue
                base_depth = len(base.parts)
                for dirpath, dirnames, filenames in os.walk(base):
                    d = Path(dirpath)
                    level = len(d.parts) - base_depth
                    dirnames[:] = [x for x in dirnames if not x.startswith(".") and x not in
                                   ("node_modules", "venv", "env", "__pycache__", "site-packages", "snap")]
                    if level > depth:
                        dirnames[:] = []
                        continue
                    if not any(f.endswith(".py") for f in filenames):
                        continue
                    name_hit = any(k in d.name.lower() for k in KNOWN_BOT_NAMES)
                    if _looks_like_discord_bot(d) or (name_hit and find_entrypoint(d)):
                        venv = find_venv(d)
                        found.append({"name": d.name, "project_path": str(d), "entrypoint": find_entrypoint(d),
                                      "venv": str(venv) if venv else None, "env_file": str(d / ".env") if (d / ".env").exists() else None,
                                      "modified": os.path.getmtime(d)})
                        dirnames[:] = []
            return found

        projects = await asyncio.to_thread(scan)
        units = await self._find_units([p["project_path"] for p in projects])
        containers = await self._docker_containers()
        registered = {b["project_path"]: b["name"] for b in self.list()}
        for p in projects:
            p["systemd_units"] = units.get(p["project_path"], [])
            p["running_processes"] = _processes_for_path(p["project_path"])
            p["registered_as"] = registered.get(p["project_path"])
            p["docker_candidates"] = [c for c in containers if p["name"].lower() in c.lower()]
        return {"bots": projects, "note": "Register the ones you want me to manage with register_bot."}

    async def _find_units(self, paths: list[str]) -> dict[str, list[dict[str, str]]]:
        out: dict[str, list[dict[str, str]]] = {p: [] for p in paths}
        unit_dirs = [(Path.home() / ".config/systemd/user", "user"), (Path("/etc/systemd/system"), "system"),
                     (Path("/lib/systemd/system"), "system"), (Path("/usr/lib/systemd/system"), "system")]
        for d, scope in unit_dirs:
            if not d.is_dir():
                continue
            for f in d.glob("*.service"):
                try:
                    text = f.read_text(errors="replace")
                except OSError:
                    continue
                for p in paths:
                    if p in text:
                        out[p].append({"unit": f.name, "scope": scope, "file": str(f)})
        return out

    async def _docker_containers(self) -> list[str]:
        if not shutil.which("docker"):
            return []
        rc, out, _ = await run_exec(["docker", "ps", "-a", "--format", "{{.Names}}"], timeout=8)
        return out.split() if rc == 0 else []

    # -------------------------------------------------------------- status
    async def status(self, ident: int | str) -> dict[str, Any]:
        bot = self.require(ident)
        mode = "systemd" if bot.get("systemd_unit") else ("docker" if bot.get("docker_container") else "managed")
        st: dict[str, Any] = {"id": bot["id"], "name": bot["name"], "mode": mode, "project_path": bot.get("project_path"),
                              "auto_restart": bool(bot.get("auto_restart")), "checked_at": time.time()}
        pids: list[int] = []
        if mode == "systemd":
            user = bot.get("systemd_scope", "user") == "user"
            args = ["systemctl"] + (["--user"] if user else []) + ["show", bot["systemd_unit"], "-p",
                                                                   "ActiveState,SubState,MainPID,NRestarts,ExecMainStartTimestampMonotonic,ExecMainStartTimestamp,Result,LoadState"]
            rc, out, err = await run_exec(args, timeout=8)
            props = dict(line.split("=", 1) for line in out.splitlines() if "=" in line) if rc == 0 else {}
            st.update({"unit": bot["systemd_unit"], "scope": "user" if user else "system",
                       "active": props.get("ActiveState", "unknown"), "sub": props.get("SubState", ""),
                       "restarts": int(props.get("NRestarts", "0") or 0), "since": props.get("ExecMainStartTimestamp", ""),
                       "result": props.get("Result", ""), "load": props.get("LoadState", "")})
            if rc != 0:
                st["error"] = (err or out).strip()[:300]
            mp = int(props.get("MainPID", "0") or 0)
            if mp:
                pids = [mp]
        elif mode == "docker":
            rc, out, err = await run_exec(["docker", "inspect", "--format",
                                           "{{json .State}}", bot["docker_container"]], timeout=10)
            if rc == 0:
                try:
                    state = json.loads(out)
                    st.update({"container": bot["docker_container"], "active": "active" if state.get("Running") else "inactive",
                               "sub": state.get("Status"), "restarts": state.get("RestartCount", 0),
                               "since": state.get("StartedAt"), "exit_code": state.get("ExitCode"),
                               "health_status": (state.get("Health") or {}).get("Status")})
                    if state.get("Pid"):
                        pids = [int(state["Pid"])]
                except ValueError:
                    st["error"] = "could not parse docker inspect output"
            else:
                st.update({"active": "unknown", "error": (err or out).strip()[:300]})
        else:
            mp = self.managed.get(bot["id"])
            if mp and mp.process.returncode is None:
                pids = [mp.process.pid]
                st.update({"active": "active", "sub": "running (managed by JARVIS)", "since": mp.started})
            else:
                ext = _processes_for_bot(bot)
                if ext:
                    pids = [p["pid"] for p in ext]
                    st.update({"active": "active", "sub": "running (started outside JARVIS)", "external": True})
                else:
                    st.update({"active": "inactive", "sub": "not running"})
                    if mp and mp.process.returncode is not None:
                        st["last_exit_code"] = mp.process.returncode
            tr = self.restarts.get(bot["id"])
            if tr:
                st["restarts_recent"] = len([t for t in tr.times if time.time() - t < 900])
                st["crash_looping"] = tr.crash_looping
        # resources
        cpu = mem = 0.0
        started = None
        alive = []
        for pid in pids:
            try:
                p = psutil.Process(pid)
                procs = [p] + p.children(recursive=True)
                for q in procs:
                    try:
                        mem += q.memory_info().rss
                        cpu += q.cpu_percent(interval=0.05)
                    except psutil.Error:
                        pass
                started = started or p.create_time()
                alive.append(pid)
            except psutil.Error:
                continue
        st["pids"] = alive
        st["memory_bytes"] = int(mem)
        st["cpu_percent"] = round(cpu, 1)
        st["uptime_s"] = int(time.time() - started) if started else None
        health = await self._health(bot, alive)
        st["health"] = health
        running = st.get("active") == "active" and bool(alive)
        if running and health.get("ok") is False:
            state = "degraded"
        elif running:
            state = "online"
        elif st.get("active") in ("activating", "reloading"):
            state = "starting"
        elif st.get("active") == "failed" or st.get("crash_looping"):
            state = "failed"
        else:
            state = "offline"
        st["state"] = state
        return st

    async def _health(self, bot: dict[str, Any], pids: list[int]) -> dict[str, Any]:
        cfg = bot.get("health") or {}
        if not isinstance(cfg, dict) or not cfg.get("type"):
            return {"ok": None, "detail": "no health check configured (process check only)"}
        kind = cfg["type"]
        try:
            if kind == "http":
                from jarvis.core.http import httpx

                async with httpx.AsyncClient(timeout=5) as c:
                    r = await c.get(cfg["url"])
                return {"ok": r.status_code < 400, "detail": f"HTTP {r.status_code}"}
            if kind == "log_heartbeat":
                lp = self.log_path(bot)
                if lp and lp.exists():
                    age = time.time() - lp.stat().st_mtime
                    limit = float(cfg.get("max_age_s", 600))
                    return {"ok": age <= limit, "detail": f"log updated {int(age)}s ago (limit {int(limit)}s)"}
                return {"ok": False, "detail": "log file not found"}
            if kind == "port":
                for pid in pids:
                    try:
                        conns = psutil.Process(pid).net_connections(kind="inet")
                    except psutil.Error:
                        continue
                    if any(c.laddr and c.laddr.port == int(cfg["port"]) for c in conns):
                        return {"ok": True, "detail": f"listening on {cfg['port']}"}
                return {"ok": False, "detail": f"not listening on {cfg.get('port')}"}
        except Exception as exc:
            return {"ok": False, "detail": f"health check error: {exc}"}
        return {"ok": None, "detail": f"unknown health check type {kind}"}

    async def status_all(self) -> list[dict[str, Any]]:
        out = []
        for b in self.list():
            if not b.get("enabled", 1):
                continue
            try:
                out.append(await self.status(b["id"]))
            except Exception as exc:
                out.append({"id": b["id"], "name": b["name"], "state": "unknown", "error": str(exc)})
        return out

    # ------------------------------------------------------------- control
    def log_path(self, bot: dict[str, Any]) -> Path | None:
        if bot.get("log_path"):
            return Path(os.path.expanduser(bot["log_path"]))
        if not bot.get("systemd_unit") and not bot.get("docker_container"):
            return self.log_dir / f"{re.sub(r'[^A-Za-z0-9_-]+', '_', bot['name'])}.log"
        return None

    async def start(self, ident: int | str) -> dict[str, Any]:
        bot = self.require(ident)
        if bot.get("systemd_unit"):
            res = await self._systemctl(bot, "start")
        elif bot.get("docker_container"):
            rc, out, err = await run_exec(["docker", "start", bot["docker_container"]], timeout=60)
            res = {"ok": rc == 0, "output": (out + err).strip()[:500]}
        else:
            st = await self.status(bot["id"])
            if st["state"] in ("online", "degraded"):
                return {"ok": True, "verified": True, "summary": f"{bot['name']} is already running.", "status": st}
            res = await self._start_managed(bot)
        self.event(bot["id"], "start", json.dumps(res)[:500])
        return await self._verify(bot, want_running=True, base=res)

    async def stop(self, ident: int | str) -> dict[str, Any]:
        bot = self.require(ident)
        if bot.get("systemd_unit"):
            res = await self._systemctl(bot, "stop")
        elif bot.get("docker_container"):
            rc, out, err = await run_exec(["docker", "stop", bot["docker_container"]], timeout=60)
            res = {"ok": rc == 0, "output": (out + err).strip()[:500]}
        else:
            res = await self._stop_managed(bot)
        self.event(bot["id"], "stop", json.dumps(res)[:500])
        return await self._verify(bot, want_running=False, base=res)

    async def restart(self, ident: int | str) -> dict[str, Any]:
        bot = self.require(ident)
        if bot.get("systemd_unit"):
            res = await self._systemctl(bot, "restart")
            self.event(bot["id"], "restart", json.dumps(res)[:500])
            return await self._verify(bot, want_running=True, base=res)
        await self.stop(bot["id"])
        return await self.start(bot["id"])

    async def _verify(self, bot: dict[str, Any], want_running: bool, base: dict[str, Any]) -> dict[str, Any]:
        st: dict[str, Any] = {}
        for _ in range(12):
            await asyncio.sleep(0.75)
            st = await self.status(bot["id"])
            running = st["state"] in ("online", "degraded")
            if running == want_running:
                break
        running = st.get("state") in ("online", "degraded")
        if want_running and running:
            # make sure it stays up for a moment (catches immediate crashes)
            await asyncio.sleep(2.0)
            st = await self.status(bot["id"])
            running = st.get("state") in ("online", "degraded")
        ok = running == want_running
        out = {"ok": ok, "verified": ok, "status": st, **{k: v for k, v in base.items() if k not in ("ok",)}}
        if not ok:
            out["error"] = (f"{bot['name']} did not {'start' if want_running else 'stop'} as expected (state: {st.get('state')}).")
            if want_running:
                out["recent_logs"] = (await self.logs(bot["id"], 40)).get("lines", [])
        out["summary"] = (f"{bot['name']} is {'running and verified' if running else 'stopped'}" if ok else out["error"])
        return out

    async def _systemctl(self, bot: dict[str, Any], action: str) -> dict[str, Any]:
        user = bot.get("systemd_scope", "user") == "user"
        argv = ["systemctl"] + (["--user"] if user else []) + [action, bot["systemd_unit"]]
        if not user:
            argv = ["sudo", "-n"] + argv
        rc, out, err = await run_exec(argv, timeout=60)
        res = {"ok": rc == 0, "output": (out + err).strip()[:500]}
        if not user and rc != 0 and "password is required" in err:
            res["error"] = ("System service control needs root. Either install the unit as a user service, or allow "
                            f"'systemctl {action} {bot['systemd_unit']}' via a sudoers rule (see docs/SECURITY.md).")
        return res

    def _bot_env(self, bot: dict[str, Any]) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k not in ("OPENAI_API_KEY",)}
        env["PYTHONUNBUFFERED"] = "1"
        ef = bot.get("env_file")
        if ef and Path(ef).exists():
            env.update(parse_env_file(Path(ef)))
        return env

    async def _start_managed(self, bot: dict[str, Any]) -> dict[str, Any]:
        cmd = bot.get("command") or []
        if not cmd:
            return {"ok": False, "error": "no launch command configured"}
        cwd = bot.get("cwd") or bot.get("project_path") or str(Path.home())
        lp = self.log_path(bot)
        assert lp is not None
        lp.parent.mkdir(parents=True, exist_ok=True)
        if lp.exists() and lp.stat().st_size > 20 * 1024 * 1024:
            lp.replace(lp.with_suffix(".log.1"))
        fh = open(lp, "ab", buffering=0)
        fh.write(f"\n===== JARVIS starting {bot['name']} at {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n".encode())
        try:
            proc = await asyncio.create_subprocess_exec(*cmd, cwd=cwd, env=self._bot_env(bot), stdout=fh,
                                                        stderr=asyncio.subprocess.STDOUT,
                                                        stdin=asyncio.subprocess.DEVNULL, start_new_session=True)
        except (OSError, ValueError) as exc:
            fh.close()
            return {"ok": False, "error": f"failed to launch: {exc}"}
        finally:
            pass
        mp = ManagedProcess(bot["id"], proc, time.time(), lp)
        mp.task = asyncio.create_task(self._wait_managed(bot["id"], mp, fh), name=f"bot-{bot['name']}")
        self.managed[bot["id"]] = mp
        return {"ok": True, "pid": proc.pid, "log": str(lp)}

    async def _wait_managed(self, bot_id: int, mp: ManagedProcess, fh) -> None:
        rc = await mp.process.wait()
        try:
            fh.write(f"===== process exited with code {rc} at {time.strftime('%H:%M:%S')} =====\n".encode())
            fh.close()
        except OSError:
            pass
        if mp.stopping:
            return
        bot = self.get(bot_id)
        if not bot:
            return
        self.event(bot_id, "crash", f"exited with code {rc} after {int(time.time() - mp.started)}s")
        tail = tail_log(mp.log_path, 30)
        diag = diagnose_lines(tail)
        if self.notify:
            hint = f" Likely cause: {diag[0]['explanation']}" if diag else ""
            self.notify(title=f"{bot['name']} stopped unexpectedly", body=f"Exit code {rc}.{hint}", level="error", category="bots")
        tracker = self.restarts.setdefault(bot_id, RestartTracker())
        tracker.times.append(time.time())
        recent = [t for t in tracker.times if time.time() - t < 300]
        if len(recent) >= 4:
            tracker.crash_looping = True
            self.event(bot_id, "crash_loop", f"{len(recent)} crashes in 5 minutes; auto-restart suspended")
            if self.notify:
                self.notify(title=f"{bot['name']} is crash-looping",
                            body="Auto-restart has been suspended after repeated crashes. Ask me to diagnose it.",
                            level="critical", category="bots")
            return
        if bot.get("auto_restart"):
            await asyncio.sleep(tracker.backoff)
            tracker.backoff = min(tracker.backoff * 2, 120)
            self.event(bot_id, "auto_restart", f"restarting after {tracker.backoff / 2:.0f}s back-off")
            await self._start_managed(bot)

    async def _stop_managed(self, bot: dict[str, Any]) -> dict[str, Any]:
        mp = self.managed.get(bot["id"])
        tr = self.restarts.get(bot["id"])
        if tr:
            tr.crash_looping = False
            tr.backoff = 2.0
        if mp and mp.process.returncode is None:
            mp.stopping = True
            try:
                os.killpg(mp.process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(mp.process.wait(), timeout=10)
            except asyncio.TimeoutError:
                try:
                    os.killpg(mp.process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            return {"ok": True}
        ext = _processes_for_bot(bot)
        if ext:
            for p in ext:
                try:
                    psutil.Process(p["pid"]).terminate()
                except psutil.Error:
                    pass
            procs = []
            for p in ext:
                try:
                    procs.append(psutil.Process(p["pid"]))
                except psutil.Error:
                    pass
            _, alive = psutil.wait_procs(procs, timeout=8)
            for p in alive:
                try:
                    p.kill()
                except psutil.Error:
                    pass
            return {"ok": True, "stopped_external": [p["pid"] for p in ext]}
        return {"ok": True, "note": "was not running"}

    async def shutdown(self) -> None:
        for bot_id, mp in list(self.managed.items()):
            if mp.process.returncode is None:
                mp.stopping = True
                try:
                    os.killpg(mp.process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
        if self._watch_task:
            self._watch_task.cancel()

    # ---------------------------------------------------------------- logs
    async def logs(self, ident: int | str, lines: int = 200) -> dict[str, Any]:
        bot = self.require(ident)
        if bot.get("systemd_unit"):
            user = bot.get("systemd_scope", "user") == "user"
            argv = ["journalctl", "--no-pager", "-o", "short-iso", "-n", str(lines)] + (
                ["--user-unit", bot["systemd_unit"]] if user else ["-u", bot["systemd_unit"]])
            rc, out, err = await run_exec(argv, timeout=15)
            if rc == 0:
                return {"source": "journald", "lines": [redact(x) for x in out.splitlines()]}
            if not bot.get("log_path"):
                return {"source": "journald", "lines": [], "error": err.strip()[:300]}
        if bot.get("docker_container"):
            rc, out, err = await run_exec(["docker", "logs", "--tail", str(lines), bot["docker_container"]], timeout=15)
            return {"source": "docker", "lines": [redact(x) for x in (out + err).splitlines()][-lines:]}
        lp = self.log_path(bot)
        if lp and lp.exists():
            return {"source": str(lp), "lines": [redact(x) for x in tail_log(lp, lines)]}
        # look for log files in project
        proj = Path(bot.get("project_path") or "")
        cands = sorted([p for p in list(proj.glob("*.log")) + list(proj.glob("logs/*.log")) if p.is_file()],
                       key=lambda p: p.stat().st_mtime, reverse=True) if proj.is_dir() else []
        if cands:
            return {"source": str(cands[0]), "lines": [redact(x) for x in tail_log(cands[0], lines)]}
        return {"source": None, "lines": [], "error": "No logs found. Start the bot via JARVIS to capture logs, or set log_path."}

    async def diagnose(self, ident: int | str) -> dict[str, Any]:
        bot = self.require(ident)
        st = await self.status(bot["id"])
        lg = await self.logs(bot["id"], 400)
        findings = diagnose_lines(lg.get("lines", []))
        tb = extract_traceback(lg.get("lines", []))
        checks: dict[str, Any] = {}
        proj = Path(bot.get("project_path") or "")
        if proj.is_dir():
            checks["entrypoint"] = find_entrypoint(proj)
            venv = find_venv(proj)
            checks["venv"] = str(venv) if venv else None
            ef = Path(bot["env_file"]) if bot.get("env_file") else proj / ".env"
            if ef.exists():
                keys = list(parse_env_file(ef).keys())
                checks["env_keys"] = keys
                checks["has_token_key"] = any("TOKEN" in k.upper() for k in keys)
            else:
                checks["env_file"] = "missing"
            dbs = [str(p.relative_to(proj)) for p in proj.glob("**/*.db") if "venv" not in p.parts][:10]
            checks["sqlite_databases"] = dbs
            if any(f["kind"] == "db_lock" for f in findings) and dbs:
                holders = []
                for p in psutil.process_iter(["pid", "name"]):
                    try:
                        for f in p.open_files():
                            if f.path.endswith(".db") and str(proj) in f.path:
                                holders.append({"pid": p.pid, "name": p.info["name"], "file": f.path})
                    except (psutil.Error, OSError):
                        continue
                checks["db_lock_holders"] = holders
            dup = _processes_for_bot(bot)
            if len(dup) > 1:
                findings.append({"kind": "duplicate_instances", "explanation": f"{len(dup)} instances of the bot are running at once.",
                                 "evidence": [str(d) for d in dup]})
        return {"bot": bot["name"], "status": st, "findings": findings, "traceback": tb, "checks": checks,
                "log_source": lg.get("source"), "recent_logs": lg.get("lines", [])[-60:]}

    # -------------------------------------------------------------- watcher
    def start_watch(self) -> None:
        if self._watch_task is None:
            self._watch_task = asyncio.create_task(self._watch(), name="bot-watch")

    async def _watch(self) -> None:
        await asyncio.sleep(5)
        for b in self.list():
            if b.get("start_on_launch") and b.get("enabled", 1):
                try:
                    await self.start(b["id"])
                except Exception:
                    log.exception("failed to auto-start bot %s", b["name"])
        while True:
            try:
                for st in await self.status_all():
                    prev = self._last_status.get(st["id"])
                    if prev and prev != st["state"]:
                        self.bus.publish("bot.status", st)
                        if prev == "online" and st["state"] in ("offline", "failed") and st.get("mode") != "managed":
                            if self.notify:
                                self.notify(title=f"{st['name']} went {st['state']}", body=f"Mode: {st['mode']}.",
                                            level="error", category="bots")
                    self._last_status[st["id"]] = st["state"]
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("bot watch iteration failed")
            await asyncio.sleep(30)


def diagnose_lines(lines: list[str]) -> list[dict[str, Any]]:
    findings: dict[str, dict[str, Any]] = {}
    for line in lines[-600:]:
        for rx, kind, explanation in ERROR_SIGNATURES:
            m = rx.search(line)
            if m:
                entry = findings.setdefault(kind, {"kind": kind, "explanation": explanation, "evidence": [], "count": 0})
                entry["count"] += 1
                if len(entry["evidence"]) < 3:
                    entry["evidence"].append(redact(line.strip())[:300])
                if kind == "missing_module" and m.groups():
                    entry["module"] = m.group(1)
                    entry["explanation"] = f"Python module '{m.group(1)}' is not installed in the bot's environment."
    return sorted(findings.values(), key=lambda f: -f["count"])


def extract_traceback(lines: list[str]) -> str | None:
    last_start = None
    for i, line in enumerate(lines):
        if "Traceback (most recent call last)" in line:
            last_start = i
    if last_start is None:
        return None
    block = []
    for line in lines[last_start:last_start + 80]:
        block.append(line)
        if block and not line.startswith((" ", "\t", "Traceback")) and len(block) > 2 and re.match(r"^[\w.]+(Error|Exception|Exit)", line.split("]")[-1].strip()):
            break
    return redact("\n".join(block))[:6000]


def _processes_for_path(path: str) -> list[dict[str, Any]]:
    out = []
    for p in psutil.process_iter(["pid", "name", "cwd", "cmdline"]):
        try:
            cmd = " ".join(p.info.get("cmdline") or [])
            cwd = p.info.get("cwd") or ""
            if p.info.get("name") in ("bash", "sh", "zsh", "code", "vim", "nano", "less", "tail"):
                continue
            if (cwd == path or path + "/" in cmd) and re.search(r"python|node|npm", (p.info.get("name") or "") + cmd):
                out.append({"pid": p.pid, "name": p.info.get("name"), "cmdline": cmd[:200]})
        except (psutil.Error, OSError):
            continue
    return out


def _processes_for_bot(bot: dict[str, Any]) -> list[dict[str, Any]]:
    path = bot.get("project_path") or ""
    if not path:
        return []
    procs = _processes_for_path(path)
    cmd = bot.get("command") or []
    if cmd and isinstance(cmd, list):
        entry = next((c for c in cmd if c.endswith((".py", ".js"))), None)
        if entry:
            procs = [p for p in procs if entry in p["cmdline"]] or procs
    return procs
