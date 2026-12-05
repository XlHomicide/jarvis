"""Multi-agent orchestration.

``delegate`` runs a focused tool loop (on the agent's assigned model, else the default) for one specialist agent, restricted to that
agent's tools (permissions and approvals still enforced by the registry). ``coordinate``
splits a task across several agents, passing each agent the previous agents' findings
(shared context), then synthesises a final answer.
"""
from __future__ import annotations

import json

from core.events import bus
from core.orchestration.registry import registry
from security.auth import Principal

MAX_ROUNDS = 6


def _profile(agent: str) -> dict:
    from evolution.extensions import agent_profiles
    a = registry.agents.get(agent)
    if not a:
        raise KeyError(f"Unknown agent '{agent}'. Available: {', '.join(registry.agents)}")
    prof = agent_profiles.get(agent, {})
    return {"name": a.name, "description": a.description, "tools": list(a.tools),
            "system_prompt": prof.get("system_prompt") or f"You are the {a.name} of JARVIS. {a.description}",
            "memory_access": prof.get("memory_access", agent == "personal")}


def delegate(agent: str, task: str, principal: Principal, context: str = "", conversation_id: int | None = None) -> dict:
    from core.intelligence import providers
    p = _profile(agent)
    tools = [registry.tools[t].openai_schema() for t in p["tools"] if t in registry.tools]
    sys = p["system_prompt"] + "\nWork only within your tools. Be concise and factual; report exactly what you did and found."
    if p["memory_access"]:
        from memory.store import relevant_memories
        mems = relevant_memories(task, 8)
        if mems:
            sys += "\nRelevant memories:\n" + "\n".join(f"- {m['content']}" for m in mems)
    messages = [{"role": "system", "content": sys},
                {"role": "user", "content": (f"Context from other agents:\n{context}\n\n" if context else "") + f"Task: {task}"}]
    pid, m = providers.agent_selection(agent)       # the agent's own model if the owner assigned one, else the default
    prov = providers.get(pid)
    actions = []
    native: dict = {}
    bus.publish("agent.delegated", {"agent": agent, "task": task[:200], "model": f"{pid}:{m}"})
    for _ in range(MAX_ROUNDS):
        r = prov.round(m, messages, tools, native=native, purpose=f"agent:{agent}")
        if not r.calls:
            return {"agent": agent, "result": r.content or "", "actions": actions, "model": f"{pid}:{m}"}
        if r.native is not None:
            native[r.calls[0]["id"]] = r.native
        messages.append({"role": "assistant", "content": r.content or None,
                         "tool_calls": [{"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}} for c in r.calls]})
        for tc in r.calls:
            try:
                args = json.loads(tc["arguments"] or "{}")
            except ValueError:
                args = {}
            if tc["name"] not in p["tools"]:
                res = {"ok": False, "error": f"{tc['name']} is outside this agent's permissions"}
            else:
                res = registry.execute(tc["name"], args, principal, conversation_id, tc["id"])
            actions.append({"tool": tc["name"], "ok": res.get("ok"), "pending_approval": res.get("pending_approval", False)})
            messages.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(res, default=str)[:10000]})
    return {"agent": agent, "result": "Stopped after maximum steps.", "actions": actions, "model": f"{pid}:{m}"}


def coordinate(task: str, agents: list[str], principal: Principal, conversation_id: int | None = None) -> dict:
    findings = []
    for a in agents:
        ctx = "\n\n".join(f"[{f['agent']}] {f['result']}" for f in findings)
        findings.append(delegate(a, task, principal, ctx, conversation_id))
    from core.intelligence.engine import complete
    summary = complete("Combine these specialist agent findings into one clear answer for the owner:\n\n" +
                       "\n\n".join(f"[{f['agent']}] {f['result']}" for f in findings) + f"\n\nOriginal task: {task}",
                       purpose="coordination", max_tokens=900)
    return {"task": task, "agents": agents, "findings": findings, "summary": summary}
