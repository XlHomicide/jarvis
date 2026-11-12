"""Tool registry — the single gateway through which every action is executed.

Tools are plain async functions decorated with ``@tool``. The registry
derives a JSON schema from the signature, validates arguments, classifies
risk (statically or per-call), asks the PermissionManager, runs the tool with
a timeout, publishes live activity and records an audit trail.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from pydantic import BaseModel, ValidationError, create_model

from jarvis.security.command_policy import Risk
from jarvis.security.permissions import ActionRequest
from jarvis.security.secrets import redact, redact_obj

if TYPE_CHECKING:  # pragma: no cover
    from jarvis.app_context import AppContext

log = logging.getLogger("jarvis.tools")

MAX_RESULT_CHARS = 14000


@dataclass
class ToolResult:
    ok: bool
    summary: str = ""
    data: Any = None
    error: str = ""
    verified: bool | None = None

    def to_model_text(self, limit: int = MAX_RESULT_CHARS) -> str:
        payload: dict[str, Any] = {"ok": self.ok}
        if self.summary:
            payload["summary"] = self.summary
        if self.error:
            payload["error"] = self.error
        if self.verified is not None:
            payload["verified"] = self.verified
        if self.data is not None:
            payload["data"] = self.data
        text = json.dumps(redact_obj(payload), default=str, ensure_ascii=False)
        if len(text) > limit:
            text = text[: limit - 200] + f'… [truncated {len(text) - limit + 200} chars]"}}'
        return text

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "summary": self.summary, "data": redact_obj(self.data), "error": redact(self.error),
                "verified": self.verified}

    @classmethod
    def fail(cls, error: str, data: Any = None) -> "ToolResult":
        return cls(ok=False, error=error, data=data)


@dataclass
class Budget:
    """Shared limits for one user request across all agents (loop prevention)."""

    max_tool_calls: int
    deadline: float
    max_delegations: int = 12
    tool_calls: int = 0
    delegations: int = 0
    recent_calls: list[str] = field(default_factory=list)

    def charge(self, signature: str) -> str | None:
        if time.time() > self.deadline:
            return "time limit for this request reached"
        self.tool_calls += 1
        if self.tool_calls > self.max_tool_calls:
            return f"tool-call budget exhausted ({self.max_tool_calls})"
        self.recent_calls.append(signature)
        if self.recent_calls[-4:].count(signature) >= 4:
            return "the same action was repeated 4 times without progress; stopping to avoid a loop"
        return None


@dataclass
class ToolContext:
    app: "AppContext"
    agent: str = "jarvis"
    origin: str = "local"
    task_id: str | None = None
    request_id: str | None = None
    conversation_id: str | None = None
    depth: int = 0
    agent_chain: tuple[str, ...] = ()
    budget: Budget | None = None
    device_id: str | None = None
    device_scopes: set[str] | None = None
    agent_max_risk: Risk = Risk.HIGH
    cwd: str | None = None

    def child(self, agent: str, max_risk: Risk) -> "ToolContext":
        return ToolContext(app=self.app, agent=agent, origin=self.origin, task_id=self.task_id,
                           request_id=self.request_id, conversation_id=self.conversation_id, depth=self.depth + 1,
                           agent_chain=self.agent_chain + (self.agent,), budget=self.budget,
                           device_id=self.device_id, device_scopes=self.device_scopes,
                           agent_max_risk=min(max_risk, self.agent_max_risk), cwd=self.cwd)


RiskFn = Callable[["ToolContext", dict[str, Any]], "RiskAssessment | Awaitable[RiskAssessment]"]


@dataclass
class RiskAssessment:
    risk: Risk
    reasons: list[str] = field(default_factory=list)
    summary: str = ""


@dataclass
class ToolSpec:
    name: str
    description: str
    func: Callable[..., Awaitable[ToolResult]]
    category: str
    risk: Risk = Risk.LOW
    risk_fn: RiskFn | None = None
    mutates: bool = False
    timeout: float = 120.0
    params_model: type[BaseModel] | None = None
    param_docs: dict[str, str] = field(default_factory=dict)
    plugin: str | None = None
    summary_fn: Callable[[dict[str, Any]], str] | None = None

    def json_schema(self) -> dict[str, Any]:
        if self.params_model is None:
            return {"type": "object", "properties": {}, "additionalProperties": False}
        schema = self.params_model.model_json_schema()
        schema.pop("title", None)
        props = schema.get("properties", {})
        for pname, prop in props.items():
            prop.pop("title", None)
            if pname in self.param_docs:
                prop["description"] = self.param_docs[pname]
            # collapse Optional[...] anyOf null into the base type for readability
            if "anyOf" in prop and len(prop["anyOf"]) == 2 and {"type": "null"} in prop["anyOf"]:
                base = next(x for x in prop["anyOf"] if x != {"type": "null"})
                del prop["anyOf"]
                prop.update(base)
                prop.pop("title", None)
        schema["additionalProperties"] = False
        schema.setdefault("properties", {})
        return schema

    def openai_tool(self) -> dict[str, Any]:
        return {"type": "function", "name": self.name, "description": self.description,
                "parameters": self.json_schema(), "strict": False}


_DECORATED: list[ToolSpec] = []


def tool(name: str, description: str, category: str, risk: Risk = Risk.LOW, *, mutates: bool | None = None,
         risk_fn: RiskFn | None = None, timeout: float = 120.0, params: dict[str, str] | None = None,
         summary: Callable[[dict[str, Any]], str] | None = None):
    """Decorator registering an async function as a tool.

    The first parameter must be ``ctx: ToolContext``; remaining parameters
    become the tool's JSON-schema arguments.
    """

    def wrap(func):
        spec = build_spec(func, name=name, description=description, category=category, risk=risk,
                          mutates=mutates if mutates is not None else risk > Risk.LOW, risk_fn=risk_fn,
                          timeout=timeout, params=params or {}, summary=summary)
        _DECORATED.append(spec)
        func.tool_spec = spec
        return func

    return wrap


def build_spec(func, *, name: str, description: str, category: str, risk: Risk, mutates: bool,
               risk_fn: RiskFn | None, timeout: float, params: dict[str, str],
               summary: Callable[[dict[str, Any]], str] | None = None, plugin: str | None = None) -> ToolSpec:
    sig = inspect.signature(func)
    fields: dict[str, Any] = {}
    hints = {}
    try:
        hints = inspect.get_annotations(func, eval_str=True)
    except Exception:
        hints = getattr(func, "__annotations__", {})
    for i, (pname, p) in enumerate(sig.parameters.items()):
        if i == 0:
            continue  # ctx
        ann = hints.get(pname, Any)
        default = ... if p.default is inspect.Parameter.empty else p.default
        fields[pname] = (ann, default)
    model = create_model(f"{name}_args", **fields) if fields else None  # type: ignore[call-overload]
    return ToolSpec(name=name, description=description, func=func, category=category, risk=risk,
                    risk_fn=risk_fn, mutates=mutates, timeout=timeout, params_model=model, param_docs=params,
                    plugin=plugin, summary_fn=summary)


def decorated_tools() -> list[ToolSpec]:
    return list(_DECORATED)


class ToolRegistry:
    def __init__(self, app: "AppContext"):
        self.app = app
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._tools and self._tools[spec.name].plugin != spec.plugin:
            raise ValueError(f"tool name conflict: {spec.name}")
        self._tools[spec.name] = spec

    def unregister(self, name: str) -> None:
        self._tools.pop(name, None)

    def unregister_plugin(self, plugin: str) -> None:
        for n in [n for n, s in self._tools.items() if s.plugin == plugin]:
            del self._tools[n]

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def list(self, category: str | None = None) -> list[ToolSpec]:
        return [s for s in self._tools.values() if category is None or s.category == category]

    def describe(self) -> list[dict[str, Any]]:
        return [{"name": s.name, "description": s.description, "category": s.category, "risk": s.risk.label,
                 "dynamic_risk": s.risk_fn is not None, "mutates": s.mutates, "plugin": s.plugin,
                 "parameters": s.json_schema()} for s in sorted(self._tools.values(), key=lambda x: (x.category, x.name))]

    def openai_tools(self, names: list[str]) -> list[dict[str, Any]]:
        return [self._tools[n].openai_tool() for n in names if n in self._tools]

    async def assess(self, spec: ToolSpec, ctx: ToolContext, args: dict[str, Any]) -> RiskAssessment:
        if spec.risk_fn is None:
            return RiskAssessment(spec.risk, [], spec.summary_fn(args) if spec.summary_fn else "")
        res = spec.risk_fn(ctx, args)
        if inspect.isawaitable(res):
            res = await res
        if res.risk < spec.risk:
            res.risk = spec.risk
        if not res.summary and spec.summary_fn:
            res.summary = spec.summary_fn(args)
        return res

    async def execute(self, name: str, raw_args: dict[str, Any] | str | None, ctx: ToolContext) -> ToolResult:
        spec = self._tools.get(name)
        if spec is None:
            return ToolResult.fail(f"Unknown tool '{name}'. Available tools are listed in your instructions.")
        if isinstance(raw_args, str):
            try:
                raw_args = json.loads(raw_args) if raw_args.strip() else {}
            except ValueError as exc:
                return ToolResult.fail(f"Arguments were not valid JSON: {exc}")
        args = dict(raw_args or {})
        if spec.params_model is not None:
            try:
                validated = spec.params_model.model_validate(args)
                args = validated.model_dump()
            except ValidationError as exc:
                errs = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:6])
                return ToolResult.fail(f"Invalid arguments for {name}: {errs}")
        if ctx.budget is not None:
            why = ctx.budget.charge(f"{name}:{json.dumps(args, sort_keys=True, default=str)[:500]}")
            if why:
                return ToolResult.fail(f"Stopped: {why}.")
        try:
            assessment = await self.assess(spec, ctx, args)
        except Exception as exc:
            log.exception("risk assessment failed for %s", name)
            return ToolResult.fail(f"Could not assess the safety of this action: {exc}")

        call_id = uuid.uuid4().hex[:10]
        bus = self.app.bus
        summary = assessment.summary or f"{name}"
        event_base = {"call_id": call_id, "tool": name, "agent": ctx.agent, "task_id": ctx.task_id,
                      "request_id": ctx.request_id, "risk": assessment.risk.label, "summary": redact(summary)}
        bus.publish("tool.start", {**event_base, "args": redact_obj(args)})

        req = ActionRequest(tool=name, args=args, risk=assessment.risk, reasons=assessment.reasons, summary=summary,
                            agent=ctx.agent, task_id=ctx.task_id, request_id=ctx.request_id, origin=ctx.origin,
                            mutates=spec.mutates or assessment.risk > Risk.LOW, agent_max_risk=ctx.agent_max_risk,
                            device_id=ctx.device_id)
        if ctx.agent and ctx.agent != "user":
            self.app.agents_state.set(ctx.agent, "waiting_approval" if assessment.risk > Risk.LOW else "acting",
                                      summary, ctx.task_id)
        decision = await self.app.permissions.check(req)
        if not decision.allowed:
            result = ToolResult.fail(f"Permission denied: {decision.reason}")
            bus.publish("tool.end", {**event_base, "ok": False, "error": result.error, "denied": True, "duration": 0})
            return result
        if ctx.agent and ctx.agent != "user":
            self.app.agents_state.set(ctx.agent, "acting", summary, ctx.task_id)

        started = time.time()
        try:
            result = await asyncio.wait_for(spec.func(ctx, **args), timeout=spec.timeout)
            if not isinstance(result, ToolResult):
                result = ToolResult(ok=True, data=result)
        except asyncio.TimeoutError:
            result = ToolResult.fail(f"{name} timed out after {spec.timeout:.0f}s")
        except asyncio.CancelledError:
            bus.publish("tool.end", {**event_base, "ok": False, "error": "cancelled", "duration": time.time() - started})
            raise
        except PermissionError as exc:
            result = ToolResult.fail(f"Operating-system permission denied: {exc}")
        except Exception as exc:
            log.exception("tool %s failed", name)
            result = ToolResult.fail(f"{type(exc).__name__}: {exc}")
        duration = time.time() - started
        if spec.mutates or assessment.risk > Risk.LOW:
            self.app.audit.record("tool.execute", actor=ctx.agent, origin=ctx.origin, target=name,
                                  risk=assessment.risk.label, outcome="ok" if result.ok else "failed",
                                  detail={"args": args, "summary": result.summary, "error": result.error,
                                          "approved_by": decision.approved_by, "duration": round(duration, 3)})
        bus.publish("tool.end", {**event_base, "ok": result.ok, "summary": redact(result.summary)[:500],
                                 "error": redact(result.error)[:500], "verified": result.verified,
                                 "duration": round(duration, 3)})
        return result
