"""Serious Mode agent – the switch, its status/limits, the specialist team and overnight build missions.
Approval rules are unchanged: starting a build from a remote device needs approval; nothing here approves anything."""
from __future__ import annotations

from core import serious_builds, serious_mode, serious_team
from core.orchestration.registry import registry

SM = "serious"
S = {"type": "string"}


def _p(req, **props):
    return {"type": "object", "properties": props, "required": req}


@registry.tool(SM, "serious_mode_status", "Serious Mode status: on/off, the model it uses per kind of task with reasoning effort, "
               "fallbacks, capabilities that are NOT available, this month's AI spend and hard limit, the running build mission.", _p([]))
def serious_mode_status(a):
    return serious_mode.status()


@registry.tool(SM, "serious_mode_set", "Turn Serious Mode on (strongest models, maximum reasoning, independent reviews) or off "
               "(Normal Mode: efficient everyday selection). Speak/return the message it gives verbatim.", _p(["on"], on={"type": "boolean"}))
def serious_mode_set(a, ctx):
    via = ctx.principal.client if ctx.principal.client in ("desktop", "remote") else "system"
    r = serious_mode.activate(ctx.principal.username, via) if a["on"] else serious_mode.deactivate(ctx.principal.username, via)
    return {"on": r["on"], "message": r["message"]}


@registry.tool(SM, "serious_collaborate", "Specialist team: several AI models (planner, researcher, architect, programmer, debugger, "
               "security auditor, QA, final reviewer) work on a goal, challenge each other, and JARVIS combines one final result. "
               "For substantial planning, architecture, analysis or design questions. Costs several model calls.",
               _p(["goal"], goal=S, context=S, roles={"type": "array", "items": {"type": "string", "enum": list(serious_team.ROLES)}}))
def serious_collaborate(a):
    r = serious_team.collaborate(a["goal"], a.get("context") or "", a.get("roles"))
    return {"final": r["final"], "team": r["team"], "synthesis_model": r["synthesis_model"], "seconds": r["seconds"],
            "challenges": [{"role": c["role"], "model": c["model"], "summary": c["text"][:1200]} for c in r["contributions"]
                           if c["role"] in serious_team.CRITICS]}


@registry.tool(SM, "serious_build_start", "Start an autonomous Serious Mode build mission: a NEW standalone application in its own "
               "folder (~/JARVIS-Projects), planned by the specialist team, written by the strongest code model, tested in a "
               "sandbox, debugged, independently reviewed, with checkpoints and a final report. Runs in the background (overnight "
               "if needed) within the mission budget. Turns Serious Mode on.",
               _p(["goal"], goal={"type": "string", "description": "what to build, as fully as the owner described it"}, title=S),
               risk=lambda a: ("moderate", "Spends AI budget for hours and creates a new project folder; generated code runs only in the sandbox."))
def serious_build_start(a, ctx):
    try:
        return serious_builds.start(a["goal"], a.get("title"), ctx.principal.username, ctx.principal.client)
    except serious_builds.MissionError as exc:
        return {"started": False, "error": str(exc)}


@registry.tool(SM, "serious_build_status", "Status of build missions (or one mission: phase, iteration, tests, cost, log tail, report).",
               _p([], mission_id={"type": "integer"}))
def serious_build_status(a):
    if a.get("mission_id"):
        m = serious_builds.get(int(a["mission_id"]))
        if not m:
            return {"error": "No such mission"}
        return {**{k: m[k] for k in ("id", "title", "status", "phase", "iteration", "path", "tests_passed", "cost_usd", "budget_usd")},
                "log_tail": (m["log"] or "")[-2500:], "report": (m.get("report") or "")[:4000]}
    return {"missions": serious_builds.listing(10)}


@registry.tool(SM, "serious_build_stop", "Stop a running build mission after its current step (a checkpoint is saved).",
               _p(["mission_id"], mission_id={"type": "integer"}))
def serious_build_stop(a):
    return serious_builds.stop(int(a["mission_id"]))
