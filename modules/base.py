"""Module adapter base class.

A module is *operational* only when its health check really succeeds (service answers, authentication works,
the library loads). Installed ≠ operational. Every adapter reports four independent facts:

  installed   – required software/package present (or not needed for an external service)
  configured  – required settings/credentials present
  running     – service process answering (None when the module has no process of its own)
  connected   – an authenticated API call / real library call succeeded
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from core.config import ROOT_DIR, settings

log = logging.getLogger("jarvis.modules")
MODULES_DIR = settings.data_dir / "modules"
MODULES_DIR.mkdir(parents=True, exist_ok=True)


@dataclass
class Field:
    key: str
    label: str
    secret: bool = False
    default: Any = ""
    help: str = ""
    kind: str = "text"            # text | url | number | bool | select | list
    options: list[str] = field(default_factory=list)
    desktop_only: bool = False    # e.g. allowed file roots / domains: security-relevant


class ModuleError(RuntimeError):
    pass


def redact(text: Any, secrets: list[str]) -> str:
    """Remove secret values (and bearer tokens) from any text before it is logged or returned."""
    s = str(text)
    for v in secrets:
        if v and len(v) >= 6:
            s = s.replace(v, "•••")
    return re.sub(r"(?i)(bearer\s+|x-n8n-api-key[\"':\s]+|api[_-]?key[\"':=\s]+)[A-Za-z0-9._\-]{8,}", r"\1•••", s)


class Module:
    id: str = ""
    name: str = ""
    description: str = ""
    homepage: str = ""
    kind: str = "local-service"   # local-service | external-service | python-library | hybrid
    fields: list[Field] = []
    service_unit: str | None = None   # systemd user unit for local services
    requirements: str = ""            # human-readable requirements
    agent: str = ""                   # registry agent key
    update_source: tuple[str, str] | None = None   # ("pypi", pkg) | ("npm", pkg) | ("github", owner/repo)
    heavy_mb: int = 0                 # RAM a running model/service needs; >0 = resource-heavy (one at a time)
    memory_max: str | None = None     # systemd MemoryMax for the module's service, e.g. "4G"
    launch_tool: str | None = None    # desktop apps: registry tool that opens the app's window ("Open" button)
    deep_check_ttl: int = 0           # >0: check_connection is expensive (starts the tool); background checks reuse
                                      # its last result for this many seconds; an explicit Health check always reruns it

    # ------------------------------------------------------------- config & secrets
    def cfg(self, key: str, default: Any = None) -> Any:
        f = next((f for f in self.fields if f.key == key), None)
        if f and f.secret:
            from security.secrets import secret_store
            return secret_store.get(f"module.{self.id}.{key}") or default or ""
        from backend.services import kv
        v = kv.get(f"module.{self.id}.{key}", None)
        if v is None:
            return f.default if f and default is None else default
        return v

    def set_cfg(self, values: dict) -> None:
        from backend.services import kv
        from security.secrets import secret_store
        for k, v in values.items():
            f = next((f for f in self.fields if f.key == k), None)
            if not f:
                raise ValueError(f"Unknown setting '{k}' for {self.name}")
            if f.secret:
                if v not in (None, "", "•••"):
                    secret_store.set(f"module.{self.id}.{k}", str(v).strip())
            else:
                if f.kind == "number":
                    v = float(v) if "." in str(v) else int(v)
                elif f.kind == "bool":
                    v = v in (True, "true", "1", 1, "on", "yes")
                elif f.kind == "list" and isinstance(v, str):
                    v = [x.strip() for x in re.split(r"[\n,]", v) if x.strip()]
                kv.set(f"module.{self.id}.{k}", v)

    def public_config(self) -> list[dict]:
        out = []
        for f in self.fields:
            val = self.cfg(f.key)
            out.append({"key": f.key, "label": f.label, "secret": f.secret, "kind": f.kind, "help": f.help,
                        "options": f.options, "desktop_only": f.desktop_only,
                        "value": ("•••" if val else "") if f.secret else val, "set": bool(val)})
        return out

    def secrets(self) -> list[str]:
        return [self.cfg(f.key) for f in self.fields if f.secret]

    def redact(self, text: Any) -> str:
        return redact(text, self.secrets())

    # ------------------------------------------------------------- state
    @property
    def enabled(self) -> bool:
        from backend.services import kv
        return bool(kv.get(f"module.{self.id}.enabled", False))

    def set_enabled(self, on: bool) -> None:
        from backend.services import kv
        kv.set(f"module.{self.id}.enabled", bool(on))

    # ------------------------------------------------------------- checks (override)
    def check_installed(self) -> tuple[bool, str]:
        return True, "no local installation required"

    def check_configured(self) -> tuple[bool, str]:
        missing = [f.label for f in self.fields if f.secret and not self.cfg(f.key)]
        return (not missing, "configured" if not missing else f"missing: {', '.join(missing)}")

    def check_running(self) -> tuple[bool | None, str]:
        if not self.service_unit:
            return None, "no service process"
        return unit_active(self.service_unit)

    def check_connection(self) -> tuple[bool, str]:
        raise NotImplementedError

    def version(self) -> str | None:
        return None

    def latest_version(self) -> str | None:
        """Latest upstream release, from the package index the module is installed from."""
        import httpx
        if not self.update_source:
            return None
        kind, ref = self.update_source
        if kind == "pypi":
            return httpx.get(f"https://pypi.org/pypi/{ref}/json", timeout=20).json()["info"]["version"]
        if kind == "npm":
            return httpx.get(f"https://registry.npmjs.org/{ref}/latest", timeout=20).json()["version"]
        if kind == "github":
            return httpx.get(f"https://api.github.com/repos/{ref}/releases/latest", timeout=20).json()["tag_name"].lstrip("v")
        return None

    # ------------------------------------------------------------- lifecycle (override where supported)
    def install_plan(self) -> dict:
        return {"supported": False, "steps": [], "needs_sudo": False, "notes": "Nothing to install."}

    def install(self, progress: Callable[[str], None]) -> dict:
        raise ModuleError(f"{self.name} has no automatic installer")

    def update(self, progress: Callable[[str], None]) -> dict:
        raise ModuleError(f"{self.name} has no automatic updater")

    def start(self) -> dict:
        if not self.service_unit:
            raise ModuleError(f"{self.name} has no service to start")
        self.ensure_memory()
        return unit_action(self.service_unit, "start")

    def ensure_memory(self) -> None:
        """Refuse to start a resource-heavy module when RAM is short (see modules/resources.py)."""
        if not self.heavy_mb:
            return
        from modules.manager import manager
        from modules.resources import check_can_load
        ok, why = check_can_load(self.name, self.heavy_mb, manager.running_heavy(exclude=self.id))
        if not ok:
            raise ModuleError(why)

    def stop(self) -> dict:
        if not self.service_unit:
            raise ModuleError(f"{self.name} has no service to stop")
        return unit_action(self.service_unit, "stop")

    def restart(self) -> dict:
        if not self.service_unit:
            raise ModuleError(f"{self.name} has no service to restart")
        if not unit_active(self.service_unit)[0]:
            self.ensure_memory()
        return unit_action(self.service_unit, "restart")

    def selftest(self) -> dict:
        """Run a real, harmless operation end to end (used by integration tests and the Evolution system)."""
        ok, detail = self.check_connection()
        return {"ok": ok, "detail": detail}

    def instructions(self) -> str:
        return ""


# ----------------------------------------------------------------- systemd helpers (user units)
UNIT_DIR = Path.home() / ".config/systemd/user"


def unit_active(unit: str) -> tuple[bool, str]:
    p = subprocess.run(["systemctl", "--user", "is-active", unit], capture_output=True, text=True, timeout=10)
    state = p.stdout.strip() or p.stderr.strip()
    return state == "active", state


def unit_action(unit: str, action: str) -> dict:
    p = subprocess.run(["systemctl", "--user", action, unit], capture_output=True, text=True, timeout=120)
    if p.returncode:
        raise ModuleError(f"systemctl {action} {unit} failed: {(p.stderr or p.stdout).strip()[:400]}")
    return {"unit": unit, "action": action, "state": unit_active(unit)[1]}


def write_unit(unit: str, description: str, exec_start: str, env: dict | None = None, workdir: Path | None = None,
               extra: str = "", memory_max: str | None = None, interactive: bool = False) -> Path:
    """``interactive``: the user waits on this service in real time (e.g. the speaking voice) – normal CPU and I/O
    priority instead of the background defaults, which would make it slower than real time on a busy machine."""
    UNIT_DIR.mkdir(parents=True, exist_ok=True)
    envs = "\n".join(f"Environment={k}={v}" for k, v in (env or {}).items())
    # Resource limits: a runaway module is killed inside its own cgroup instead of freezing the desktop.
    limits = ("Nice=0\nIOSchedulingClass=best-effort\nIOSchedulingPriority=4\nOOMScoreAdjust=300" if interactive else
              "Nice=10\nIOSchedulingClass=best-effort\nIOSchedulingPriority=7\nOOMScoreAdjust=500")
    if memory_max:
        limits += f"\nMemoryMax={memory_max}\nMemorySwapMax=0"
    extra = (limits + "\n" + extra).strip()
    text = f"""# Managed by JARVIS (modules). Regenerated on install/update.
[Unit]
Description={description}
After=network-online.target

[Service]
Type=simple
{f'WorkingDirectory={workdir}' if workdir else ''}
{envs}
ExecStart={exec_start}
Restart=on-failure
RestartSec=5
{extra}

[Install]
WantedBy=default.target
"""
    path = UNIT_DIR / unit
    path.write_text(text)
    subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, timeout=30)
    return path


def run_logged(argv: list[str], progress: Callable[[str], None], cwd: Path | None = None, env: dict | None = None,
               timeout: int = 3600) -> str:
    """Run an install step, streaming output lines to ``progress``; raise with the tail on failure."""
    import os
    from modules.resources import FLOOR_MB, MemoryWatchdog, low_priority, mem_available_mb, wait_for_io
    progress("$ " + " ".join(argv))
    wait_for_io(progress)
    if mem_available_mb() < FLOOR_MB + 500:
        raise ModuleError(f"Not starting step: only {mem_available_mb()} MiB RAM available (need {FLOOR_MB + 500}). "
                          "Close some applications and retry.")
    p = subprocess.Popen(low_priority(argv), cwd=cwd, env={**os.environ, **(env or {})}, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True)
    tail: list[str] = []
    errors: list[str] = []            # error lines anywhere in the output: a failure must say *why*
    t0 = time.time()
    assert p.stdout
    with MemoryWatchdog(p) as wd:
        for line in p.stdout:
            line = line.rstrip()
            tail = (tail + [line])[-40:]
            if re.search(r"\b(error|fatal|failed|denied|no space|timed? ?out|eof)\b", line, re.I):
                errors = (errors + [line[:300]])[-5:]
            if line:
                progress(line[:300])
            if time.time() - t0 > timeout:
                p.kill()
                raise ModuleError(f"Timed out after {timeout}s: {' '.join(argv)}")
        rc = p.wait()
    if wd.tripped is not None:
        raise ModuleError(f"Stopped to protect the system: available RAM fell to {wd.tripped} MiB during "
                          f"{' '.join(argv)}. Close memory-hungry applications (or add swap) and retry.")
    if rc:
        shown = [l for l in errors if l not in tail[-15:]] + tail[-15:]
        raise ModuleError(f"Step failed ({p.returncode}): {' '.join(argv)}\n" + "\n".join(shown))
    return "\n".join(tail)


def module_python(mod_id: str) -> Path:
    return MODULES_DIR / mod_id / "venv" / "bin" / "python"


def ensure_venv(mod_id: str, progress: Callable[[str], None]) -> Path:
    py = module_python(mod_id)
    if not py.exists():
        import sys
        run_logged([sys.executable, "-m", "venv", str(py.parent.parent)], progress)
        run_logged([str(py), "-m", "pip", "install", "-q", "--upgrade", "pip"], progress)
    return py


def pkg_version(py: Path, dist: str) -> str | None:
    if not py.exists():
        return None
    p = subprocess.run([str(py), "-c", f"import importlib.metadata as m; print(m.version({dist!r}))"],
                       capture_output=True, text=True, timeout=60)
    return p.stdout.strip() if p.returncode == 0 else None


def jdump(x: Any) -> str:
    return json.dumps(x, default=str)


WORKERS = ROOT_DIR / "modules" / "workers"


def bwrap_argv(home: Path, writable: list[Path], readonly: list[Path] = (), env: dict | None = None,
               chdir: Path | None = None) -> list[str]:
    """Bubblewrap sandbox for module code that runs AI-written actions (e.g. Browser Use's Python agent).

    The filesystem is read-only except ``home`` and ``writable``; JARVIS secrets/data, ~/.ssh and ~/.gnupg are
    hidden; /tmp is private; PIDs/IPC are unshared; the environment is cleared (only ``env`` is passed in).
    Network stays available (the AI API and websites need it).
    """
    import os
    h = Path.home()
    argv = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
            "--unshare-pid", "--unshare-ipc", "--die-with-parent", "--new-session"]
    for hidden in (h / ".config/jarvis-core", h / ".ssh", h / ".gnupg", settings.data_dir):
        if hidden.exists():
            argv += ["--tmpfs", str(hidden)]
    for p in [home, *writable]:
        p.mkdir(parents=True, exist_ok=True)
        argv += ["--bind", str(p), str(p)]
    for p in readonly:
        argv += ["--ro-bind", str(p), str(p)]
    base_env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(home), "LANG": "C.UTF-8",
                "XDG_CONFIG_HOME": str(home / ".config"), "XDG_CACHE_HOME": str(home / ".cache"),
                "XDG_DATA_HOME": str(home / ".local/share"), "XDG_STATE_HOME": str(home / ".local/state"),
                "TMPDIR": "/tmp"}
    for k in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY"):  # a visible (non-headless) browser needs the display
        if os.environ.get(k):
            base_env[k] = os.environ[k]
    argv.append("--clearenv")
    for k, v in {**base_env, **(env or {})}.items():
        argv += ["--setenv", k, str(v)]
    argv += ["--chdir", str(chdir or home)]
    return argv
