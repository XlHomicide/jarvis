"""Autonomy modes – how much JARVIS may do on its own.

  1 SUGGEST      analyse & propose only; no code is written.
  2 DEVELOP      build modules/agents/extensions/patches in isolated workspaces; every install needs approval.
  3 APPROVED     develop + auto-install *low-risk*, fully validated extensions; maintenance jobs run.
  4 MAINTENANCE  low-risk maintenance runs automatically (diagnostics, dependency checks, tests, backups,
                 update checks/downloads); no code generation without the owner asking.

No mode can bypass security: sensitive permissions, privilege escalation, security-policy,
authentication and update-system changes, destructive operations, external communications and
financial operations always require explicit approval. The mode itself can only be changed by the
owner (authenticated UI/API) – there is deliberately no AI tool for it.
"""
from __future__ import annotations

from backend.services import kv

MODES = {
    1: {"name": "Suggest", "analyse": True, "develop": False, "auto_install_low_risk": False, "maintenance": False},
    2: {"name": "Develop", "analyse": True, "develop": True, "auto_install_low_risk": False, "maintenance": False},
    3: {"name": "Approved autonomy", "analyse": True, "develop": True, "auto_install_low_risk": True, "maintenance": True},
    4: {"name": "Maintenance autonomy", "analyse": True, "develop": False, "auto_install_low_risk": False, "maintenance": True},
}
DESCRIPTIONS = {
    1: "JARVIS analyses itself and suggests improvements. No code changes.",
    2: "JARVIS develops modules, patches, agents and extensions in isolated workspaces. Installation requires approval.",
    3: "JARVIS develops, tests and installs low-risk changes within policy. Major/sensitive changes require approval.",
    4: "JARVIS performs low-risk maintenance automatically (updates check, diagnostics, dependency checks, tests, backups).",
}
# Paths generated code may never change without explicit approval (security safeguards).
PROTECTED_PATHS = ("security/", "updater/", "evolution/autonomy.py", "evolution/sandbox.py", "evolution/testing.py",
                   "evolution/extensions.py", "backend/api/app.py", "core/orchestration/registry.py", "database/db.py",
                   "systemd/", "scripts/install.sh")


def mode() -> int:
    try:
        m = int(kv.get("autonomy_mode", 2))
    except (TypeError, ValueError):
        m = 2
    return m if m in MODES else 2


def policy() -> dict:
    m = mode()
    return {"mode": m, **MODES[m], "description": DESCRIPTIONS[m]}


def set_mode(m: int) -> dict:
    if m not in MODES:
        raise ValueError("Mode must be 1, 2, 3 or 4")
    kv.set("autonomy_mode", m)
    from evolution import history
    history.record("decision", f"Autonomy mode set to {m} ({MODES[m]['name']})", outcome="applied")
    return policy()


class NotAllowed(PermissionError):
    pass


def require(capability: str) -> None:
    p = policy()
    if not p.get(capability):
        raise NotAllowed(f"Autonomy mode {p['mode']} ({p['name']}) does not allow '{capability}'. "
                         f"The owner can change the mode in the Evolution Centre.")


def touches_protected(paths: list[str]) -> list[str]:
    return [p for p in paths if any(p == x or p.startswith(x) for x in PROTECTED_PATHS)]


# ---------------------------------------------------------------- maintenance window + resource ceiling
# Unset (empty string) means "no window configured" – maintenance runs on its existing fixed cadence,
# unchanged from before this setting existed. The resource ceiling itself isn't a second set of numbers:
# it reuses modules/resources.py's existing free-memory floor and I/O-saturation checks (see
# evolution/overnight.py), since those were already tuned for this machine's RAM/USB-disk freeze history.
def maintenance_window() -> dict:
    return {"start": kv.get("maintenance_window_start", "") or "", "end": kv.get("maintenance_window_end", "") or ""}


def set_maintenance_window(start: str | None, end: str | None) -> dict:
    for label, v in (("start", start), ("end", end)):
        if v:
            try:
                h, m = (int(x) for x in v.split(":"))
                assert 0 <= h < 24 and 0 <= m < 60
            except (ValueError, AssertionError):
                raise ValueError(f"{label} must be HH:MM (24h), got {v!r}")
    kv.set("maintenance_window_start", start or "")
    kv.set("maintenance_window_end", end or "")
    return maintenance_window()


def in_maintenance_window(now_dt=None) -> tuple[bool, str]:
    w = maintenance_window()
    if not w["start"] or not w["end"]:
        return True, "no maintenance window configured"
    from datetime import datetime
    dt = now_dt or datetime.now()
    sh, sm = (int(x) for x in w["start"].split(":"))
    eh, em = (int(x) for x in w["end"].split(":"))
    cur, s, e = dt.hour * 60 + dt.minute, sh * 60 + sm, eh * 60 + em
    inside = (s <= cur < e) if s <= e else (cur >= s or cur < e)  # overnight wraparound, e.g. 22:00-07:00
    return inside, f"{'inside' if inside else 'outside'} the configured {w['start']}-{w['end']} window"
