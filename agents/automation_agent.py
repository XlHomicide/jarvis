"""Automation agent – create, change and run owner-defined automations (Automation Studio).

Creating or changing an automation is at least as risky as its riskiest step would be outside one: saving one that
contains moderate or dangerous steps needs approval from a remote device (desktop is fine), and dangerous steps
still ask for approval on every run. Nothing here can approve anything."""
from __future__ import annotations

from core import automations as au
from core.orchestration.registry import registry

A = "automation"
TRIG = {"type": "object", "description": "{type: daily, at: 'HH:MM', days: [0-6, Monday=0]} | {type: interval, minutes: >=5} | "
        "{type: metric, metric: cpu|mem|disk, above: percent, cooldown_minutes} | {type: file, folder, pattern: '*.pdf'} | {type: manual}"}
STEPS = {"type": "array", "description": "Up to 10 steps, each {tool: <tool name>, args: {...}}. String args may use {file} {name} "
         "(file trigger), {value} (metric trigger), {time} {date}. Call automation_tools first for valid tools.",
         "items": {"type": "object", "properties": {"tool": {"type": "string"}, "args": {"type": "object"}}, "required": ["tool"]}}


def _save_risk(a):
    try:
        steps = au.validate_steps(a.get("steps") or []) if a.get("steps") is not None else (au.get(a["id"])["steps"] if a.get("id") else [])
    except Exception:
        return "moderate", "Saving an automation whose steps can't be checked yet."
    r = au.overall_risk(steps) if steps else "safe"
    if r == "safe":
        return "safe", "Every step is a safe, read-only or informational action."
    return "moderate", f"The automation contains {r} steps; once saved it runs them unattended " \
                       f"({'each run still asks for approval' if r == 'dangerous' else 'without asking'})."


def _via(ctx):
    return getattr(getattr(ctx, "principal", None), "client", "desktop")


@registry.tool(A, "automation_tools", "List the tools an automation step can use, with risk levels and parameters.",
               {"type": "object", "properties": {"search": {"type": "string"}}})
def automation_tools(a):
    q = (a.get("search") or "").lower()
    return [{k: t[k] for k in ("name", "agent", "risk", "description")} for t in au.usable_tools()
            if not q or q in t["name"] or q in t["description"].lower()][:80]


@registry.tool(A, "automation_list", "List the owner's automations with their triggers, steps, last run and status.")
def automation_list(a):
    return [{k: x[k] for k in ("id", "name", "enabled", "describe", "steps", "last_run", "last_status", "run_count")} for x in au.list_all()]


@registry.tool(A, "automation_create", "Create an automation: a trigger plus tool steps (Automation Studio). Example: daily 08:00 → "
               "send_notification. Steps go through the normal approval policy.",
               {"type": "object", "properties": {"name": {"type": "string"}, "trigger": TRIG, "steps": STEPS,
                                                 "enabled": {"type": "boolean"}}, "required": ["name", "trigger", "steps"]},
               risk=_save_risk)
def automation_create(a, ctx):
    return au.create(a["name"], a["trigger"], a["steps"], _via(ctx), a.get("enabled", True))


@registry.tool(A, "automation_update", "Change an automation's name, trigger or steps.",
               {"type": "object", "properties": {"id": {"type": "integer"}, "name": {"type": "string"}, "trigger": TRIG, "steps": STEPS},
                "required": ["id"]}, risk=_save_risk)
def automation_update(a, ctx):
    return au.update(a["id"], a.get("name"), a.get("trigger"), a.get("steps"), _via(ctx))


@registry.tool(A, "automation_set_enabled", "Turn an automation on or off.",
               {"type": "object", "properties": {"id": {"type": "integer"}, "enabled": {"type": "boolean"}}, "required": ["id", "enabled"]},
               risk=lambda a: ("safe", "Turning an automation off only stops it.") if not a.get("enabled") else _save_risk({"id": a.get("id")}))
def automation_set_enabled(a):
    return au.set_enabled(a["id"], a["enabled"])


@registry.tool(A, "automation_delete", "Delete an automation and its run history.",
               {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]}, risk="moderate")
def automation_delete(a):
    return au.delete(a["id"])


@registry.tool(A, "automation_run_now", "Run an automation once now (its steps still follow the approval policy).",
               {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]}, risk=lambda a: _save_risk({"id": a.get("id")}))
def automation_run_now(a):
    return au.run(int(a["id"]), {}, "run by hand")


@registry.tool(A, "automation_runs", "Recent runs of one automation (or all), with each step's result.",
               {"type": "object", "properties": {"id": {"type": "integer"}, "limit": {"type": "integer"}}})
def automation_runs(a):
    return au.runs(a.get("id"), int(a.get("limit") or 20))
