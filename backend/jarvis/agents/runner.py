"""The agent loop: LLM ↔ tools until the agent produces a final answer."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from jarvis.agents.definitions import AgentSpec
from jarvis.ai.provider import AIUnavailable
from jarvis.ai.tools import ToolContext, ToolResult
from jarvis.security.command_policy import Risk

if TYPE_CHECKING:  # pragma: no cover
    from jarvis.app_context import AppContext

log = logging.getLogger("jarvis.agent")


@dataclass
class ActionRecord:
    tool: str
    ok: bool
    summary: str
    error: str = ""
    verified: bool | None = None
    agent: str = ""

    def short(self) -> str:
        status = "ok" if self.ok else "failed"
        detail = self.summary or self.error
        return f"{self.agent}:{self.tool} → {status}" + (f" ({detail[:120]})" if detail else "")


@dataclass
class AgentResult:
    text: str
    actions: list[ActionRecord] = field(default_factory=list)
    steps: int = 0
    stopped_reason: str = ""

    @property
    def any_failed(self) -> bool:
        return any(not a.ok for a in self.actions)


async def run_agent(app: "AppContext", spec: AgentSpec, messages: list[dict[str, Any]], ctx: ToolContext, *,
                    instructions: str, tool_names: list[str], extra_tools: list[dict[str, Any]] | None = None,
                    stream_cb: Callable[[str], Awaitable[None] | None] | None = None,
                    max_steps: int | None = None) -> AgentResult:
    settings = app.settings.current
    toggles = settings.agents.agents.get(spec.name)
    max_steps = max_steps or (toggles.max_steps if toggles and toggles.max_steps else None) or min(spec.max_steps, settings.ai.max_agent_steps * 2)
    model = (toggles.model if toggles and toggles.model else None) or app.llm.model(spec.model_kind)
    tools = app.tools.openai_tools(tool_names) + list(extra_tools or [])
    hosted: list[str] = []
    if spec.web_search and settings.ai.web_search and settings.ai.api_mode == "responses" and settings.ai.provider == "openai":
        hosted.append("web_search")
    convo = list(messages)
    result = AgentResult(text="")
    app.agents_state.set(spec.name, "thinking", "working", ctx.task_id, ctx.request_id)
    try:
        for step in range(max_steps):
            result.steps = step + 1
            if app.state.emergency_stop:
                result.stopped_reason = "emergency stop"
                result.text = "Stopped: the emergency stop is active."
                break
            text_parts: list[str] = []
            calls = []
            async for ev in app.llm.stream(convo, tools=tools or None, model=model, instructions=instructions,
                                           hosted_tools=hosted or None, agent=spec.name, conversation_id=ctx.conversation_id):
                if ev.type == "text":
                    text_parts.append(ev.text)
                    if stream_cb:
                        r = stream_cb(ev.text)
                        if asyncio.iscoroutine(r):
                            await r
                elif ev.type == "tool_call" and ev.tool_call:
                    calls.append(ev.tool_call)
                elif ev.type == "tool_call_start" and ev.tool_call:
                    app.agents_state.set(spec.name, "thinking", f"preparing {ev.tool_call.name}", ctx.task_id, ctx.request_id)
            text = "".join(text_parts)
            if not calls:
                result.text = text.strip()
                break
            convo.append({"role": "assistant", "content": text,
                          "tool_calls": [{"id": c.id, "name": c.name, "arguments": c.arguments} for c in calls]})
            if text.strip() and stream_cb:
                r = stream_cb("\n\n")
                if asyncio.iscoroutine(r):
                    await r
            outputs = await _execute_calls(app, calls, ctx, extra_tools or [], result)
            for c, out in zip(calls, outputs):
                convo.append({"role": "tool", "tool_call_id": c.id, "name": c.name, "content": out})
            app.agents_state.set(spec.name, "thinking", "analysing results", ctx.task_id, ctx.request_id)
        else:
            result.stopped_reason = "step limit"
            convo.append({"role": "user", "content": "You have reached the step limit for this request. Without calling any "
                                                     "more tools, summarise exactly what was done (with verified results) and "
                                                     "what remains."})
            comp_parts = []
            async for ev in app.llm.stream(convo, tools=None, model=model, instructions=instructions, agent=spec.name,
                                           conversation_id=ctx.conversation_id):
                if ev.type == "text":
                    comp_parts.append(ev.text)
                    if stream_cb:
                        r = stream_cb(ev.text)
                        if asyncio.iscoroutine(r):
                            await r
            result.text = "".join(comp_parts).strip()
        app.agents_state.set(spec.name, "done", result.text[:120] or "finished", ctx.task_id, ctx.request_id)
        return result
    except asyncio.CancelledError:
        app.agents_state.set(spec.name, "idle", "cancelled", ctx.task_id, ctx.request_id)
        raise
    except AIUnavailable:
        app.agents_state.set(spec.name, "error", "AI unavailable", ctx.task_id, ctx.request_id)
        raise
    except Exception as exc:
        log.exception("agent %s crashed", spec.name)
        app.agents_state.set(spec.name, "error", str(exc)[:120], ctx.task_id, ctx.request_id)
        result.text = f"The {spec.title} encountered an internal error: {exc}"
        result.stopped_reason = "error"
        return result


async def _execute_calls(app: "AppContext", calls, ctx: ToolContext, extra_tools: list[dict[str, Any]],
                         result: AgentResult) -> list[str]:
    """Run tool calls. Independent read-only calls run in parallel; anything that acts runs sequentially."""
    extra_names = {t["name"] for t in extra_tools}

    def is_parallel_safe(name: str) -> bool:
        spec = app.tools.get(name)
        return bool(spec and not spec.mutates and spec.risk == Risk.LOW and spec.risk_fn is None and name not in extra_names)

    async def run_one(call) -> str:
        if call.name in extra_names:
            handler = app.orchestrator.internal_tools.get(call.name)
            try:
                args = json.loads(call.arguments or "{}")
            except ValueError as exc:
                res = ToolResult.fail(f"invalid JSON arguments: {exc}")
            else:
                try:
                    res = await handler(ctx, **args) if handler else ToolResult.fail(f"unknown tool {call.name}")
                except TypeError as exc:
                    res = ToolResult.fail(f"invalid arguments for {call.name}: {exc}")
        else:
            res = await app.tools.execute(call.name, call.arguments, ctx)
        result.actions.append(ActionRecord(call.name, res.ok, res.summary, res.error, res.verified, ctx.agent))
        return res.to_model_text()

    if len(calls) > 1 and all(is_parallel_safe(c.name) for c in calls):
        return list(await asyncio.gather(*(run_one(c) for c in calls)))
    outs = []
    for c in calls:
        outs.append(await run_one(c))
    return outs


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def now_iso() -> str:
    return time.strftime("%Y-%m-%d %H:%M")
