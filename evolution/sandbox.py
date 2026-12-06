"""Isolated execution for generated code.

Generated modules, extensions and repairs are tested inside a sandbox:
  * bubblewrap (bwrap): whole filesystem read-only, only the work directory and a
    private /tmp writable, no network, separate PID namespace;
  * fallback: ``unshare -rn`` (no network, but filesystem not restricted);
  * if neither works the run is refused unless explicitly allowed (never silently unsandboxed).
"""
from __future__ import annotations

import os
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def backend() -> str:
    if shutil.which("bwrap"):
        try:
            p = subprocess.run(["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--unshare-net",
                                "--die-with-parent", "true"], capture_output=True, timeout=10)
            if p.returncode == 0:
                return "bwrap"
        except (OSError, subprocess.TimeoutExpired):
            pass
    if shutil.which("unshare"):
        try:
            if subprocess.run(["unshare", "-rn", "true"], capture_output=True, timeout=10).returncode == 0:
                return "unshare"
        except (OSError, subprocess.TimeoutExpired):
            pass
    return "none"


def run(argv: list[str], workdir: Path, timeout: int = 300, env: dict | None = None,
        writable: list[Path] | None = None, allow_unsandboxed: bool = False,
        hide: list[Path] | None = None) -> subprocess.CompletedProcess:
    """``hide``: folders replaced by an empty tmpfs inside the sandbox (keys, configs, JARVIS's data) – bwrap only;
    with a weaker backend a run that asks to hide anything is refused rather than exposing them."""
    workdir = Path(workdir).resolve()
    e = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(workdir), "LANG": "C.UTF-8",
         "PYTHONDONTWRITEBYTECODE": "1", "JARVIS_SANDBOX": "1", **(env or {})}
    mode = backend()
    if mode == "bwrap":
        cmd = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp"]
        for hdir in hide or []:
            if Path(hdir).is_dir() and Path(hdir).resolve() not in (workdir, *workdir.parents):
                cmd += ["--tmpfs", str(Path(hdir).resolve())]
        cmd += ["--bind", str(workdir), str(workdir)]
        for w in writable or []:
            w = Path(w).resolve()
            w.mkdir(parents=True, exist_ok=True)
            cmd += ["--bind", str(w), str(w)]
        cmd += ["--unshare-net", "--unshare-pid", "--die-with-parent", "--chdir", str(workdir), *argv]
    elif hide:
        raise RuntimeError("Refusing to run without bubblewrap: the private folders could not be hidden")
    elif mode == "unshare":
        cmd = ["unshare", "-rn", *argv]
    elif allow_unsandboxed:
        cmd = argv
    else:
        raise RuntimeError("No sandbox available (install bubblewrap: sudo apt install bubblewrap)")
    return subprocess.run(cmd, cwd=workdir, env=e, capture_output=True, text=True, timeout=timeout)
