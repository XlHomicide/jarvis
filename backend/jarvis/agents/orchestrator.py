"""Central orchestrator: conversations, context, agent delegation and loop prevention."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import TYPE_CHECKING, Any, Literal

from jarvis.agents.definitions import AGENT_MAP, AGENTS, PERSONA, RULES, AgentSpec, tool_names_for
from jarvis.agents.fallback import FallbackRouter, offline_help
from jarvis.agents.runner import AgentResult, estimate_tokens, run_agent
from jarvis.ai.provider import AIUnavailable
from jarvis.ai.tools import Budget, ToolContext, ToolResult
from jarvis.security.command_policy import Risk
from jarvis.security.secrets import redact

if TYPE_CHECKING:  # pragma: no cover
    from jarvis.app_context import AppContext

log = logging.getLogger("jarvis.orchestrator")

DELEGATABLE = [a.name for a in AGENTS if a.name not in ("jarvis", "planner")]


class Orchestrator:
    def __init__(self, app: "AppContext"):
        self.app = app
        self.agents: dict[str, AgentSpec] = dict(AGENT_MAP)
        self.fallback = FallbackRouter(app)
        self.active: dict[str, asyncio.Task] = {}
        self.internal_tools = {
            "delegate_to_agent": self._tool_delegate,
            "run_complex_task": self._tool_run_task,
            "task_status": self._tool_task_status,
        }
        self._ensure_self_project()

    def _ensure_self_project(self) -> None:
        from jarvis.core.paths import INSTALL_ROOT

        try:
            if not self.app.projects.get("JARVIS"):
                self.app.projects.register("JARVIS", str(INSTALL_ROOT), description="JARVIS itself (self-improvement target)")
        except Exception:
            log.debug("could not register JARVIS as a project", exc_info=True)

    # --------------------------------------------------------- agent info
    def describe_agents(self) -> list[dict[str, Any]]:
        state = self.app.agents_state.snapshot()
        out = []
        for a in AGENTS:
            toggle = self.app.settings.current.agents.agents.get(a.name)
            names = tool_names_for(a, self.app.tools.names(), self.app.tools)
            out.append({"name": a.name, "title": a.title, "description": a.description, "max_risk": a.max_risk.label,
                        "tools": names, "tool_count": len(names), "enabled": toggle.enabled if toggle else True,
                        "can_delegate": a.can_delegate, **{k: v for k, v in state.get(a.name, {}).items() if k != "agent"}})
        return out

    def enabled(self, name: str) -> bool:
        t = self.app.settings.current.agents.agents.get(name)
        return t.enabled if t else True

    def internal_tool_defs(self, spec: AgentSpec, depth: int) -> list[dict[str, Any]]:
        if not spec.can_delegate or depth >= self.app.settings.current.ai.max_agent_depth:
            return []
        agents_desc = "; ".join(f"{a.name}: {a.description}" for a in AGENTS if a.name in DELEGATABLE and self.enabled(a.name))
        return [
            {"type": "function", "name": "delegate_to_agent", "strict": False,
             "description": f"Hand a self-contained sub-task to a specialist agent and get its report back. Agents — {agents_desc}",
             "parameters": {"type": "object", "additionalProperties": False, "required": ["agent", "task"],
                            "properties": {"agent": {"type": "string", "enum": [a for a in DELEGATABLE if self.enabled(a)]},
                                           "task": {"type": "string", "description": "precise task with names, paths and the desired outcome"},
                                           "context": {"type": "string", "description": "relevant facts already known"}}}},
            {"type": "function", "name": "run_complex_task", "strict": False,
             "description": "Create a tracked multi-step task: the planning agent decomposes the goal, specialist agents execute "
                            "the steps (in parallel where independent) and you receive a consolidated report. Use for broad goals.",
             "parameters": {"type": "object", "additionalProperties": False, "required": ["goal"],
                            "properties": {"goal": {"type": "string"}, "title": {"type": "string"},
                                           "background": {"type": "boolean", "description": "return immediately and let it run"}}}},
            {"type": "function", "name": "task_status", "strict": False,
             "description": "Get the status/result of a tracked task by id.",
             "parameters": {"type": "object", "additionalProperties": False, "required": ["task_id"],
                            "properties": {"task_id": {"type": "string"}}}},
        ]

    # ---------------------------------------------------------- prompts
    def system_prompt(self, spec: AgentSpec, user_text: str = "", conversation: dict[str, Any] | None = None) -> str:
        app = self.app
        s = app.settings.current
        info = app.desktop.info
        parts = [PERSONA, RULES, f"YOUR ROLE — {spec.title}: {spec.instructions}"]
        env = [f"Current time: {time.strftime('%A %d %B %Y %H:%M')}",
               f"Host: Linux, desktop session {info.session_type}/{info.desktop or 'unknown'} (automation backend: {info.backend})",
               f"Home directory: {__import__('pathlib').Path.home()}"]
        if s.ai.user_name:
            env.append(f"The user's name: {s.ai.user_name}")
        projects = app.projects.list()
        if projects:
            env.append("Registered projects: " + "; ".join(f"{p['name']} → {p['path']}" for p in projects[:30]))
        bots = app.bots.list()
        if bots:
            env.append("Registered bots: " + ", ".join(b["name"] for b in bots[:30]))
        if app.state.emergency_stop:
            env.append("EMERGENCY STOP IS ACTIVE — do not attempt actions.")
        if not s.security.automation_enabled:
            env.append("Automation is DISABLED by the user: only read-only tools will work.")
        parts.append("ENVIRONMENT:\n" + "\n".join(f"- {e}" for e in env))
        if s.memory.enabled and s.memory.inject_top_k:
            mem = app.memory.context_block(user_text, s.memory.inject_top_k)
            if mem:
                parts.append("RELEVANT MEMORIES (from previous sessions):\n" + mem)
        if conversation and conversation.get("summary"):
            parts.append("EARLIER IN THIS CONVERSATION (summary):\n" + conversation["summary"])
        if s.ai.persona_notes:
            parts.append("USER PREFERENCES FOR YOUR BEHAVIOUR:\n" + s.ai.persona_notes)
        return "\n\n".join(parts)

    # ------------------------------------------------------ conversations
    def ensure_conversation(self, conversation_id: str | None, origin: str, first_text: str) -> dict[str, Any]:
        db = self.app.db
        if conversation_id:
            row = db.query_one("SELECT * FROM conversations WHERE id=?", (conversation_id,))
            if row:
                return row
        cid = conversation_id or uuid.uuid4().hex[:16]
        now = time.time()
        title = first_text.strip().split("\n")[0][:60] or "Conversation"
        db.execute("INSERT INTO conversations(id, title, source, created_at, updated_at) VALUES(?,?,?,?,?)",
                   (cid, title, origin, now, now))
        return db.query_one("SELECT * FROM conversations WHERE id=?", (cid,))  # type: ignore[return-value]

    def save_message(self, conversation_id: str, role: str, content: str, agent: str = "", origin: str = "",
                     meta: dict[str, Any] | None = None) -> int:
        now = time.time()
        cur = self.app.db.execute(
            "INSERT INTO messages(conversation_id, role, content, agent, origin, meta, created_at) VALUES(?,?,?,?,?,?,?)",
            (conversation_id, role, redact(content), agent, origin, meta or {}, now))
        self.app.db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, conversation_id))
        return cur.lastrowid  # type: ignore[return-value]

    def history(self, conversation: dict[str, Any], budget_tokens: int) -> list[dict[str, Any]]:
        rows = self.app.db.query("SELECT id, role, content, meta FROM messages WHERE conversation_id=? AND id>? "
                                 "ORDER BY id DESC LIMIT 80", (conversation["id"], conversation.get("summarized_upto") or 0))
        out: list[dict[str, Any]] = []
        used = 0
        for r in rows:
            content = r["content"] or ""
            if r["role"] == "assistant" and r.get("meta"):
                try:
                    meta = json.loads(r["meta"])
                    acts = meta.get("actions") or []
                    if acts:
                        content += "\n[actions taken: " + "; ".join(acts[:12]) + "]"
                except ValueError:
                    pass
            t = estimate_tokens(content)
            if used + t > budget_tokens and out:
                break
            used += t
            out.append({"role": r["role"] if r["role"] in ("user", "assistant") else "user", "content": content})
        out.reverse()
        return out

    # ------------------------------------------------------------ main
    async def handle_message(self, text: str, *, conversation_id: str | None = None, origin: str = "ui",
                             device_id: str | None = None, device_scopes: set[str] | None = None,
                             images: list[str] | None = None, request_id: str | None = None) -> dict[str, Any]:
        app = self.app
        text = (text or "").strip()
        if not text:
            return {"error": "empty message"}
        conv = self.ensure_conversation(conversation_id, origin, text)
        cid = conv["id"]
        request_id = request_id or uuid.uuid4().hex[:12]
        user_msg_id = self.save_message(cid, "user", text, origin=origin)
        app.bus.publish("chat.user", {"conversation_id": cid, "request_id": request_id, "id": user_msg_id,
                                      "content": redact(text), "origin": origin})
        task = asyncio.current_task()
        if task:
            self.active[request_id] = task
        started = time.time()
        max_risk = Risk.HIGH
        if origin == "remote" and device_scopes is not None and "control" not in device_scopes:
            max_risk = Risk.LOW
        ctx = ToolContext(app=app, agent="jarvis", origin=origin, request_id=request_id, conversation_id=cid,
                          budget=Budget(app.settings.current.ai.max_tool_calls_per_request,
                                        time.time() + app.settings.current.ai.request_time_limit_s),
                          device_id=device_id, device_scopes=device_scopes, agent_max_risk=max_risk)
        reply, actions, mode, usage_note = "", [], "ai", ""
        app.bus.publish("chat.start", {"conversation_id": cid, "request_id": request_id})

        async def emit(delta: str) -> None:
            app.bus.publish("chat.delta", {"conversation_id": cid, "request_id": request_id, "delta": delta})

        try:
            if app.state.emergency_stop and not text.lower().startswith(("resume", "status")):
                reply, mode = ("The emergency stop is active, so I'm not taking any actions. Resume operations from the HUD "
                               "when you're ready."), "blocked"
            else:
                handled = False
                if app.settings.current.ai.fast_path or not app.llm.configured():
                    fp = await self.fallback.try_fast_path(text, ctx)
                    if fp.handled:
                        reply, actions, mode, handled = fp.reply, [self._act_str(a) for a in fp.actions], "fast_path", True
                if not handled and not app.llm.configured():
                    r = await self.fallback.handle(text, ctx)
                    mode = "offline"
                    reply = r.reply if r.handled else offline_help(
                        "My AI brain isn't configured yet (no OpenAI API key), so I'm in offline command mode.")
                    actions = [self._act_str(a) for a in r.actions]
                elif not handled:
                    spec = self.agents["jarvis"]
                    msgs = self.history(conv, app.settings.current.ai.context_token_budget)
                    if not msgs or msgs[-1].get("content") != text:
                        msgs.append({"role": "user", "content": text})
                    if images:
                        msgs[-1]["images"] = images
                    try:
                        res = await run_agent(app, spec, msgs, ctx, instructions=self.system_prompt(spec, text, conv),
                                              tool_names=tool_names_for(spec, app.tools.names(), app.tools),
                                              extra_tools=self.internal_tool_defs(spec, 0), stream_cb=emit)
                        reply = res.text or "Done."
                        actions = [a.short() for a in res.actions]
                        if res.stopped_reason:
                            usage_note = res.stopped_reason
                        app.state.set_status("ai", "ok", f"model {app.llm.model()} responding")
                    except AIUnavailable as exc:
                        app.state.set_status("ai", "degraded" if exc.kind in ("rate_limit", "server", "connection") else "error",
                                             exc.message)
                        r = await self.fallback.handle(text, ctx, reason=f"AI unavailable: {exc.message}")
                        mode = "offline"
                        actions = [self._act_str(a) for a in r.actions]
                        reply = (r.reply + f"\n\n_(Answered in offline mode — {exc.message})_") if r.handled else offline_help(
                            f"I couldn't reach my AI brain: {exc.message}")
        except asyncio.CancelledError:
            reply, mode = "Request cancelled.", "cancelled"
            self.save_message(cid, "assistant", reply, agent="jarvis", origin=origin, meta={"mode": mode, "actions": actions})
            app.bus.publish("chat.done", {"conversation_id": cid, "request_id": request_id, "content": reply, "mode": mode,
                                          "actions": actions})
            raise
        finally:
            self.active.pop(request_id, None)
            if mode != "ai":
                app.agents_state.set("jarvis", "done", f"answered ({mode.replace('_', ' ')})", None, request_id)
        meta = {"mode": mode, "actions": actions, "duration": round(time.time() - started, 2), "request_id": request_id}
        if usage_note:
            meta["note"] = usage_note
        mid = self.save_message(cid, "assistant", reply, agent="jarvis", origin=origin, meta=meta)
        app.bus.publish("chat.done", {"conversation_id": cid, "request_id": request_id, "id": mid, "content": redact(reply),
                                      "mode": mode, "actions": actions})
        if mode == "ai":
            asyncio.create_task(self._post_turn(conv, text, reply))
        if (app.settings.current.ai.speak_responses and origin in ("ui", "local")) and app.settings.current.voice.enabled:
            asyncio.create_task(app.voice.speak(reply))
        return {"conversation_id": cid, "request_id": request_id, "message_id": mid, "reply": reply, "mode": mode,
                "actions": actions}

    @staticmethod
    def _act_str(a: dict[str, Any]) -> str:
        detail = a.get("summary") or a.get("error") or ""
        return f"jarvis:{a['tool']} → {'ok' if a['ok'] else 'failed'}" + (f" ({detail[:120]})" if detail else "")

    async def handle_voice(self, text: str) -> str | None:
        res = await self.handle_message(text, origin="voice", conversation_id=self._voice_conversation())
        return res.get("reply")

    def _voice_conversation(self) -> str:
        row = self.app.db.query_one("SELECT id FROM conversations WHERE source='voice' AND updated_at > ? ORDER BY updated_at DESC LIMIT 1",
                                    (time.time() - 1800,))
        return row["id"] if row else uuid.uuid4().hex[:16]

    def cancel(self, request_id: str) -> bool:
        t = self.active.get(request_id)
        if t and not t.done():
            t.cancel()
            return True
        return False

    def cancel_all(self) -> int:
        n = 0
        for rid in list(self.active):
            if self.cancel(rid):
                n += 1
        return n

    # -------------------------------------------------------- delegation
    async def delegate(self, ctx: ToolContext, agent: str, task: str, context: str = "") -> AgentResult:
        spec = self.agents.get(agent)
        if spec is None or agent in ("jarvis",):
            raise ValueError(f"unknown agent {agent}")
        if not self.enabled(agent):
            raise PermissionError(f"the {spec.title} is disabled in settings")
        if agent in ctx.agent_chain or agent == ctx.agent:
            raise RecursionError(f"delegation loop prevented ({' → '.join(ctx.agent_chain + (ctx.agent, agent))})")
        if ctx.depth + 1 > self.app.settings.current.ai.max_agent_depth:
            raise RecursionError("maximum delegation depth reached")
        if ctx.budget:
            ctx.budget.delegations += 1
            if ctx.budget.delegations > ctx.budget.max_delegations:
                raise RecursionError("delegation budget exhausted for this request")
        child = ctx.child(agent, spec.max_risk)
        msg = f"Task from {ctx.agent}: {task}"
        if context:
            msg += f"\n\nContext:\n{context}"
        msg += "\n\nWhen finished, reply with a concise report of what you did, the verified results and anything unresolved."
        self.app.bus.publish("agent.delegation", {"from": ctx.agent, "to": agent, "task": redact(task)[:300],
                                                  "request_id": ctx.request_id, "task_id": ctx.task_id})
        return await run_agent(self.app, spec, [{"role": "user", "content": msg}], child,
                               instructions=self.system_prompt(spec, task),
                               tool_names=tool_names_for(spec, self.app.tools.names(), self.app.tools),
                               extra_tools=self.internal_tool_defs(spec, child.depth))

    async def _tool_delegate(self, ctx: ToolContext, agent: str, task: str, context: str = "") -> ToolResult:
        try:
            res = await self.delegate(ctx, agent, task, context)
        except (ValueError, PermissionError, RecursionError) as exc:
            return ToolResult.fail(str(exc))
        acts = [a.short() for a in res.actions]
        return ToolResult(not res.stopped_reason == "error", f"{agent} finished ({len(res.actions)} actions)",
                          {"report": res.text, "actions": acts[:40], "stopped": res.stopped_reason or None,
                           "failed_actions": [a for a in acts if "failed" in a][:10]})

    async def _tool_run_task(self, ctx: ToolContext, goal: str, title: str = "", background: bool = False) -> ToolResult:
        t = self.app.tasks.create(goal, title=title or None, origin=ctx.origin, conversation_id=ctx.conversation_id,
                                  parent_ctx=ctx)
        if background:
            return ToolResult(True, f"task {t.id} started in the background", {"task_id": t.id, "status": t.status})
        await self.app.tasks.wait(t.id, timeout=max(30, ctx.budget.deadline - time.time()) if ctx.budget else 900)
        t = self.app.tasks.get(t.id)
        return ToolResult(t.status == "completed", f"task {t.id} {t.status}",
                          {"task_id": t.id, "status": t.status, "report": t.result, "error": t.error,
                           "steps": [{"title": s["title"], "agent": s["agent"], "status": s["status"]} for s in t.steps]})

    async def _tool_task_status(self, ctx: ToolContext, task_id: str) -> ToolResult:
        t = self.app.tasks.get(task_id)
        if not t:
            return ToolResult.fail("task not found")
        return ToolResult(True, f"{t.status}: {t.stage}", t.to_dict())

    # ------------------------------------------------- summary & memory
    async def _post_turn(self, conv: dict[str, Any], user_text: str, reply: str) -> None:
        app = self.app
        try:
            n = app.db.scalar("SELECT COUNT(*) FROM messages WHERE conversation_id=? AND id>?",
                              (conv["id"], conv.get("summarized_upto") or 0))
            if n and n > app.settings.current.ai.summarize_after_messages:
                await self._summarise(conv["id"])
            if app.settings.current.memory.enabled and app.settings.current.memory.auto_extract and _memory_worthy(user_text):
                await self._extract_memories(user_text, reply)
        except AIUnavailable:
            pass
        except Exception:
            log.exception("post-turn processing failed")

    async def _summarise(self, cid: str) -> None:
        app = self.app
        conv = app.db.query_one("SELECT * FROM conversations WHERE id=?", (cid,))
        rows = app.db.query("SELECT id, role, content FROM messages WHERE conversation_id=? AND id>? ORDER BY id",
                            (cid, conv.get("summarized_upto") or 0))
        if len(rows) < 10:
            return
        keep = 8
        old = rows[:-keep]
        transcript = "\n".join(f"{r['role']}: {r['content'][:1500]}" for r in old)
        prompt = (f"Existing summary:\n{conv.get('summary') or '(none)'}\n\nNew conversation turns:\n{transcript}\n\n"
                  "Write an updated, compact summary (max 250 words) preserving facts, decisions, file paths, names, "
                  "unresolved tasks and the user's preferences.")
        comp = await app.llm.complete([{"role": "user", "content": prompt}], model=app.llm.model("fast"),
                                      agent="memory", max_output_tokens=800)
        if comp.text.strip():
            app.db.execute("UPDATE conversations SET summary=?, summarized_upto=? WHERE id=?",
                           (comp.text.strip(), old[-1]["id"], cid))

    async def _extract_memories(self, user_text: str, reply: str) -> None:
        app = self.app
        schema = {"title": "memories", "type": "object", "additionalProperties": False, "required": ["memories"],
                  "properties": {"memories": {"type": "array", "items": {
                      "type": "object", "additionalProperties": False, "required": ["content", "kind", "project"],
                      "properties": {"content": {"type": "string"},
                                     "kind": {"type": "string", "enum": ["fact", "preference", "project", "decision", "command",
                                                                         "error_resolution", "location", "bot"]},
                                     "project": {"type": "string"}}}}}}
        prompt = ("Extract durable facts worth remembering long-term from this exchange (user preferences, project names/"
                  "locations, decisions, how an error was resolved, useful commands). Ignore transient chatter. NEVER include "
                  "secrets, tokens or passwords. Return an empty list if nothing qualifies.\n\n"
                  f"User: {user_text[:2000]}\nAssistant: {reply[:2000]}")
        data = await app.llm.complete_json([{"role": "user", "content": prompt}], schema, model=app.llm.model("fast"),
                                           agent="memory", max_output_tokens=600)
        for m in (data.get("memories") or [])[:5]:
            try:
                app.memory.add(m["content"], kind=m.get("kind", "fact"), project=m.get("project", ""), source="auto", importance=3)
            except Exception:
                continue


def _memory_worthy(text: str) -> bool:
    low = text.lower()
    return any(k in low for k in ("remember", "my ", "i prefer", "i like", "always", "never", "located", "lives in", "is in ",
                                  "project", "bot", "call me", "i use", "default", "from now on"))


AgentName = Literal["desktop", "terminal", "developer", "files", "monitor", "memory", "security", "research", "self_improvement"]
