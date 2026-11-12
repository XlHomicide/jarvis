"""Secure command execution service.

* Commands are analysed by ``CommandPolicy`` (callers must have obtained
  permission for the resulting risk — the ``run_command`` tool does this).
* Executed with ``bash -c`` in a fresh process group, stdin closed, a
  sanitised environment (JARVIS secrets removed), a timeout and an output cap.
* Each run is tracked so it can be cancelled individually, per task, or all at
  once by the emergency stop.
* Per-task terminal sessions remember their working directory across commands.
* Privileged commands use ``sudo -n`` (never prompts in the background); if a
  password is required JARVIS reports that instead of hanging.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import signal
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from jarvis.core.events import EventBus
from jarvis.security.secrets import redact, sanitized_env

log = logging.getLogger("jarvis.terminal")

CWD_MARKER = "__JARVIS_CWD__:"


@dataclass
class CommandResult:
    run_id: str
    command: str
    cwd: str
    exit_code: int | None
    stdout: str
    stderr: str
    duration: float
    timed_out: bool = False
    cancelled: bool = False
    truncated: bool = False
    new_cwd: str | None = None

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out and not self.cancelled

    def to_dict(self, max_chars: int = 8000) -> dict[str, Any]:
        def clip(s: str) -> str:
            if len(s) <= max_chars:
                return s
            half = max_chars // 2
            return s[:half] + f"\n… [{len(s) - max_chars} chars omitted] …\n" + s[-half:]

        return {"run_id": self.run_id, "command": redact(self.command), "cwd": self.cwd, "exit_code": self.exit_code,
                "stdout": redact(clip(self.stdout)), "stderr": redact(clip(self.stderr)),
                "duration": round(self.duration, 3), "timed_out": self.timed_out, "cancelled": self.cancelled,
                "truncated": self.truncated, "new_cwd": self.new_cwd}


@dataclass
class RunningCommand:
    run_id: str
    command: str
    cwd: str
    started: float
    process: asyncio.subprocess.Process
    task_id: str | None
    agent: str
    output_tail: list[str] = field(default_factory=list)
    cancelled: bool = False


@dataclass
class TerminalSession:
    id: str
    cwd: str
    created: float = field(default_factory=time.time)
    history: list[str] = field(default_factory=list)


class _Capture:
    def __init__(self, limit: int):
        self.limit = limit
        self.head = bytearray()
        self.tail = bytearray()
        self.total = 0

    def feed(self, chunk: bytes) -> None:
        self.total += len(chunk)
        half = self.limit // 2
        if len(self.head) < half:
            take = half - len(self.head)
            self.head += chunk[:take]
            chunk = chunk[take:]
        if chunk:
            self.tail += chunk
            if len(self.tail) > half:
                del self.tail[: len(self.tail) - half]

    @property
    def truncated(self) -> bool:
        return self.total > len(self.head) + len(self.tail)

    def text(self) -> str:
        if self.truncated:
            omitted = self.total - len(self.head) - len(self.tail)
            return (self.head.decode("utf-8", "replace") + f"\n… [{omitted} bytes omitted] …\n"
                    + self.tail.decode("utf-8", "replace"))
        return (self.head + self.tail).decode("utf-8", "replace")


class TerminalService:
    def __init__(self, bus: EventBus, default_timeout: int = 120, max_output: int = 200_000):
        self.bus = bus
        self.default_timeout = default_timeout
        self.max_output = max_output
        self.running: dict[str, RunningCommand] = {}
        self.sessions: dict[str, TerminalSession] = {}
        self.history: list[dict[str, Any]] = []
        self.extra_env: Callable[[], dict[str, str]] = lambda: {}

    # ------------------------------------------------------------ sessions
    def session(self, key: str | None, cwd: str | None = None) -> TerminalSession:
        key = key or "default"
        s = self.sessions.get(key)
        if s is None:
            s = TerminalSession(id=key, cwd=cwd or str(Path.home()))
            self.sessions[key] = s
            if len(self.sessions) > 200:
                oldest = sorted(self.sessions.values(), key=lambda x: x.created)[:50]
                for o in oldest:
                    self.sessions.pop(o.id, None)
        elif cwd:
            s.cwd = cwd
        return s

    # ---------------------------------------------------------------- run
    async def run(self, command: str, *, cwd: str | None = None, timeout: float | None = None,
                  task_id: str | None = None, agent: str = "", session_key: str | None = None,
                  privileged: bool = False, env: dict[str, str] | None = None,
                  stream: bool = True, track_cwd: bool = True, stdin_data: bytes | None = None) -> CommandResult:
        run_id = uuid.uuid4().hex[:10]
        sess = self.session(session_key) if session_key else None
        workdir = cwd or (sess.cwd if sess else str(Path.home()))
        if not os.path.isdir(workdir):
            return CommandResult(run_id, command, workdir, None, "", f"working directory does not exist: {workdir}", 0.0)
        timeout = timeout or self.default_timeout
        script = command
        if privileged:
            script = self._privileged(command)
        if track_cwd:
            script = f"{script}\n__jarvis_rc=$?; printf '\\n{CWD_MARKER}%s\\n' \"$PWD\"; exit $__jarvis_rc"
        child_env = sanitized_env()
        child_env.update(self.extra_env())
        if env:
            child_env.update(env)
        child_env.setdefault("TERM", "dumb")
        child_env["PAGER"] = "cat"
        child_env["GIT_PAGER"] = "cat"
        child_env["SYSTEMD_PAGER"] = ""
        child_env["DEBIAN_FRONTEND"] = "noninteractive"
        child_env["PYTHONUNBUFFERED"] = "1"
        started = time.time()
        try:
            proc = await asyncio.create_subprocess_exec(
                "/bin/bash", "-c", script, cwd=workdir, env=child_env,
                stdin=asyncio.subprocess.PIPE if stdin_data is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True,
            )
        except (OSError, ValueError) as exc:
            return CommandResult(run_id, command, workdir, None, "", f"failed to start: {exc}", 0.0)
        rc = RunningCommand(run_id, command, workdir, started, proc, task_id, agent)
        self.running[run_id] = rc
        self.bus.publish("terminal.start", {"run_id": run_id, "command": redact(command), "cwd": workdir,
                                            "task_id": task_id, "agent": agent})
        out_cap, err_cap = _Capture(self.max_output), _Capture(self.max_output // 2)

        async def pump(reader: asyncio.StreamReader, cap: _Capture, name: str) -> None:
            buf = b""
            last_emit = 0.0
            pending_lines: list[str] = []
            while True:
                chunk = await reader.read(4096)
                if not chunk:
                    break
                cap.feed(chunk)
                if stream:
                    buf += chunk
                    *lines, buf = buf.split(b"\n")
                    for ln in lines:
                        s = ln.decode("utf-8", "replace")
                        if s.startswith(CWD_MARKER):
                            continue
                        pending_lines.append(s)
                        rc.output_tail.append(s)
                    if len(rc.output_tail) > 300:
                        del rc.output_tail[:-300]
                    now = time.monotonic()
                    if pending_lines and (now - last_emit > 0.15 or len(pending_lines) > 50):
                        self.bus.publish("terminal.output", {"run_id": run_id, "stream": name,
                                                             "lines": [redact(x) for x in pending_lines[-200:]]})
                        pending_lines = []
                        last_emit = now
            if stream and (pending_lines or buf):
                if buf and not buf.startswith(CWD_MARKER.encode()):
                    pending_lines.append(buf.decode("utf-8", "replace"))
                if pending_lines:
                    self.bus.publish("terminal.output", {"run_id": run_id, "stream": name,
                                                         "lines": [redact(x) for x in pending_lines[-200:]]})

        timed_out = False
        try:
            if stdin_data is not None and proc.stdin:
                proc.stdin.write(stdin_data)
                await proc.stdin.drain()
                proc.stdin.close()
            await asyncio.wait_for(asyncio.gather(pump(proc.stdout, out_cap, "stdout"),  # type: ignore[arg-type]
                                                  pump(proc.stderr, err_cap, "stderr"),  # type: ignore[arg-type]
                                                  proc.wait()), timeout=timeout)
        except asyncio.TimeoutError:
            timed_out = True
            await self._kill_group(proc)
        except asyncio.CancelledError:
            rc.cancelled = True
            await self._kill_group(proc)
            raise
        finally:
            self.running.pop(run_id, None)
        duration = time.time() - started
        stdout = out_cap.text()
        new_cwd = None
        if track_cwd:
            m = re.search(rf"\n?{re.escape(CWD_MARKER)}(.*)\n?$", stdout)
            if m:
                new_cwd = m.group(1).strip() or None
                stdout = stdout[: m.start()]
        if sess and new_cwd and os.path.isdir(new_cwd):
            sess.cwd = new_cwd
            sess.history.append(command)
        result = CommandResult(run_id, command, workdir, proc.returncode if not timed_out else None,
                               stdout, err_cap.text(), duration, timed_out=timed_out, cancelled=rc.cancelled,
                               truncated=out_cap.truncated or err_cap.truncated, new_cwd=new_cwd)
        self.history.append({"run_id": run_id, "command": redact(command), "cwd": workdir,
                             "exit_code": result.exit_code, "duration": round(duration, 2), "ts": started,
                             "agent": agent, "task_id": task_id, "timed_out": timed_out})
        del self.history[:-200]
        self.bus.publish("terminal.end", {"run_id": run_id, "exit_code": result.exit_code, "timed_out": timed_out,
                                          "cancelled": rc.cancelled, "duration": round(duration, 3)})
        return result

    def _privileged(self, command: str) -> str:
        stripped = command.strip()
        # normalise leading sudo into non-interactive sudo
        stripped = re.sub(r"^sudo\s+(?!-n\b)", "sudo -n ", stripped)
        if not stripped.startswith(("sudo", "pkexec")):
            stripped = "sudo -n " + stripped
        return stripped

    @staticmethod
    def needs_password(result: CommandResult) -> bool:
        err = (result.stderr or "").lower()
        return "a password is required" in err or "sudo: a terminal is required" in err or "no tty present" in err

    async def _kill_group(self, proc: asyncio.subprocess.Process) -> None:
        if proc.returncode is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            return
        try:
            await asyncio.wait_for(proc.wait(), timeout=3)
        except asyncio.TimeoutError:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=2)
            except asyncio.TimeoutError:
                pass

    async def cancel(self, run_id: str) -> bool:
        rc = self.running.get(run_id)
        if not rc:
            return False
        rc.cancelled = True
        await self._kill_group(rc.process)
        return True

    async def cancel_task(self, task_id: str) -> int:
        n = 0
        for rid, rc in list(self.running.items()):
            if rc.task_id == task_id:
                await self.cancel(rid)
                n += 1
        return n

    async def cancel_all(self) -> int:
        n = 0
        for rid in list(self.running):
            if await self.cancel(rid):
                n += 1
        return n

    def list_running(self) -> list[dict[str, Any]]:
        now = time.time()
        return [{"run_id": r.run_id, "command": redact(r.command), "cwd": r.cwd, "pid": r.process.pid,
                 "running_for": round(now - r.started, 1), "task_id": r.task_id, "agent": r.agent,
                 "tail": [redact(x) for x in r.output_tail[-20:]]} for r in self.running.values()]

    def output_of(self, run_id: str) -> list[str] | None:
        r = self.running.get(run_id)
        return [redact(x) for x in r.output_tail] if r else None


def which(*names: str) -> str | None:
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


async def run_exec(argv: list[str], timeout: float = 20, env: dict[str, str] | None = None,
                   cwd: str | None = None, input_data: bytes | None = None) -> tuple[int | None, str, str]:
    """Run a fixed argv (no shell) for internal service use. Returns (rc, stdout, stderr)."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.PIPE if input_data is not None else asyncio.subprocess.DEVNULL,
            env=env, cwd=cwd, start_new_session=True)
    except (OSError, ValueError) as exc:
        return None, "", str(exc)
    try:
        out, err = await asyncio.wait_for(proc.communicate(input_data), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        return None, "", f"timed out after {timeout}s"
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
