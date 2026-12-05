"""SYSTEM AGENT – computer control, processes, services, Docker, diagnostics."""
from __future__ import annotations

from core.computer_control import system
from core.monitoring import monitor
from core.orchestration.registry import registry
from diagnostics import engine as diag
from security.policy import classify_command

S = "system"


def _p(**props):
    req = [k for k, v in props.items() if v.pop("required", False)]
    return {"type": "object", "properties": props, "required": req}


@registry.tool(S, "system_status", "Current CPU, RAM, disk, network, temperatures and uptime.")
def system_status(a):
    return monitor.snapshot()


@registry.tool(S, "list_applications", "List installed desktop applications (optionally filtered).",
               _p(filter={"type": "string", "description": "Text to filter names"}))
def list_applications(a):
    apps = system.list_apps()
    f = (a.get("filter") or "").lower()
    return [{"name": x["name"], "id": x["id"]} for x in apps if not f or f in x["name"].lower() or f in x["id"].lower()][:80]


@registry.tool(S, "open_application", "Open/launch an installed application by name (e.g. Firefox, terminal, Burp Suite).",
               _p(name={"type": "string", "required": True},
                  args={"type": "array", "items": {"type": "string"}, "description": "Optional arguments"}),
               risk="moderate")
def open_application(a):
    return system.launch_app(a["name"], a.get("args"))


@registry.tool(S, "open_url_or_path", "Open a URL in the browser, or a file/folder with its default application.",
               _p(target={"type": "string", "required": True}), risk="moderate")
def open_url_or_path(a):
    return system.open_target(a["target"])


@registry.tool(S, "open_terminal", "Open a terminal window, optionally in a directory.",
               _p(cwd={"type": "string"}), risk="moderate")
def open_terminal(a):
    return system.open_terminal(a.get("cwd"))


@registry.tool(S, "close_application", "Close a running application by process name (SIGTERM, or SIGKILL if force).",
               _p(name={"type": "string", "required": True}, force={"type": "boolean"}), risk="moderate")
def close_application(a):
    return system.close_app(a["name"], bool(a.get("force")))


def _cmd_risk(a):
    return classify_command(a.get("command", ""))


def _escalates(command: str) -> bool:
    """Root access may only ever be approved at the computer itself, never from a remote client."""
    import re
    return bool(re.search(r"(^|[\s;&|(`])(sudo|su|pkexec|doas|run0)(\s|$)", command))


@registry.tool(S, "run_command",
               "Run a shell command on the Kali machine. Read-only commands run immediately; anything that modifies the "
               "system, uses sudo, pipes or redirects requires owner approval. Destructive disk commands are refused.",
               _p(command={"type": "string", "required": True}, cwd={"type": "string"},
                  timeout={"type": "integer", "description": "Seconds (max 900)"}),
               risk=_cmd_risk, local_approval_only=lambda a: _escalates(a.get("command", "")))
def run_command(a):
    return system.run_command(a["command"], a.get("cwd"), int(a.get("timeout") or 60))


@registry.tool(S, "list_processes", "Top processes by CPU or memory.",
               _p(sort={"type": "string", "enum": ["cpu", "mem"]}, limit={"type": "integer"}))
def list_processes(a):
    return system.processes(a.get("sort", "cpu"), int(a.get("limit") or 15))


@registry.tool(S, "service_status", "Status of a systemd service (system or --user).",
               _p(name={"type": "string", "required": True}, user={"type": "boolean"}))
def service_status(a):
    return system.service_status(a["name"], bool(a.get("user")))


@registry.tool(S, "service_control", "Start/stop/restart/enable/disable a systemd service.",
               _p(name={"type": "string", "required": True},
                  action={"type": "string", "enum": ["start", "stop", "restart", "enable", "disable"], "required": True},
                  user={"type": "boolean"}),
               risk="dangerous", local_approval_only=True)
def service_control(a):
    return system.service_action(a["name"], a["action"], bool(a.get("user")))


@registry.tool(S, "docker_status", "Docker daemon, containers, images, volumes and disk usage.")
def docker_status(a):
    return system.docker_overview()


@registry.tool(S, "docker_logs", "Recent logs of a Docker container.",
               _p(container={"type": "string", "required": True}, tail={"type": "integer"}))
def docker_logs(a):
    return system.docker_logs(a["container"], int(a.get("tail") or 100))


@registry.tool(S, "docker_control", "Start, stop or restart a Docker container.",
               _p(container={"type": "string", "required": True},
                  action={"type": "string", "enum": ["start", "stop", "restart"], "required": True}),
               risk="dangerous")
def docker_control(a):
    return system.docker_action(a["container"], a["action"])


@registry.tool(S, "take_screenshot", "Capture a screenshot of the desktop; returns the saved file path.", risk="moderate")
def take_screenshot(a):
    return system.screenshot()


@registry.tool(S, "install_software", "Install an APT package (approved software only).",
               _p(package={"type": "string", "required": True}), risk="dangerous", local_approval_only=True)
def install_software(a):
    return system.install_package(a["package"])


@registry.tool(S, "run_diagnostics",
               "Run system diagnostics (all checks or specific ones: cpu, memory, storage, disk_health, network, "
               "services, jarvis_service, docker, python, dependencies, logs, database, integrations).",
               _p(checks={"type": "array", "items": {"type": "string"}}))
def run_diagnostics(a):
    return diag.run(a.get("checks") or None)


@registry.tool(S, "apply_diagnostic_fix", "Apply a fix proposed by diagnostics, then re-run the relevant check.",
               _p(fix={"type": "string", "required": True}), risk="dangerous")
def apply_diagnostic_fix(a):
    return diag.apply_fix(a["fix"])
