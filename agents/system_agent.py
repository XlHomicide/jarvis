"""SYSTEM AGENT – computer control, processes, services, Docker, diagnostics."""
from __future__ import annotations

from core.computer_control import system
from core.monitoring import monitor
from core.orchestration.registry import registry
from diagnostics import engine as diag
from security.execution_prefs import classify_with_autonomy as classify_command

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


# ------------------------------------------------------------------ full system control (keyboard/mouse, drives,
# packages, network, background jobs). Risk rules: reading is safe; acting on the desktop is moderate (runs at once on
# the desktop, needs approval from the iPhone); anything using root is dangerous and privileged (desktop or Face ID).
from core.computer_control import control, jobs  # noqa: E402


def _escalating_job(a):
    return _escalates(a.get("command", ""))


@registry.tool(S, "system_capabilities", "What this computer offers JARVIS: available command-line tools and package "
               "managers, whether sudo works without a password, the display.")
def system_capabilities(a):
    return control.capabilities()


@registry.tool(S, "keyboard_type", "Type text into the focused window on the owner's desktop (as if typed on the keyboard).",
               _p(text={"type": "string", "required": True}), risk="moderate")
def keyboard_type(a):
    return control.type_text(a["text"])


@registry.tool(S, "keyboard_keys", "Press keys / shortcuts on the owner's desktop, e.g. 'ctrl+s', 'Return', 'alt+Tab' "
               "(several separated by spaces).", _p(keys={"type": "string", "required": True}), risk="moderate")
def keyboard_keys(a):
    return control.press_keys(a["keys"])


@registry.tool(S, "mouse_control", "Move / click / double-click / scroll the mouse on the owner's desktop (screen pixels).",
               _p(action={"type": "string", "enum": ["move", "click", "double_click", "scroll_up", "scroll_down"], "required": True},
                  x={"type": "integer"}, y={"type": "integer"}, button={"type": "integer"}, amount={"type": "integer"}),
               risk="moderate")
def mouse_control(a):
    return control.mouse(a["action"], a.get("x"), a.get("y"), int(a.get("button") or 1), int(a.get("amount") or 3))


@registry.tool(S, "list_windows", "List visible windows on the owner's desktop and which one is active.")
def list_windows(a):
    return {"active": control.active_window(), "windows": control.list_windows()}


@registry.tool(S, "focus_window", "Bring a window to the front by (part of) its title.",
               _p(title={"type": "string", "required": True}), risk="moderate")
def focus_window(a):
    return control.focus_window(a["title"])


@registry.tool(S, "drives_and_usb", "Disks, partitions, mounted drives, USB sticks and USB devices.")
def drives_and_usb(a):
    return control.drives()


@registry.tool(S, "mount_drive", "Mount or unmount a removable drive/partition (udisks, as the owner – no root).",
               _p(device={"type": "string", "required": True}, unmount={"type": "boolean"}), risk="moderate")
def mount_drive(a):
    return control.mount(a["device"], bool(a.get("unmount")))


def _pkg_risk(a):
    if a.get("action") not in control.MUTATING_PKG:
        return "safe", "read-only package query"
    return "dangerous", f"{a.get('action')} with {a.get('manager')} changes installed software"


@registry.tool(S, "manage_package", "Install / remove / update software with apt (uses sudo), pip (user site), pipx or "
               "npm; or search / show info / list upgradable. Changes always need the owner's approval.",
               _p(manager={"type": "string", "enum": list(control.MANAGERS), "required": True},
                  action={"type": "string", "enum": ["install", "remove", "update", "upgrade", "search", "info", "list_upgradable"], "required": True},
                  name={"type": "string"}),
               risk=_pkg_risk, local_approval_only=lambda a: a.get("manager") == "apt" and a.get("action") in control.MUTATING_PKG)
def manage_package(a):
    return control.package(a["manager"], a["action"], a.get("name"))


@registry.tool(S, "network_info", "Network interfaces and addresses, default route, NetworkManager devices and nearby Wi-Fi.")
def network_info(a):
    return control.network()


@registry.tool(S, "run_background", "Start a long-running shell command in the background (survives JARVIS restarts); "
               "returns a job id. The owner is notified when it finishes. Same approval rules as run_command.",
               _p(command={"type": "string", "required": True}, cwd={"type": "string"}),
               risk=_cmd_risk, local_approval_only=_escalating_job)
def run_background(a):
    return jobs.start(a["command"], a.get("cwd"))


@registry.tool(S, "job_status", "Status, exit code and latest output of a background job (or the recent jobs if no id).",
               _p(job_id={"type": "integer"}, lines={"type": "integer"}))
def job_status(a):
    return jobs.get(int(a["job_id"]), int(a.get("lines") or 60)) if a.get("job_id") else jobs.recent()


@registry.tool(S, "stop_job", "Stop a background job started by JARVIS (signals only that job's own processes).",
               _p(job_id={"type": "integer", "required": True}), risk="moderate")
def stop_job(a):
    return jobs.stop(int(a["job_id"]))


# ------------------------------------------------------------------ System Control Centre (stage 2)
@registry.tool(S, "why_is_computer_slow", "Measure what is slowing the computer down right now (CPU, disk wait, memory, "
               "load, temperatures) and return findings backed by numbers, plus the top CPU users and the programs using the most memory.")
def why_is_computer_slow(a):
    return monitor.why_slow()


@registry.tool(S, "memory_by_app", "Which programs use the most RAM (memory summed per program, e.g. all Chrome processes together).")
def memory_by_app(a):
    return monitor.memory_by_app(int(a.get("limit") or 12))


@registry.tool(S, "list_services", "List systemd services with their state (failed first), system or --user.",
               _p(scope={"type": "string", "enum": ["system", "user"]}, only_failed={"type": "boolean"}))
def list_services(a):
    rows = monitor.services(a.get("scope") or "system")
    return [r for r in rows if r["active"] == "failed"] if a.get("only_failed") else rows[:80]


@registry.tool(S, "hardware_sensors", "Temperatures, fan speeds, GPU status and disk/network throughput right now.")
def hardware_sensors(a):
    return {"sensors": monitor.sensors(), "gpu": monitor.gpu(), "disks": monitor.disks(), "network": monitor.network_rates()}
