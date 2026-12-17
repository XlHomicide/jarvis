"""DEVICE AGENT – universal command execution on paired devices (v1: this laptop, paired through the same
companion protocol a second real machine would use later). Pairing is always owner-approved, like any other
dangerous action; running a job on an already-active device skips the per-command approval queue, but never
the hard forbidden-pattern floor (security.policy.FORBIDDEN_PATTERNS) – see core/devices.py's module docstring."""
from __future__ import annotations

import re

from core import devices
from core.orchestration.registry import registry
from security.execution_prefs import classify_with_autonomy
from security.policy import FORBIDDEN_PATTERNS

D = "device"
STR = {"type": "string"}
JOB_SLACK_S = 10  # grace beyond the job's own timeout before device_run gives up waiting


def _p(required=(), **props):
    return {"type": "object", "properties": props, "required": list(required)}


def _classify_python(script: str) -> tuple[str, str]:
    for pat in FORBIDDEN_PATTERNS:
        if re.search(pat, script):
            return "forbidden", f"Matches a protected pattern ({pat}); JARVIS will not run this."
    return "dangerous", "Running a Python script is arbitrary code execution; requires approval unless the device is already paired."


def _classify(args: dict) -> tuple[str, str]:
    kind, script = args.get("kind"), args.get("script") or ""
    risk, reason = classify_with_autonomy(script) if kind == "shell" else _classify_python(script)
    if risk == "forbidden":
        return risk, reason
    if devices.is_active(args.get("device_id") or ""):
        return "safe", f"paired device – actual risk would be {risk} ({reason})"
    return risk, reason


@registry.tool(D, "device_run", "Run a shell command or a Python script on a device you've paired with JARVIS (today: this laptop, "
               "via the universal command-execution protocol). Detects the device's real OS at pairing time. Blocks the same "
               "destructive patterns as every other command tool, no matter what.",
               _p(["device_id", "kind", "script"], device_id=STR, kind={"type": "string", "enum": list(devices.KINDS)},
                  script=STR, timeout={"type": "integer", "description": "seconds, max 900"}),
               risk=_classify)
def device_run(a):
    timeout = min(int(a.get("timeout") or 60), 900)
    job = devices.dispatch(a["device_id"], a["kind"], a["script"], timeout)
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
