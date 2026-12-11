"""OPERATIONS AGENT – lets JARVIS in chat delegate to the specialist agent network and use project memory."""
from __future__ import annotations

from core import agent_network as an
from core import intelligence_memory as im
from core.orchestration.registry import registry

A = "operations"
registry.agent(A, "Operations Agent", "Delegates work to the specialist agents (coding, research, cybersecurity, system administration, automation), plans multi-agent jobs and keeps project memory.")
STR = {"type": "string"}
INT = {"type": "integer"}


def _p(required=(), **props):
    return {"type": "object", "properties": props, "required": list(required)}


@registry.tool(A, "network_delegate", "Hand a task to one specialist agent of the agent network (it runs in the background; check it with network_task). Roles: " + ", ".join(an.ROLES),
               _p(["role", "instruction"], role={"type": "string", "enum": list(an.ROLES)}, instruction=STR, depends_on={"type": "array", "items": INT}, project_id=INT))
def network_delegate(a, ctx):
    t = an.create(a["instruction"], a["role"], depends_on=a.get("depends_on"), project_id=a.get("project_id"), created_by=ctx.principal.username, created_via=ctx.principal.client)
    return {"task_id": t["id"], "role": t["role"], "status": t["status"], "duplicate": t.get("duplicate", False)}


@registry.tool(A, "network_plan", "Split a bigger goal into tasks for several specialist agents and queue them with a final task that combines their results.", _p(["goal"], goal=STR, project_id=INT))
def network_plan(a, ctx):
    return an.plan(a["goal"], ctx.principal.client, a.get("project_id"))


@registry.tool(A, "network_task", "Status and result of an agent-network task, or the status of all agents when no id is given.", _p(task_id=INT))
def network_task(a):
    if a.get("task_id"):
        t = an.get(int(a["task_id"]))
        return {"id": t["id"], "role": t["role"], "status": t["status"], "result": t["result"], "error": t["error"]}
    return {"agents": [{"role": x["role"], "status": x["status"], "current": x["current"]} for x in an.status()["agents"]]}


@registry.tool(A, "project_create", "Create a project that JARVIS should remember and keep context for.", _p(["name"], name=STR, description=STR, context=STR))
def project_create(a):
    return im.project_create(a["name"], a.get("description", ""), a.get("context", ""))


@registry.tool(A, "project_decision", "Record a decision (and why) for a project so it is remembered.", _p(["decision"], decision=STR, rationale=STR, project=STR))
def project_decision(a, ctx):
    pid = None
    if a.get("project"):
        p = next((x for x in im.project_list() if x["name"].lower() == a["project"].lower()), None)
        if not p:
            raise ValueError(f"No project called '{a['project']}'")
        pid = p["id"]
    return im.decision_add(pid, a["decision"], a.get("rationale", ""), ctx.principal.username)


@registry.tool(A, "project_context", "Relevant memories, project context, decisions and open work for a topic – use before starting new work.", _p(["topic"], topic=STR))
def project_context(a):
    return {"context": im.context_for(a["topic"]), "unfinished": {k: len(v) for k, v in im.unfinished().items()}}
