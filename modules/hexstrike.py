"""HexStrike AI – cybersecurity tool server, run as an optional, loopback-only JARVIS module.

This adapter manages the *service*: clone (0x4m4/hexstrike-ai, MIT), a dedicated virtualenv, start/stop/health, version
tracking and persistent logs. It stays disabled until the owner installs and enables it (heavy dependencies – angr,
pwntools, mitmproxy, selenium – are installed only on the owner's explicit install, never automatically). The server is
bound to 127.0.0.1 by modules/workers/hexstrike_launch.py and is never exposed.

The authorization layer (target scope, tool allow-list, approval policy, audit) lives in core/hexstrike.py; this module
only runs the process. The security tools themselves (nmap, nuclei, …) must already be installed on the system – the
installer does NOT pull in every security tool."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable

from modules.base import (MODULES_DIR, WORKERS, Field, Module, ModuleError, ensure_venv, module_python, pkg_version,
                          run_logged, write_unit)

REPO = "https://github.com/0x4m4/hexstrike-ai"
HOME = MODULES_DIR / "hexstrike"
SRC = HOME / "src"
UNIT = "jarvis-hexstrike.service"
LAUNCHER = WORKERS / "hexstrike_launch.py"


class HexStrike(Module):
    id = "hexstrike"
    name = "HexStrike (Cybersecurity)"
    description = ("Authorized cybersecurity tooling (nmap, nuclei, gobuster, …) exposed to JARVIS through the HexStrike "
                   "AI server. Loopback-only; strict target scope and approvals enforced by JARVIS.")
    homepage = REPO
    kind = "local-service"
    service_unit = UNIT
    agent = "cyber"
    update_source = ("github", "0x4m4/hexstrike-ai")
    heavy_mb = 700
    memory_max = "2G"
    requirements = ("~1 GB virtualenv (Flask, selenium, pwntools, angr, mitmproxy). The security tools it drives "
                    "(nmap, nuclei, …) must be installed separately – the installer does not add them.")
    fields = [
        Field("port", "Server port (loopback)", default=8888, kind="number",
              help="HexStrike listens on 127.0.0.1 only."),
        Field("autostart", "Start automatically with JARVIS", default=False, kind="bool"),
        Field("install_heavy", "Include heavy deps (angr/pwntools/mitmproxy) on install", default=True, kind="bool",
              help="Needed for binary analysis and the proxy/browser tools. Turn off for a lighter install if you only "
                   "need network/web scanning."),
    ]

    # ------------------------------------------------------------- checks
    def check_installed(self):
        if not (SRC / "hexstrike_server.py").exists():
            return False, "HexStrike source not cloned"
        if not pkg_version(module_python(self.id), "flask"):
            return False, "virtualenv not set up (Flask missing)"
        return True, f"cloned at {SRC}, venv ready"

    def check_configured(self):
        return True, "loopback service, no credentials required"

    def check_connection(self):
        from core import hexstrike
        h = hexstrike.health()
        return True, f"server answered on {hexstrike.base_url()}{h.get('endpoint', '')}"

    def version(self):
        if not (SRC / ".git").exists():
            return None
        p = subprocess.run(["git", "-C", str(SRC), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=20)
        return p.stdout.strip() or None

    # ------------------------------------------------------------- lifecycle
    def install_plan(self):
        return {"supported": True, "needs_sudo": False, "steps": [
            f"Clone {REPO} into {SRC}", "Create a dedicated virtualenv",
            "pip install the HexStrike requirements (~1 GB)", "Write the loopback service unit"],
            "notes": "The server binds to 127.0.0.1 only and is not started automatically."}

    def install(self, progress: Callable[[str], None]):
        HOME.mkdir(parents=True, exist_ok=True)
        if not (SRC / ".git").exists():
            if SRC.exists():
                shutil.rmtree(SRC)
            run_logged(["git", "clone", "--depth", "1", REPO, str(SRC)], progress, timeout=600)
        else:
            run_logged(["git", "-C", str(SRC), "pull", "--ff-only"], progress, timeout=300)
        req = SRC / "requirements.txt"
        if not req.exists():
            raise ModuleError("requirements.txt not found in the HexStrike repository")
        py = ensure_venv(self.id, progress)
        if self.cfg("install_heavy"):
            run_logged([str(py), "-m", "pip", "install", "-q", "-r", str(req)], progress, timeout=3600)
        else:
            progress("Light install: skipping angr/pwntools/mitmproxy/selenium (binary-analysis & proxy tools disabled).")
            heavy = ("angr", "pwntools", "mitmproxy", "selenium", "webdriver-manager")
            light = []
            for ln in req.read_text().splitlines():
                spec = ln.split("#", 1)[0].strip()          # requirements.txt has inline comments after each pin
                if not spec:
                    continue
                name = re.split(r"[<>=!~;\s]", spec, 1)[0].lower()
                if name not in heavy:
                    light.append(spec)
            run_logged([str(py), "-m", "pip", "install", "-q", *light], progress, timeout=1800)
        self._write_unit()
        progress("Installed. Enable and start it from Modules when you want the server running.")
        return {"installed": True, "src": str(SRC), "version": self.version()}

    def update(self, progress: Callable[[str], None]):
        if not (SRC / ".git").exists():
            raise ModuleError("Not installed yet")
        run_logged(["git", "-C", str(SRC), "pull", "--ff-only"], progress, timeout=300)
        py = module_python(self.id)
        run_logged([str(py), "-m", "pip", "install", "-q", "-r", str(SRC / "requirements.txt")], progress, timeout=3600)
        self._write_unit()
        return {"updated": True, "version": self.version()}

    def _write_unit(self):
        port = int(self.cfg("port", 8888) or 8888)
        self._check_port_free(port)
        py = module_python(self.id)
        write_unit(UNIT, "JARVIS – HexStrike AI (loopback cybersecurity server)",
                   exec_start=f"{py} {LAUNCHER}",
                   env={"HEXSTRIKE_SRC": str(SRC), "HEXSTRIKE_PORT": str(port), "HEXSTRIKE_HOST": "127.0.0.1",
                        "PYTHONUNBUFFERED": "1"},
                   workdir=SRC, memory_max=self.memory_max)

    def _check_port_free(self, port: int):
        """Refuse to claim a port another process already holds (unless it is our own service)."""
        p = subprocess.run(["ss", "-ltnH", f"sport = :{port}"], capture_output=True, text=True, timeout=10)
        if p.stdout.strip():
            from modules.base import unit_active
            if not unit_active(UNIT)[0]:
                raise ModuleError(f"Port {port} is already in use by another process. Choose a different port.")

    def start(self):
        if not (SRC / "hexstrike_server.py").exists():
            raise ModuleError("HexStrike is not installed yet (install it in Modules first).")
        if not Path(str(module_python(self.id))).exists():
            raise ModuleError("HexStrike virtualenv missing – reinstall the module.")
        self._write_unit()        # keep the unit in step with the configured port
        return super().start()

    def check_updates_notes(self):
        return "Updating pulls the latest HexStrike and reinstalls its requirements."


# ----------------------------------------------------------------- register + service-gated tools
from modules.manager import manager   # noqa: E402
from core import hexstrike as hx       # noqa: E402

mod = manager.register(HexStrike())
_S = {"type": "string"}


def _p(req, **props):
    return {"type": "object", "properties": props, "required": req}


def _tool_risk(a):
    t = hx.CATALOG.get(a.get("tool", ""))
    if not t:
        return "safe", "Unknown tool (will be refused)."
    if t.classification == "passive":
        return "safe", f"Passive {t.category} ({t.name})."
    return "moderate", f"{t.name} actively probes the target ({t.category}); in-scope targets only."


@manager.tool(HexStrike.id, "run_security_tool", "Run ONE authorized security tool against a target. Passive tools run "
              "directly; active scans require the target to be in the approved scope (and approval from a remote device). "
              "Returns the tool output.",
              _p(["tool"], tool={"type": "string", "enum": sorted(hx.CATALOG)},
                 target={"type": "string", "description": "host/IP, URL, domain, or absolute file path (per the tool)"},
                 flags={"type": "array", "items": _S, "description": "optional extra flags (only each tool's allow-listed flags are used)"}),
              risk=_tool_risk)
def run_security_tool(a, ctx):
    try:
        return hx.run_tool(a["tool"], a.get("target", ""), {"flags": a.get("flags")}, principal=ctx.principal)
    except hx.HexStrikeError as exc:
        return {"error": str(exc)}


@manager.tool(HexStrike.id, "plan_assessment", "Plan a security assessment of a target: which passive and active tools suit "
              "it, and whether it is in scope. Planning only – runs nothing.", _p(["target"], goal=_S, target=_S))
def plan_assessment(a):
    return hx.plan_assessment(a.get("goal") or "assessment", a["target"])


@manager.tool(HexStrike.id, "security_assessment", "Run an authorized assessment of a target: perform all PASSIVE "
              "reconnaissance now, then return the active-scan plan for approval. Use for 'audit my application', 'check my "
              "server security', etc.", _p(["target"], goal=_S, target=_S,
              analyse={"type": "boolean", "description": "also have the AI write up findings"}),
              risk=lambda a: ("moderate", f"Runs passive reconnaissance against {a.get('target')!r} and records the results."))
def security_assessment(a, ctx):
    try:
        res = hx.start_assessment(a.get("goal") or "security assessment", a["target"], ctx.principal)
    except hx.HexStrikeError as exc:
        return {"error": str(exc)}
    if a.get("analyse"):
        try:
            res["analysis"] = hx.analyse(assessment_id=res["assessment_id"])
        except hx.HexStrikeError as exc:
            res["analysis_error"] = str(exc)
    return res


@manager.tool(HexStrike.id, "analyze_findings", "Interpret the output of earlier tool runs or an assessment into findings, "
              "severity and remediation, using the AI model. Analysis only.",
              _p([], assessment_id={"type": "integer"}, run_ids={"type": "array", "items": {"type": "integer"}}))
def analyze_findings(a):
    try:
        return {"analysis": hx.analyse(run_ids=a.get("run_ids"), assessment_id=a.get("assessment_id"))}
    except hx.HexStrikeError as exc:
        return {"error": str(exc)}
