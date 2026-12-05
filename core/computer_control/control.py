"""Desktop and system control helpers: keyboard / mouse / windows (xdotool on the owner's display), drives and USB,
package managers, network information and a capability inventory. Every action is reported from the real command
result (exit code and output); nothing is assumed to have worked."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

from core.computer_control.system import gui_env, run_argv

KEY_RE = re.compile(r"^[A-Za-z0-9_+\-]{1,40}$")
PKG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+\-@/=<>~^]{0,120}$")


def _x(args: list[str], timeout: int = 15) -> dict:
    if not shutil.which("xdotool"):
        raise RuntimeError("xdotool is not installed (sudo apt install xdotool)")
    p = subprocess.run(["xdotool", *args], capture_output=True, text=True, timeout=timeout, env=gui_env())
    if p.returncode:
        raise RuntimeError(f"xdotool failed ({p.returncode}): {p.stderr.strip()[:300]}")
    return {"ok": True, "output": p.stdout.strip()}


# ---- keyboard / mouse / windows -------------------------------------------------------------------------------------
def type_text(text: str, delay_ms: int = 12) -> dict:
    if len(text) > 5000:
        raise ValueError("At most 5000 characters at once")
    _x(["type", "--delay", str(max(0, min(delay_ms, 200))), "--", text], timeout=120)
    return {"typed_characters": len(text), "into": active_window()}


def press_keys(keys: str) -> dict:
    """keys: xdotool key names separated by spaces, e.g. 'ctrl+s', 'Return', 'alt+Tab'."""
    seq = keys.split()
    if not seq or not all(KEY_RE.match(k) for k in seq):
        raise ValueError("Use xdotool key names like ctrl+s, Return, alt+Tab, super")
    _x(["key", "--", *seq])
    return {"pressed": seq, "into": active_window()}


def mouse(action: str, x: int | None = None, y: int | None = None, button: int = 1, amount: int = 3) -> dict:
    args: list[str] = []
    if x is not None and y is not None:
        args += ["mousemove", "--sync", str(int(x)), str(int(y))]
    if action == "click":
        args += ["click", str(button)]
    elif action == "double_click":
        args += ["click", "--repeat", "2", str(button)]
    elif action == "scroll_up":
        args += ["click", "--repeat", str(max(1, min(amount, 30))), "4"]
    elif action == "scroll_down":
        args += ["click", "--repeat", str(max(1, min(amount, 30))), "5"]
    elif action != "move":
        raise ValueError("action: move | click | double_click | scroll_up | scroll_down")
    if not args:
        raise ValueError("Give x and y to move")
    _x(args)
    loc = _x(["getmouselocation", "--shell"])["output"]
    return {"action": action, "pointer": dict(l.split("=", 1) for l in loc.splitlines() if "=" in l)}


def active_window() -> str | None:
    try:
        return _x(["getactivewindow", "getwindowname"])["output"] or None
    except RuntimeError:
        return None


def list_windows() -> list[dict]:
    out = _x(["search", "--onlyvisible", "--name", "."])["output"].split()
    wins = []
    for w in out[:80]:
        try:
            name = _x(["getwindowname", w])["output"]
        except RuntimeError:
            continue
        if name:
            wins.append({"id": w, "title": name})
    return wins


def focus_window(title: str) -> dict:
    found = [w for w in list_windows() if title.lower() in w["title"].lower()]
    if not found:
        raise LookupError(f"No visible window title contains '{title}'")
    _x(["windowactivate", "--sync", found[0]["id"]])
    return {"focused": found[0]["title"], "other_matches": [w["title"] for w in found[1:5]]}


# ---- drives / USB ---------------------------------------------------------------------------------------------------
def drives() -> dict:
    rc, out, err = run_argv(["lsblk", "-J", "-o", "NAME,PATH,SIZE,TYPE,FSTYPE,LABEL,MOUNTPOINTS,RM,HOTPLUG,MODEL,TRAN"])
    blk = json.loads(out).get("blockdevices", []) if rc == 0 else []
    rc2, usb, _ = run_argv(["lsusb"])
    return {"block_devices": blk, "usb_devices": usb.splitlines() if rc2 == 0 else [],
            "note": None if rc == 0 else err.strip()}


def mount(device: str, unmount: bool = False) -> dict:
    if not re.fullmatch(r"/dev/[A-Za-z0-9/_\-]+", device):
        raise ValueError("Give a block device like /dev/sdb1")
    if not shutil.which("udisksctl"):
        raise RuntimeError("udisksctl is not installed (sudo apt install udisks2)")
    rc, out, err = run_argv(["udisksctl", "unmount" if unmount else "mount", "-b", device, "--no-user-interaction"], timeout=60)
    if rc:
        raise RuntimeError((err or out).strip()[:400] or f"udisksctl failed ({rc})")
    return {"device": device, "result": out.strip()}


# ---- packages -------------------------------------------------------------------------------------------------------
MANAGERS = ("apt", "pip", "pipx", "npm")


def package(manager: str, action: str, name: str | None = None) -> dict:
    """apt actions use sudo (privileged); pip installs into the user site (--user), npm globally into the user prefix."""
    if manager not in MANAGERS:
        raise ValueError(f"manager: {', '.join(MANAGERS)}")
    if action in ("install", "remove", "search", "info") and (not name or not PKG_RE.match(name)):
        raise ValueError("Give a valid package name")
    if manager == "apt":
        argv = {"install": ["sudo", "-n", "apt-get", "install", "-y", name or ""],
                "remove": ["sudo", "-n", "apt-get", "remove", "-y", name or ""],
                "update": ["sudo", "-n", "apt-get", "update"],
                "upgrade": ["sudo", "-n", "apt-get", "upgrade", "-y"],
                "list_upgradable": ["apt", "list", "--upgradable"],
                "search": ["apt-cache", "search", "--names-only", name or ""],
                "info": ["apt-cache", "policy", name or ""]}.get(action)
    elif manager == "pip":
        argv = {"install": ["python3", "-m", "pip", "install", "--user", "--break-system-packages", name or ""],
                "remove": ["python3", "-m", "pip", "uninstall", "-y", "--break-system-packages", name or ""],
                "list_upgradable": ["python3", "-m", "pip", "list", "--user", "--outdated"],
                "info": ["python3", "-m", "pip", "show", name or ""]}.get(action)
    elif manager == "pipx":
        argv = {"install": ["pipx", "install", name or ""], "remove": ["pipx", "uninstall", name or ""],
                "upgrade": ["pipx", "upgrade-all"], "info": ["pipx", "list"]}.get(action)
    else:
        argv = {"install": ["npm", "install", "-g", name or ""], "remove": ["npm", "uninstall", "-g", name or ""],
                "list_upgradable": ["npm", "outdated", "-g"], "search": ["npm", "search", "--parseable", name or ""],
                "info": ["npm", "view", name or "", "name", "version", "description"]}.get(action)
    if not argv:
        raise ValueError(f"{manager} does not support '{action}' here")
    if not shutil.which(argv[0] if argv[0] != "sudo" else argv[2]):
        raise RuntimeError(f"{argv[0] if argv[0] != 'sudo' else argv[2]} is not installed")
    rc, out, err = run_argv(argv, timeout=1800)
    text = (out + ("\n" + err if err else "")).strip()
    denied = bool(re.search(r"permission denied|a password is required|are you root|EACCES", text, re.I))
    return {"manager": manager, "action": action, "package": name, "exit_code": rc, "succeeded": rc == 0,
            "permission_denied": denied, "output": text[-4000:]}


MUTATING_PKG = {"install", "remove", "update", "upgrade"}


# ---- network --------------------------------------------------------------------------------------------------------
def network() -> dict:
    def j(argv):
        rc, out, _ = run_argv(argv)
        try:
            return json.loads(out) if rc == 0 else None
        except ValueError:
            return None
    addrs = j(["ip", "-j", "addr"]) or []
    routes = j(["ip", "-j", "route"]) or []
    rc, dev, _ = run_argv(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"])
    rc2, wifi, _ = run_argv(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list", "--rescan", "no"])
    return {"interfaces": [{"name": a["ifname"], "state": a.get("operstate"),
                            "addresses": [f"{x['local']}/{x['prefixlen']}" for x in a.get("addr_info", [])]} for a in addrs],
            "default_route": next((r for r in routes if r.get("dst") == "default"), None),
            "devices": dev.splitlines() if rc == 0 else [], "wifi": wifi.splitlines()[:20] if rc2 == 0 else []}


# ---- capability inventory -------------------------------------------------------------------------------------------
def capabilities() -> dict:
    tools = ["apt", "pip", "pipx", "npm", "docker", "podman", "git", "systemctl", "xdotool", "udisksctl", "nmcli",
             "python3", "node", "tailscale", "ssh", "nmap", "curl"]
    rc, _, _ = run_argv(["sudo", "-n", "true"])
    return {"commands": {t: bool(shutil.which(t)) for t in tools},
            "sudo_without_password": rc == 0,
            "display": gui_env().get("DISPLAY"),
            "note": "Privileged actions (sudo, system files, services, apt) always need the owner's approval – desktop or Face ID."}
