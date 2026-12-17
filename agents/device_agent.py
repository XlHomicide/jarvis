"""DEVICE AGENT – universal command execution on paired devices (v1: this laptop, paired through the same
companion protocol a second real machine would use later). Pairing is always owner-approved, like any other
dangerous action; running a job on an already-active device skips the per-command approval queue, but never
the hard forbidden-pattern floor (security.policy.FORBIDDEN_PATTERNS) – see core/devices.py's module docstring.

Mobile Command Automation (Settings -> Automation -> Mobile Commands): that auto-execute skip is for the
desktop and for JARVIS's own scheduled jobs by default. A request from a non-desktop client (``principal.client
== "remote"`` – the web app, used by the phone) only gets the same free pass while ``mobile_automation_enabled()``
is on; off, it falls back to the command's real classified risk, so it needs approval like any other remote
request. The forbidden-pattern floor applies either way, to every client, always."""
from __future__ import annotations

import re

from backend.services import kv
from core import devices
from core.orchestration.registry import registry
from security.auth import Principal
from security.execution_prefs import classify_with_autonomy
from security.policy import FORBIDDEN_PATTERNS

D = "device"
STR = {"type": "string"}
I = {"type": "integer"}
JOB_SLACK_S = 10  # grace beyond the job's own timeout before device_run gives up waiting


def _p(required=(), **props):
    return {"type": "object", "properties": props, "required": list(required)}


def mobile_automation_enabled() -> bool:
    return bool(kv.get("mobile_automation_enabled", False))


def set_mobile_automation(enabled: bool) -> bool:
    kv.set("mobile_automation_enabled", bool(enabled))
    if not enabled:
        devices.cancel_queued(source="remote")  # stop automatic jobs that haven't started running yet
    return mobile_automation_enabled()


def _classify_python(script: str) -> tuple[str, str]:
    for pat in FORBIDDEN_PATTERNS:
        if re.search(pat, script):
            return "forbidden", f"Matches a protected pattern ({pat}); JARVIS will not run this."
    return "dangerous", "Running a Python script is arbitrary code execution; requires approval unless the device is already paired."


def _classify(args: dict, principal: Principal | None = None) -> tuple[str, str]:
    kind, script = args.get("kind"), args.get("script") or ""
    risk, reason = classify_with_autonomy(script) if kind == "shell" else _classify_python(script)
    if risk == "forbidden":
        return risk, reason
    if not devices.is_active(args.get("device_id") or ""):
        return risk, reason
    if principal is not None and not principal.is_local and not mobile_automation_enabled():
        return risk, f"{reason} (from a phone/remote client; Mobile Command Automation is off, so this needs approval like any other request)"
    return "safe", f"paired device – actual risk would be {risk} ({reason})"


@registry.tool(D, "device_run", "Run a shell command or a Python script on a device you've paired with JARVIS (today: this laptop, "
               "via the universal command-execution protocol). Shell commands run through PowerShell on a Windows device, the "
               "system shell elsewhere; output streams back live while the job runs. Detects the device's real OS at pairing "
               "time. Blocks the same destructive patterns as every other command tool, no matter what.",
               _p(["device_id", "kind", "script"], device_id=STR, kind={"type": "string", "enum": list(devices.KINDS)},
                  script=STR, timeout={"type": "integer", "description": "seconds, max 900"}),
               risk=_classify)
def device_run(a, ctx):
    timeout = min(int(a.get("timeout") or 60), 900)
    job = devices.dispatch(a["device_id"], a["kind"], a["script"], timeout, source=ctx.principal.client)
    import time
    finished = devices.wait_for_job(job["id"], time.time() + timeout + JOB_SLACK_S)
    if finished["status"] not in ("done", "failed"):
        return {"ok": False, "job_id": finished["id"], "status": finished["status"], "error": "device did not report back in time"}
    return {"ok": finished["status"] == "done", "job_id": finished["id"], **(finished.get("result") or {}), "error": finished.get("error")}


@registry.tool(D, "device_pair", "Internal: finish pairing a device after the owner approves it. Not meant to be called directly by the AI.",
               _p(["device_id"], device_id=STR, name=STR, os=STR), risk="dangerous", local_approval_only=True)
def device_pair(a):
    devices.activate(a["device_id"])
    return {"device_id": a["device_id"], "status": "active"}


@registry.tool(D, "device_list", "List devices paired with JARVIS for universal command execution, with their OS and status.")
def device_list(a):
    return devices.list_devices()


def _inspect_risk(a: dict, principal: Principal | None = None) -> tuple[str, str]:
    if not devices.is_active(a.get("device_id") or ""):
        return "dangerous", "Device is not paired/active – approval required."
    return "safe", "Read-only scan of a directory the owner already authorised for this device."


@registry.tool(D, "authorize_device_path", "Authorise a directory on a paired device for inspect_remote_project (owner decision; the scan refuses anything outside the authorised list).",
               _p(["device_id", "path"], device_id=STR, path=STR), risk="dangerous", local_approval_only=True)
def authorize_device_path(a):
    from core import device_inspect
    return device_inspect.authorize(a["device_id"], a["path"])


@registry.tool(D, "list_authorized_paths", "Directories authorised for inspect_remote_project on a device.",
               _p(["device_id"], device_id=STR))
def list_authorized_paths(a):
    from core import device_inspect
    return {"device_id": a["device_id"], "authorized": device_inspect.list_authorized(a["device_id"])}


@registry.tool(D, "inspect_remote_project", "Read-only scan of a project directory on a paired device (must be authorised first): file "
               "count, git status, dependency manifests, large/duplicate files and secret-LOOKING patterns (never the matched values).",
               _p(["device_id", "path"], device_id=STR, path=STR, timeout=I), risk=_inspect_risk)
def inspect_remote_project(a):
    from core import device_inspect
    try:
        return device_inspect.inspect(a["device_id"], a["path"], min(int(a.get("timeout") or 120), 600))
    except PermissionError as exc:
        return {"ok": False, "error": str(exc)}


@registry.tool(D, "cancel_device_job", "Stop a queued device job before it starts running (a job already executing on the device can't be force-killed remotely in this version).",
               _p(["job_id"], job_id=I))
def cancel_device_job(a):
    from core import devices
    return devices.cancel_job(int(a["job_id"]))
