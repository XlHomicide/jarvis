"""Terminal session manager: real pseudo-terminals running the owner's shell on this Kali machine.

Nothing is simulated – each session is a genuine PTY with a real bash (interactive programs, job control, sudo
prompts all work). The sudo password is typed straight into the PTY and never passes through JARVIS code paths other
than the raw byte stream to the local terminal. The child environment is scrubbed of JARVIS/API credentials.
Sessions outlive the browser tab (output is buffered for replay) and are closed on exit or by the owner.
"""
from __future__ import annotations

import fcntl
import os
import pty
import re
import signal
import struct
import subprocess
import termios
import threading
import time
from collections import deque
from pathlib import Path

from database.db import db, now

MAX_SESSIONS = 8
BUFFER_BYTES = 1_000_000
SECRET_ENV = re.compile(r"(_API_KEY|_TOKEN|_SECRET|_PASSWORD)$|^JARVIS_|^OPENAI|^ANTHROPIC|^GEMINI", re.I)


class TerminalError(RuntimeError):
    pass


def _schema() -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS terminal_sessions (
        id INTEGER PRIMARY KEY, title TEXT, cwd TEXT, shell TEXT, started_at REAL NOT NULL, ended_at REAL, exit_code INTEGER)""")


class Session:
    def __init__(self, sid: int, title: str, cwd: str, shell: str, owner: str = "user"):
        self.id, self.title, self.cwd, self.shell, self.owner = sid, title, cwd, shell, owner
        self.total = 0                       # bytes ever produced (monotonic; lets ai_run slice exactly its own output)
        self.buf: deque[bytes] = deque()
        self.size = 0
        self.listeners: list = []          # callables(bytes | None)
        self.lock = threading.Lock()
        self.exit_code: int | None = None
        self.last_output = time.time()
        env = {k: v for k, v in os.environ.items() if not SECRET_ENV.search(k)}
        env.update(TERM="xterm-256color", COLORTERM="truecolor", LANG=env.get("LANG", "C.UTF-8"), JARVIS_TERMINAL="1")
        self.master, slave = pty.openpty()
        self.proc = subprocess.Popen([shell, "-i"], stdin=slave, stdout=slave, stderr=slave, cwd=cwd, env=env,
                                     start_new_session=True,
                                     preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0))
        os.close(slave)
        self.resize(120, 30)
        threading.Thread(target=self._read, name=f"term-{sid}", daemon=True).start()

    # ---- IO
    def _read(self) -> None:
        while True:
            try:
                data = os.read(self.master, 65536)
            except OSError:
                break
            if not data:
                break
            self.last_output = time.time()
            with self.lock:
                self.buf.append(data)
                self.total += len(data)
                self.size += len(data)
                while self.size > BUFFER_BYTES and len(self.buf) > 1:
                    self.size -= len(self.buf.popleft())
                ls = list(self.listeners)
            for cb in ls:
                cb(data)
        self.exit_code = self.proc.wait()
        _schema()
        db.execute("UPDATE terminal_sessions SET ended_at=?, exit_code=? WHERE id=?", (now(), self.exit_code, self.id))
        with self.lock:
            ls = list(self.listeners)
        for cb in ls:
            cb(None)

    def write(self, data: bytes) -> None:
        if self.exit_code is not None:
            raise TerminalError("This terminal has ended.")
        os.write(self.master, data)

    def resize(self, cols: int, rows: int) -> None:
        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", max(rows, 2), max(cols, 2), 0, 0))
        if self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGWINCH)
            except ProcessLookupError:
                pass

    def interrupt(self) -> None:
        """Ctrl+C to the foreground process group of the terminal (what a real terminal does)."""
        try:
            os.killpg(os.tcgetpgrp(self.master), signal.SIGINT)
        except (OSError, ProcessLookupError):
            os.write(self.master, b"\x03")

    def backlog(self) -> bytes:
        with self.lock:
            return b"".join(self.buf)

    def subscribe(self, cb) -> bytes:
        with self.lock:
            self.listeners.append(cb)
            return b"".join(self.buf)

    def unsubscribe(self, cb) -> None:
        with self.lock:
            if cb in self.listeners:
                self.listeners.remove(cb)

    def foreground(self) -> str | None:
        try:
            pgid = os.tcgetpgrp(self.master)
            return Path(f"/proc/{pgid}/comm").read_text().strip()
        except (OSError, ValueError):
            return None

    def close(self) -> None:
        if self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGHUP)
                time.sleep(0.3)
                if self.proc.poll() is None:
                    os.killpg(self.proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        try:
            os.close(self.master)
        except OSError:
            pass

    def info(self) -> dict:
        alive = self.exit_code is None and self.proc.poll() is None
        cwd = None
        if alive:
            try:
                cwd = os.readlink(f"/proc/{self.proc.pid}/cwd")
            except OSError:
                pass
        return {"id": self.id, "title": self.title, "owner": self.owner, "shell": self.shell, "pid": self.proc.pid, "alive": alive,
                "exit_code": self.exit_code, "cwd": cwd or self.cwd, "foreground": self.foreground() if alive else None,
                "idle_s": int(time.time() - self.last_output)}


_sessions: dict[int, Session] = {}
_lock = threading.Lock()


def open_session(cwd: str | None = None, title: str | None = None, owner: str = "user") -> dict:
    _schema()
    with _lock:
        alive = [s for s in _sessions.values() if s.exit_code is None]
        if len(alive) >= MAX_SESSIONS:
            raise TerminalError(f"At most {MAX_SESSIONS} terminals can be open; close one first.")
        wd = Path(cwd or "~").expanduser()
        if not wd.is_dir():
            raise TerminalError(f"Working directory does not exist: {wd}")
        shell = os.environ.get("SHELL") if os.environ.get("SHELL", "").startswith("/") and os.access(os.environ.get("SHELL", ""), os.X_OK) else "/bin/bash"
        sid = db.insert("terminal_sessions", title=title or f"Terminal", cwd=str(wd), shell=shell, started_at=now())
        s = Session(sid, title or f"Terminal {sid}", str(wd), shell, owner)
        _sessions[sid] = s
    return s.info()


def get(sid: int) -> Session:
    s = _sessions.get(sid)
    if not s:
        raise TerminalError(f"No terminal session #{sid} (it may have been closed or JARVIS restarted).")
    return s


def list_sessions() -> list[dict]:
    return [s.info() for s in _sessions.values()]


def close_session(sid: int) -> dict:
    s = get(sid)
    s.close()
    with _lock:
        _sessions.pop(sid, None)
    return {"closed": sid}


def close_all() -> int:
    n = 0
    for sid in list(_sessions):
        try:
            close_session(sid)
            n += 1
        except TerminalError:
            pass
    return n


def history(limit: int = 50) -> list[dict]:
    _schema()
    return db.query("SELECT * FROM terminal_sessions ORDER BY id DESC LIMIT ?", (min(limit, 200),))


ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
ERR_LINE = re.compile(r"(error|failed|fatal|denied|not found|no such|cannot|unable|traceback|exception|E: )", re.I)


def diagnose(sid: int) -> dict:
    """Scan the recent output of a terminal for real error lines and explain them (core.errors)."""
    from core.errors import explain_dict
    text = ANSI.sub("", get(sid).backlog()[-20000:].decode(errors="replace")).replace("\r", "")
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    errs = [l for l in lines if ERR_LINE.search(l)][-8:]
    return {"found": bool(errs), "errors": [{"line": l, **explain_dict(l)} for l in errs],
            "note": None if errs else "No error-looking lines in the recent output."}


# ------------------------------------------------------------------ JARVIS (AI) access
# The AI works in its OWN session (owner="ai", shown as a separate tab). It can read any session's output but only ever writes
# into its own, so it can never type into, interrupt or interleave with what you are typing.
SENTINEL = "__JV_DONE_{token}__"
_ai_lock = threading.Lock()


def read(sid: int, lines: int = 60) -> dict:
    s = get(sid)
    text = ANSI.sub("", s.backlog().decode(errors="replace")).replace("\r", "")
    out = text.splitlines()[-max(1, min(lines, 500)):]
    return {"session": sid, "owner": s.owner, "title": s.title, "alive": s.exit_code is None, "foreground": s.foreground(), "lines": out}


SHELLS = ("bash", "zsh", "sh", "fish", "dash")


def _wait_idle(sess: Session, timeout: float = 4.0) -> bool:
    """True once the session's foreground process is the shell itself (nothing left running that could swallow typed input)."""
    end = time.time() + timeout
    while time.time() < end:
        fg = sess.foreground()
        if fg is None or fg in SHELLS:
            return True
        time.sleep(0.1)
    return False


def ai_session(cwd: str | None = None) -> Session:
    for s in _sessions.values():
        if s.owner == "ai" and s.exit_code is None:
            return s
    info = open_session(cwd, "JARVIS (AI)", owner="ai")
    time.sleep(0.5)
    return get(info["id"])


def default_cwd() -> str:
    """The project directory the AI should work in: where your most recently used terminal is, else the first project folder."""
    mine = [s for s in _sessions.values() if s.owner == "user" and s.exit_code is None]
    if mine:
        s = max(mine, key=lambda x: x.last_output)
        try:
            return os.readlink(f"/proc/{s.proc.pid}/cwd")
        except OSError:
            pass
    from backend.services import kv
    dirs = kv.get("project_dirs", []) or []
    return str(Path(dirs[0]).expanduser()) if dirs else str(Path.home())


def ai_run(command: str, cwd: str | None = None, timeout: int = 120) -> dict:
    """Run one command line in the AI's own real shell session and return what the shell actually printed and its exit code."""
    if not command.strip() or "\n" in command.strip():
        raise TerminalError("Give exactly one command line.")
    import secrets as _s
    with _ai_lock:                                   # one AI command at a time
        sess = ai_session(cwd or default_cwd())
        if not _wait_idle(sess, 1.5):                # a previous command is still running: stop it before typing anything
            sess.interrupt()
            if not _wait_idle(sess, 4.0):
                raise TerminalError("The AI terminal is busy with a program that will not stop. Close the '◆ JARVIS (AI)' tab and try again.")
        if cwd:
            sess.write(f"cd {shlex_quote(cwd)}\n".encode()); time.sleep(0.2)
        token = _s.token_hex(4)
        mark = SENTINEL.format(token=token)
        start = sess.total
        sess.write(f"{command}; echo \"{mark}$?\"\n".encode())
        end = time.time() + max(5, min(timeout, 900))
        exit_code, text = None, ""
        while time.time() < end:
            time.sleep(0.2)
            n = sess.total - start
            raw = sess.backlog()[-n:] if n > 0 else b""
            text = ANSI.sub("", raw.decode(errors="replace")).replace("\r", "")
            m = re.search(re.escape(mark) + r"(\d+)", text)
            if m and text.count(mark) >= 2:          # first occurrence is the shell echoing our command line
                exit_code = int(m.group(1))
                text = text[:m.start()]              # drop the prompt the shell prints after the marker
                break
            if sess.exit_code is not None:
                break
        lines = [l.rstrip() for l in text.splitlines() if mark not in l and l.strip()]
        if lines and command.strip() in lines[0]:
            lines = lines[1:]                        # drop the echoed command
        timed_out = exit_code is None and sess.exit_code is None
        waiting = bool(re.search(r"(password|passphrase)[^\n]*:\s*$", text, re.I | re.M)) if timed_out else False
        if timed_out:
            sess.interrupt()                         # do not leave a stuck foreground process behind
            _wait_idle(sess, 4.0)                    # ...and do not let the next command race the dying process
        return {"session": sess.id, "command": command, "exit_code": exit_code, "succeeded": exit_code == 0, "timed_out": timed_out,
                "needs_input": waiting, "output": "\n".join(lines)[-12000:],
                "note": ("The command is waiting for a password/interactive input, which JARVIS does not type. It was interrupted. "
                         "Run it yourself in a Kali Terminal tab, or use a non-interactive form (e.g. sudo -n).") if waiting else None}


def shlex_quote(s: str) -> str:
    import shlex
    return shlex.quote(s)
