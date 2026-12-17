"""Tool registry + execution pipeline shared by all agents.

Execution flow for every action (whatever client asked for it):
  1. authenticate (done by the API layer → Principal)
  2. resolve tool + validate arguments
  3. classify risk (static or per-call, e.g. shell commands)
  4. forbidden → refuse;  needs approval → create approval & notify all clients
  5. execute locally on the Kali machine
  6. audit log + agent run history + broadcast result
"""
from __future__ import annotations

import inspect
import json
import time
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable

from core.events import bus
from database.db import db, now
from security.auth import Principal, SYSTEM
from security.policy import RISK_ORDER, audit, needs_approval


@dataclass
class ToolContext:
    principal: Principal
    conversation_id: int | None = None


@dataclass
class Tool:
    name: str
    agent: str
    description: str
    parameters: dict
    handler: Callable[..., Any]
    risk: str | Callable[[dict], tuple[str, str]] = "safe"
    # e.g. sudo / software install: approve from the desktop only. May be a per-call predicate.
    local_approval_only: bool | Callable[[dict], bool] = False
    extension: str | None = None  # set for tools provided by an installed extension
    module: str | None = None     # set for tools provided by an integrated module
    available: Callable[[], tuple[bool, str]] | None = None  # e.g. module operational? (hidden + refused if not)

    def is_available(self) -> tuple[bool, str]:
        if self.agent in registry.paused_agents():
            return False, f"The {self.agent} agent is paused. Resume it in JARVIS City."
        if self.available is None:
            return True, "ok"
        try:
            return self.available()
        except Exception as exc:
            return False, f"availability check failed: {exc}"

    def requires_local(self, args: dict) -> bool:
        if callable(self.local_approval_only):
            try:
                return bool(self.local_approval_only(args))
            except Exception:
                return True  # fail closed
        return bool(self.local_approval_only)

    def assess(self, args: dict, principal: Principal | None = None) -> tuple[str, str]:
        if callable(self.risk):
            # same arity dispatch as handler: a classifier may optionally ask who is asking (e.g. device_run
            # downgrading a paired device's usual auto-execute path for a non-desktop client).
            sig = inspect.signature(self.risk)
            return self.risk(args, principal) if len(sig.parameters) >= 2 else self.risk(args)
        return self.risk, f"{self.name} is classified as {self.risk}."

    def openai_schema(self) -> dict:
        return {"type": "function", "function": {
            "name": self.name, "description": f"[{self.agent} agent] {self.description}",
            "parameters": self.parameters}}


@dataclass
class Agent:
    key: str
    name: str
    description: str
    tools: list[str] = field(default_factory=list)


class Registry:
    def __init__(self) -> None:
        self.tools: dict[str, Tool] = {}
        self.agents: dict[str, Agent] = {}
        self.inflight: dict[int, tuple[str, str, float]] = {}   # live tool calls: id -> (agent, tool, started) – drives the City
        self._inflight_seq = 0
        self._paused: tuple[float, frozenset] = (0.0, frozenset())
        self.duplicates: dict[str, int] = {}      # tool name -> times it was registered again (audit: scripts/audit.py)

    # ---- registration --------------------------------------------------------
    def agent(self, key: str, name: str, description: str) -> Agent:
        a = self.agents.setdefault(key, Agent(key, name, description))
        return a

    def tool(self, agent: str, name: str, description: str, parameters: dict | None = None,
             risk: str | Callable = "safe", local_approval_only: bool | Callable = False):
        params = parameters or {"type": "object", "properties": {}}
        params.setdefault("type", "object")
        params.setdefault("properties", {})

        def deco(fn: Callable) -> Callable:
            if name in self.tools:
                self.duplicates[name] = self.duplicates.get(name, 0) + 1
            self.tools[name] = Tool(name, agent, description, params, fn, risk, local_approval_only)
            self.agents[agent].tools.append(name)
            return fn
        return deco

    def schemas(self) -> list[dict]:
        """Tools offered to the AI: only those whose module/integration is currently available."""
        # snapshot first: module/extension threads may add or remove tools while availability is being checked
        return [t.openai_schema() for t in list(self.tools.values()) if t.is_available()[0]]

    # ---- execution -------------------------------------------------------------
    def execute(self, name: str, args: dict | None, principal: Principal = SYSTEM,
                conversation_id: int | None = None, tool_call_id: str | None = None,
                approved: bool = False) -> dict:
        args = args or {}
        tool = self.tools.get(name)
        if tool is None:
            return {"ok": False, "error": f"Unknown tool '{name}'"}
        ok, why = tool.is_available()
        if not ok:
            audit(principal, name, args, "unavailable", why, tool.agent, None)
            return {"ok": False, "unavailable": True, "error": why}
        missing = [r for r in tool.parameters.get("required", []) if r not in args]
        if missing:
            return {"ok": False, "error": f"Missing required arguments: {', '.join(missing)}"}

        risk, reason = tool.assess(args, principal)
        if risk == "forbidden":
            audit(principal, name, args, "refused", reason, tool.agent, risk)
            return {"ok": False, "refused": True, "error": reason}

        if not approved and needs_approval(risk, principal):
            aid = db.insert(
                "approvals", action=name, agent=tool.agent, params=json.dumps(args), reason=reason, risk=risk,
                status="pending", requested_by=principal.username, source=principal.client,
                conversation_id=conversation_id, tool_call_id=tool_call_id, created_at=now(),
            )
            audit(principal, name, args, "awaiting_approval", reason, tool.agent, risk)
            approval = self.get_approval(aid)
            bus.publish("approval.requested", approval)
            from backend.services.notifications import notify
            notify("Approval required", f"{tool.agent} agent wants to run {name}: {_brief(args)}",
                   level="warning", category="approval")
            return {"ok": False, "pending_approval": True, "approval_id": aid,
                    "message": f"This action needs the owner's approval (request #{aid}). {reason}"}

        if not approved and risk == "moderate" and not principal.is_local:
            # under "supervised" this would have needed approval; the owner's autonomy level waived it
            from backend.services.notifications import notify
            from security.policy import general_autonomy_level
            notify("Auto-approved by JARVIS",
                   f"{tool.agent} agent ran {name} automatically ({general_autonomy_level()} mode): {_brief(args)}",
                   level="info", category="autonomy")

        return self._run(tool, args, ToolContext(principal, conversation_id), risk)

    # ---- agent pause / resume (a real switch: a paused agent's tools are hidden from the AI and refused)
    def paused_agents(self) -> frozenset:
        ts, cached = self._paused
        if time.time() - ts < 2.0:
            return cached
        from backend.services import kv
        cur = frozenset(kv.get("agents_paused", []) or [])
        self._paused = (time.time(), cur)
        return cur

    def set_agent_paused(self, key: str, paused: bool) -> list[str]:
        if key not in self.agents:
            raise KeyError(f"Unknown agent '{key}'")
        from backend.services import kv
        cur = set(kv.get("agents_paused", []) or [])
        (cur.add if paused else cur.discard)(key)
        kv.set("agents_paused", sorted(cur))
        self._paused = (0.0, frozenset())
        bus.publish("agent.paused", {"agent": key, "paused": paused})
        return sorted(cur)

    def running(self) -> list[dict]:
        return [{"agent": a, "tool": t, "since": st} for a, t, st in list(self.inflight.values())]

    def _run(self, tool: Tool, args: dict, ctx: ToolContext, risk: str) -> dict:
        start = time.time()
        self._inflight_seq += 1
        token = self._inflight_seq
        self.inflight[token] = (tool.agent, tool.name, start)
        bus.publish("agent.start", {"agent": tool.agent, "tool": tool.name})
        try:
            sig = inspect.signature(tool.handler)
            result = tool.handler(args, ctx) if len(sig.parameters) >= 2 else tool.handler(args)
            status = "ok"
            out = {"ok": True, "result": result}
        except Exception as exc:  # report errors to the model/user instead of crashing
            status = "error"
            out = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            traceback.print_exc()
        finally:
            self.inflight.pop(token, None)
        ms = int((time.time() - start) * 1000)
        db.insert("agent_runs", agent=tool.agent, tool=tool.name, status=status, duration_ms=ms,
                  conversation_id=ctx.conversation_id, created_at=now())
        audit(ctx.principal, tool.name, args, status, out.get("result", out.get("error")), tool.agent, risk)
        bus.publish("agent.run", {"agent": tool.agent, "tool": tool.name, "status": status, "ms": ms})
        return out

    # ---- approvals -------------------------------------------------------------
    def get_approval(self, aid: int) -> dict | None:
        row = db.one("SELECT * FROM approvals WHERE id=?", (aid,))
        if row and row.get("params"):
            row["params"] = json.loads(row["params"])
        return row

    def decide(self, aid: int, approve: bool, principal: Principal, via: str = "button", face_id: bool = False) -> dict:
        """Approve or reject one pending request. ``via``: button | text | voice (recorded in the history).
        The pending → decided transition is one conditional UPDATE, so two decisions arriving together (a button
        and a spoken "approve") can never both run the action."""
        ap = self.get_approval(aid)
        if not ap:
            raise KeyError("Approval not found")
        if ap["status"] != "pending":
            raise ValueError(f"Approval #{aid} is already {ap['status']}")
        tool = self.tools.get(ap["action"])
        if approve and tool is None:
            raise ValueError(f"the action '{ap['action']}' no longer exists (its module was disabled or removed); deny it")
        if approve and tool.requires_local(ap["params"]) and not principal.is_local and not face_id:
            raise PermissionError("This action is privileged: approve it on the desktop app, or with Face ID on your iPhone.")
        with db.tx() as c:
            claimed = c.execute("UPDATE approvals SET status=?, decided_at=?, decided_by=?, decided_via=? "
                                "WHERE id=? AND status='pending'",
                                ("approved" if approve else "rejected", now(), principal.username, via, aid)).rowcount
        if claimed != 1:
            raise ValueError(f"Approval #{aid} was already decided")
        if not approve:
            audit(principal, ap["action"], ap["params"], "rejected", None, ap["agent"], ap["risk"])
            result = {"ok": False, "rejected": True}
        else:
            requester = Principal(username=ap["requested_by"] or "owner", client=ap["source"] or "remote")
            result = self._run(tool, ap["params"], ToolContext(requester, ap["conversation_id"]), ap["risk"])
            db.update("approvals", aid, status="completed" if result.get("ok") else "failed",
                      result=json.dumps(result, default=str)[:8000])
        final = self.get_approval(aid)
        bus.publish("approval.decided", final)
        if ap["conversation_id"]:
            from core.intelligence.engine import post_approval_result
            post_approval_result(ap, approve, result)
        return {"approval": final, "result": result}

    def pending(self) -> list[dict]:
        rows = db.query("SELECT * FROM approvals WHERE status='pending' ORDER BY id DESC")
        for r in rows:
            r["params"] = json.loads(r["params"] or "{}")
            t = self.tools.get(r["action"])
            r["privileged"] = bool(t and t.requires_local(r["params"]))   # desktop, or Face ID on the iPhone
        return rows


def _brief(args: dict) -> str:
    s = json.dumps(args, default=str)
    return s if len(s) < 160 else s[:157] + "…"


registry = Registry()

# Agent catalogue (tools are attached by the modules in agents/)
registry.agent("system", "System Agent", "Computer control, process & service management, monitoring, diagnostics.")
registry.agent("files", "File Agent", "File operations, organisation, duplicate detection, storage analysis.")
registry.agent("research", "Research Agent", "Web research, reading pages, summarising information.")
registry.agent("developer", "Developer Agent", "Code analysis, tests, git status, debugging, self-upgrade drafts.")
registry.agent("personal", "Personal Assistant Agent", "Tasks, reminders, notes, calendar, briefings, memory, email, calls.")
registry.agent("market", "Market Research Agent", "Market prices, watchlists and financial event monitoring. Never trades.")
registry.agent("interface", "Interface Agent", "Opens and closes JARVIS applications and the on-demand navigation panel.")
registry.agent("security", "Security Agent", "Security checks, events, audit log and approved fixes.")
registry.agent("database", "Database Agent", "Browse and query SQLite databases; approved, backed-up writes.")
registry.agent("media", "Media Agent", "Media Studio: library, transcription, video summaries, Kokoro speech, screenshots, images, audio processing and conversion.")
registry.agent("mobile", "Mobile Agent", "Mobile Command Centre: phone connection, signed-in devices, push notifications to the phone.")
registry.agent("serious", "Serious Mode", "Serious Mode: strongest models, maximum reasoning, specialist team, overnight build missions.")
registry.agent("automation", "Automation Agent", "Automation Studio: owner-defined triggers that run tool steps through the approval policy.")
registry.agent("network", "Network Agent", "Interfaces, Wi-Fi, connections, open ports, Tailscale, LAN devices and network diagnostics.")
registry.agent("cyber", "Cybersecurity Agent", "Authorized security testing via HexStrike: scope, tool selection, assessments, vulnerability analysis and reports.")
registry.agent("osint", "OSINT Agent", "Lawful research of publicly available information: username and domain/infrastructure intelligence, investigation cases, evidence and reports.")
registry.agent("repos", "GitHub Repository Manager", "Discover, inspect and assess open-source GitHub repositories (activity, licence, dependencies, security, compatibility) before integration. Read-only; clones nothing.")
registry.agent("forensics", "Digital Forensics Agent", "Read-only file examination (hashes, type, metadata, strings, signature scan, integrity baselines) with evidence cases and chain-of-custody reports. Originals are never modified.")
registry.agent("threat", "Threat Intelligence Agent", "IOC extraction and classification, public CVE lookup, indicator reputation (when a key is configured) and YARA/Sigma rule management. A match is a signal, never proof.")
registry.agent("aidev", "AI Development Agent", "Project analysis and an overview of JARVIS's development capability (Developer tools/Studio, multi-agent orchestration, repository manager, local models, build history). Read-only; acting on code stays with the Developer tools.")
registry.agent("vpn", "VPN Agent", "Controls the real NetworkManager VPN/WireGuard connections: status, connect, disconnect, diagnose. Never claims protection it has not verified.")
registry.agent("trading", "Trading Agent", "Paper trading (virtual money only) and the broker-connection architecture. Real orders are never placed by the AI.")
registry.agent("discord", "Discord Bot Creator", "Generates, edits and runs Discord bot projects (Python / JavaScript).")
registry.agent("device", "Device Agent", "Universal command execution: pairs devices you own and runs shell/Python jobs on them, gated by the same approval floor as every other dangerous action.")
