"""Browser Use – AI browser automation (navigate, interact, fill forms, extract).

Install (no sudo): ``browser-use`` 1.x in its own virtualenv (it pins pydantic/websockets versions that differ
from the JARVIS core, so it is isolated) and driven through a worker process per task. Browser: the system
Chromium (``Browser('chromium')`` – browser-use 1.0's bare ``Browser()`` is a *cloud* browser and is never used),
with a dedicated JARVIS profile (never your personal browser profile), headless by default.

Sandbox: browser-use 1.0's agent writes and runs Python as the calling user ("there is no file allowlist"), so
every run happens inside bubblewrap (``bwrap_argv``): read-only filesystem except the run's workspace and the
module's own home, JARVIS secrets/data, ~/.ssh and ~/.gnupg hidden, private /tmp, cleared environment.
Permitted upload files are *copied* into the workspace; downloads land in the workspace and are reported.
Known limit: the OpenAI key must be inside the sandbox for the agent to call the model.

Permissions: an allow-list of domains (desktop-only setting; empty = any site), uploads only from the folders
JARVIS may manage. Read-only tasks are moderate risk; tasks that interact (fill forms, log in, submit) are
dangerous and need approval.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import uuid

from modules.base import (MODULES_DIR, WORKERS, Field, Module, ModuleError, bwrap_argv, ensure_venv, module_python,
                          pkg_version, run_logged)
from modules.manager import manager

HOME = MODULES_DIR / "browser-use"
SBHOME = HOME / "home"          # $HOME inside the sandbox
RUNS = HOME / "runs"            # one workspace per task
PIN = "browser-use>=1.0,<2"     # the worker targets the 1.x API; a 2.x upgrade needs adapter review first


def _browser() -> str | None:
    for b in ("chromium", "google-chrome", "chromium-browser"):
        if shutil.which(b):
            return shutil.which(b)
    return None


class BrowserUse(Module):
    id = "browser-use"
    name = "Browser Use"
    description = "Browser automation: navigates websites, interacts with pages, fills forms and extracts information, reporting every step."
    homepage = "https://github.com/browser-use/browser-use"
    kind = "python-library"
    deep_check_ttl = 1800   # the check starts the real tool in its sandbox: at most every 30 min unless asked
    agent = "browser"
    update_source = ("pypi", "browser-use")
    requirements = "browser-use (own venv, ~250 MB) + system Chromium (present). Uses the OpenAI key."
    fields = [
        Field("model", "Model (OpenAI)", default="gpt-4.1-mini"),
        Field("allowed_domains", "Allowed domains", kind="list", default=[], desktop_only=True,
              help="e.g. *.wikipedia.org, example.com. Empty = any site."),
        Field("headless", "Headless (no window)", default=True, kind="bool"),
        Field("max_steps", "Max steps per task", default=20, kind="number"),
        Field("timeout", "Timeout (seconds)", default=600, kind="number"),
    ]

    def check_installed(self):
        v = pkg_version(module_python(self.id), "browser-use")
        if not v:
            return False, "browser-use not installed"
        if not _browser():
            return False, "no Chromium/Chrome found"
        if not shutil.which("bwrap"):
            return False, "bubblewrap (bwrap) missing – required for the sandbox"
        return True, f"browser-use {v}, browser {_browser()}"

    def version(self):
        return pkg_version(module_python(self.id), "browser-use")

    def check_configured(self):
        from core import config
        return (True, "OpenAI key set") if config.get("openai_api_key") else (False, "OpenAI API key missing")

    def _sandbox(self, workspace, env: dict | None = None) -> list[str]:
        venv = module_python(self.id).parent.parent
        return bwrap_argv(SBHOME, [workspace, HOME / "profile", HOME / "profile-check"], [venv, WORKERS],
                          env={"ANONYMIZED_TELEMETRY": "false", "BROWSER_USE_LOGGING_LEVEL": "warning",
                               "BH_RUNTIME_DIR": "/tmp/bh", **(env or {})}, chdir=workspace)

    def check_connection(self):
        """The worker can import browser-use and launch Chromium inside the sandbox (no website contacted).

        On this hardware (no GPU, 4 threads) a cold Chromium start can occasionally miss browser-use's own
        30s "DevTools port" wait under CPU contention from something else entirely (another install, another
        agent's test run) even though the browser itself is fine - confirmed by the next scheduled check
        (every deep_check_ttl) almost always succeeding. Retry once before reporting a failure; a second,
        back-to-back miss is treated as a real problem, not swallowed."""
        code = ("import asyncio,os,sys\nos.makedirs('/tmp/bh',mode=0o700,exist_ok=True)\nfrom browser_use import Browser\n"
                "async def m():\n b=Browser('chromium',executable_path=sys.argv[1],headless=True,user_data_dir=sys.argv[2])\n"
                " await b.start()\n await b.kill()\nasyncio.run(m());print('ok')")
        ws = HOME / "profile-check"
        last_err = None
        for attempt in range(2):
            p = subprocess.run(self._sandbox(ws) + [str(module_python(self.id)), "-I", "-c", code, _browser(), str(ws / "profile")],
                               capture_output=True, text=True, timeout=120)
            if not p.returncode and "ok" in p.stdout:
                return True, f"browser-use {self.version()} launched {os.path.basename(_browser())} headless in the sandbox"
            last_err = (p.stderr or p.stdout).strip()[-400:]
            if attempt == 0 and "DevTools port" not in last_err:
                break   # only the known transient timing failure gets a second try
        raise ModuleError("browser launch failed: " + last_err)

    def run_task(self, task: str, mode: str = "read", files: list[str] | None = None, max_steps: int | None = None) -> dict:
        from core import config
        from core.computer_control.files import resolve
        ws = RUNS / f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        (ws / "files").mkdir(parents=True, exist_ok=True)
        copied = []
        for f in files or []:
            src = resolve(f)  # raises if outside the folders JARVIS may manage
            if not src.is_file():
                raise ModuleError(f"{src} is not a file")
            dst = ws / "files" / src.name
            shutil.copy2(src, dst)
            copied.append(str(dst))
        timeout = int(self.cfg("timeout"))
        job = {"task": task, "mode": mode, "model": self.cfg("model"), "max_steps": int(max_steps or self.cfg("max_steps")),
               "allowed_domains": self.cfg("allowed_domains") or [], "headless": bool(self.cfg("headless")),
               "executable": _browser(), "profile_dir": str(HOME / "profile"), "workspace": str(ws),
               "files": copied, "timeout": max(30, timeout - 30)}
        argv = self._sandbox(ws, {"OPENAI_API_KEY": config.get("openai_api_key") or ""}) + [
            str(module_python(self.id)), "-I", str(WORKERS / "browser_use_worker.py")]
        try:
            p = subprocess.run(argv, input=json.dumps(job), capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise ModuleError(f"Browser task timed out after {timeout}s")
        lines = [ln for ln in p.stdout.strip().splitlines() if ln.startswith("{")]
        if not lines:
            raise ModuleError("Browser worker produced no report: " + self.redact(p.stderr[-800:]))
        out = json.loads(lines[-1])
        if not out.get("ok"):
            raise ModuleError("Browser task failed: " + self.redact(out.get("error")))
        out["workspace"] = str(ws)
        return out

    def install_plan(self):
        return {"supported": True, "needs_sudo": False, "download_mb": 250,
                "steps": [f"Virtualenv {HOME}/venv (isolated: browser-use pins pydantic/websockets versions)",
                          f"pip install '{PIN}'", "Use system Chromium with a dedicated JARVIS profile, inside a bubblewrap sandbox"]}

    def install(self, progress):
        py = ensure_venv(self.id, progress)
        run_logged([str(py), "-m", "pip", "install", "-q", PIN], progress, timeout=3600)
        return {"installed": self.version()}

    def update(self, progress):
        before = self.version()
        run_logged([str(module_python(self.id)), "-m", "pip", "install", "-q", "--upgrade", PIN], progress, timeout=3600)
        return {"from": before, "to": self.version()}

    def instructions(self):
        return "Uses your OpenAI key. Restrict sites with 'Allowed domains' (desktop). Interactive tasks (forms, logins, submissions) always need your approval."

    def selftest(self):
        out = self.run_task("Open https://example.com and report the exact title of the page (the document title).", max_steps=6)
        ok = bool(out.get("done")) and "example domain" in str(out.get("result", "")).lower()
        return {"ok": ok, "detail": f"{out['n_steps']} steps, result {str(out.get('result'))[:80]!r}, urls {out['urls'][:2]}"}


mod = manager.register(BrowserUse())


def _risk(a):
    if a.get("mode", "read") == "interact":
        return "dangerous", "Browser task may fill forms, log in or submit data on websites."
    return "moderate", "Browser task navigates websites and extracts information (read-only instructions)."


@manager.tool("browser-use", "browser_task", "Use a real web browser to complete a task: navigate sites, read pages, extract information "
              "(mode 'read'), or interact – click, fill forms, submit (mode 'interact', needs approval). Returns the result and every step taken.",
              {"properties": {"task": {"type": "string", "description": "Natural-language task incl. start URL if known"},
                              "mode": {"type": "string", "enum": ["read", "interact"]},
                              "files": {"type": "array", "items": {"type": "string"}, "description": "Local files the browser may upload"},
                              "max_steps": {"type": "integer"}}, "required": ["task"]}, risk=_risk)
def browser_task(a):
    return mod.run_task(a["task"], a.get("mode", "read"), a.get("files"), a.get("max_steps"))
