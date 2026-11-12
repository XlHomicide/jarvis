"""Autonomous task engine.

Pipeline: receive → plan (Planning Agent, structured JSON) → validate plan →
execute steps by dependency order (independent steps in parallel, bounded) →
retry a failed step once with the error as feedback (self-correction) →
synthesise a consolidated, evidence-based report → persist and publish every
state change for the live task monitor. Supports cancellation and
de-duplication of identical running tasks.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from jarvis.ai.provider import AIUnavailable
from jarvis.ai.tools import Budget, ToolContext
from jarvis.security.command_policy import Risk

if TYPE_CHECKING:  # pragma: no cover
    from jarvis.app_context import AppContext

log = logging.getLogger("jarvis.tasks")

PLAN_SCHEMA: dict[str, Any] = {
    "title": "plan", "type": "object", "additionalProperties": False, "required": ["title", "steps"],
    "properties": {
        "title": {"type": "string"},
        "steps": {"type": "array", "minItems": 1, "maxItems": 8, "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "title", "agent", "instructions", "depends_on"],
            "properties": {"id": {"type": "string"}, "title": {"type": "string"},
                           "agent": {"type": "string", "enum": ["desktop", "terminal", "developer", "files", "monitor", "memory",
                                                                "security", "research", "self_improvement"]},
                           "instructions": {"type": "string"},
                           "depends_on": {"type": "array", "items": {"type": "string"}}}}}}}


@dataclass
class Task:
    id: str
    title: str
    goal: str
    origin: str = "local"
    conversation_id: str | None = None
    status: str = "queued"  # queued | planning | running | validating | completed | failed | cancelled
    stage: str = "queued"
    steps: list[dict[str, Any]] = field(default_factory=list)
    active_agent: str = ""
    result: str = ""
    error: str = ""
    created: float = field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None
    dedupe_key: str = ""
    handle: asyncio.Task | None = None
    parent_request: str | None = None
    device_scopes: set[str] | None = None
    max_risk: Risk = Risk.HIGH

    def to_dict(self) -> dict[str, Any]:
        done = sum(1 for s in self.steps if s["status"] == "completed")
        return {"id": self.id, "title": self.title, "goal": self.goal, "origin": self.origin, "status": self.status,
                "stage": self.stage, "steps": self.steps, "active_agent": self.active_agent, "result": self.result,
                "error": self.error, "created": self.created, "started": self.started, "finished": self.finished,
                "elapsed": round((self.finished or time.time()) - (self.started or self.created), 1),
                "progress": round(done / len(self.steps), 2) if self.steps else 0.0,
                "completed_steps": done, "total_steps": len(self.steps), "conversation_id": self.conversation_id}


class TaskEngine:
    def __init__(self, app: "AppContext"):
        self.app = app
        self.tasks: dict[str, Task] = {}
        self._sem: asyncio.Semaphore | None = None
        self._load_history()

    def _load_history(self) -> None:
        # mark tasks that were running when JARVIS stopped
        self.app.db.execute("UPDATE tasks SET status='failed', error='interrupted by shutdown', finished_at=? "
                            "WHERE status IN ('queued','planning','running','validating')", (time.time(),))

    def _persist(self, t: Task) -> None:
        self.app.db.execute(
            "INSERT INTO tasks(id, title, description, status, stage, origin, conversation_id, steps, active_agent, result, "
            "error, dedupe_key, created_at, started_at, finished_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET status=excluded.status, stage=excluded.stage, steps=excluded.steps, "
            "active_agent=excluded.active_agent, result=excluded.result, error=excluded.error, "
            "started_at=excluded.started_at, finished_at=excluded.finished_at, title=excluded.title",
            (t.id, t.title, t.goal, t.status, t.stage, t.origin, t.conversation_id, json.dumps(t.steps, default=str),
             t.active_agent, t.result, t.error, t.dedupe_key, t.created, t.started, t.finished))

    def _update(self, t: Task, **fields: Any) -> None:
        for k, v in fields.items():
            setattr(t, k, v)
        self._persist(t)
        self.app.bus.publish("task.update", t.to_dict())

    @staticmethod
    def _key(goal: str) -> str:
        norm = re.sub(r"\W+", " ", goal.lower()).strip()
        return hashlib.sha1(norm.encode()).hexdigest()[:16]

    # ------------------------------------------------------------- public
    def create(self, goal: str, title: str | None = None, origin: str = "local", conversation_id: str | None = None,
               steps: list[dict[str, Any]] | None = None, parent_ctx: ToolContext | None = None) -> Task:
        key = self._key(goal)
        for t in self.tasks.values():
            if t.dedupe_key == key and t.status in ("queued", "planning", "running", "validating"):
                return t  # identical task already running
        t = Task(id=uuid.uuid4().hex[:10], title=(title or goal.strip().split("\n")[0])[:80], goal=goal, origin=origin,
                 conversation_id=conversation_id, dedupe_key=key,
                 parent_request=parent_ctx.request_id if parent_ctx else None,
                 device_scopes=parent_ctx.device_scopes if parent_ctx else None,
                 max_risk=parent_ctx.agent_max_risk if parent_ctx else Risk.HIGH)
        if steps:
            t.steps = [self._norm_step(s, i) for i, s in enumerate(steps)]
        self.tasks[t.id] = t
        self._persist(t)
        self.app.bus.publish("task.update", t.to_dict())
        t.handle = asyncio.create_task(self._run(t), name=f"task-{t.id}")
        if len(self.tasks) > 200:
            for old in sorted(self.tasks.values(), key=lambda x: x.created)[:50]:
                if old.status in ("completed", "failed", "cancelled"):
                    self.tasks.pop(old.id, None)
        return t

    def get(self, task_id: str) -> Task | None:
        t = self.tasks.get(task_id)
        if t:
            return t
        row = self.app.db.query_one("SELECT * FROM tasks WHERE id=?", (task_id,))
        if not row:
            return None
        return Task(id=row["id"], title=row["title"], goal=row["description"] or "", origin=row["origin"] or "",
                    conversation_id=row["conversation_id"], status=row["status"], stage=row["stage"] or "",
                    steps=json.loads(row["steps"] or "[]"), active_agent=row["active_agent"] or "", result=row["result"] or "",
                    error=row["error"] or "", created=row["created_at"], started=row["started_at"], finished=row["finished_at"])

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.app.db.query("SELECT id FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,))
        out = []
        for r in rows:
            t = self.get(r["id"])
            if t:
                out.append(t.to_dict())
        return out

    async def wait(self, task_id: str, timeout: float = 900) -> Task | None:
        t = self.tasks.get(task_id)
        if t and t.handle:
            try:
                await asyncio.wait_for(asyncio.shield(t.handle), timeout=timeout)
            except asyncio.TimeoutError:
                pass
        return self.get(task_id)

    async def cancel(self, task_id: str, reason: str = "cancelled by user") -> bool:
        t = self.tasks.get(task_id)
        if not t or t.status in ("completed", "failed", "cancelled"):
            return False
        if t.handle and not t.handle.done():
            t.handle.cancel()
        await self.app.terminal.cancel_task(task_id)
        self._update(t, status="cancelled", stage="cancelled", error=reason, finished=time.time(), active_agent="")
        return True

    async def cancel_all(self, reason: str = "cancelled") -> int:
        n = 0
        for tid in list(self.tasks):
            if await self.cancel(tid, reason):
                n += 1
        return n

    # ------------------------------------------------------------ running
    @staticmethod
    def _norm_step(s: dict[str, Any], i: int) -> dict[str, Any]:
        return {"id": str(s.get("id") or f"s{i + 1}"), "title": str(s.get("title") or f"Step {i + 1}")[:120],
                "agent": s.get("agent", "terminal"), "instructions": s.get("instructions") or s.get("title", ""),
                "depends_on": [str(d) for d in s.get("depends_on", [])], "status": "pending", "result": "",
                "error": "", "started": None, "finished": None, "attempts": 0, "actions": []}

    async def plan(self, t: Task) -> list[dict[str, Any]]:
        orch = self.app.orchestrator
        planner = orch.agents["planner"]
        agents = "\n".join(f"- {a['name']}: {a['description']}" for a in orch.describe_agents()
                           if a["name"] not in ("jarvis", "planner") and a["enabled"])
        context = []
        projects = self.app.projects.list()
        if projects:
            context.append("Registered projects: " + "; ".join(f"{p['name']} ({p['path']})" for p in projects))
        bots = self.app.bots.list()
        if bots:
            context.append("Registered bots: " + ", ".join(b["name"] for b in bots))
        mem = self.app.memory.context_block(t.goal, 5)
        if mem:
            context.append("Relevant memories:\n" + mem)
        prompt = (f"Goal: {t.goal}\n\nAvailable agents:\n{agents}\n\n" + "\n".join(context) +
                  "\n\nCreate a plan of 1–8 concrete steps. Each step is executed by ONE agent with self-contained "
                  "instructions (include names/paths). Use depends_on (step ids) only when a step needs another step's results; "
                  "independent steps run in parallel. Do not include a final 'write the report' step — synthesis is automatic.")
        data = await self.app.llm.complete_json(
            [{"role": "user", "content": prompt}], PLAN_SCHEMA, model=self.app.llm.model(planner.model_kind),
            instructions="You are the JARVIS planning agent. Output only the JSON plan.", agent="planner",
            max_output_tokens=2000)
        steps = [self._norm_step(s, i) for i, s in enumerate(data.get("steps", [])[:8])]
        ids = {s["id"] for s in steps}
        for s in steps:
            if s["agent"] not in orch.agents or s["agent"] in ("jarvis", "planner"):
                s["agent"] = "terminal"
            s["depends_on"] = [d for d in s["depends_on"] if d in ids and d != s["id"]]
        # break cycles: keep only dependencies on earlier steps
        order = {s["id"]: i for i, s in enumerate(steps)}
        for s in steps:
            s["depends_on"] = [d for d in s["depends_on"] if order[d] < order[s["id"]]]
        if data.get("title"):
            t.title = str(data["title"])[:80]
        if not steps:
            raise ValueError("the planner returned no steps")
        return steps

    async def _run(self, t: Task) -> None:
        app = self.app
        self._update(t, started=time.time())
        try:
            if not t.steps:
                if not app.llm.configured():
                    raise AIUnavailable("not_configured", "Planning complex tasks needs the OpenAI API to be configured.")
                self._update(t, status="planning", stage="planning", active_agent="planner")
                app.agents_state.set("planner", "thinking", f"planning: {t.title}", t.id)
                steps = await self.plan(t)
                app.agents_state.set("planner", "done", f"{len(steps)} steps", t.id)
                self._update(t, steps=steps)
            self._update(t, status="running", stage="executing", active_agent="")
            await self._execute(t)
            self._update(t, status="validating", stage="synthesising report", active_agent="jarvis")
            report = await self._synthesise(t)
            failed = [s for s in t.steps if s["status"] == "failed"]
            status = "completed" if not failed else ("failed" if len(failed) == len(t.steps) else "completed")
            self._update(t, status=status, stage="done", result=report, finished=time.time(), active_agent="",
                         error="; ".join(f"{s['title']}: {s['error']}" for s in failed)[:2000])
            app.notifications.notify(f"Task {'completed' if not failed else 'finished with issues'}", t.title,
                                     level="success" if not failed else "warning", category="tasks")
        except asyncio.CancelledError:
            if t.status not in ("cancelled",):
                self._update(t, status="cancelled", stage="cancelled", finished=time.time(), active_agent="")
            raise
        except AIUnavailable as exc:
            self._update(t, status="failed", stage="failed", error=exc.message, finished=time.time(), active_agent="")
        except Exception as exc:
            log.exception("task %s failed", t.id)
            self._update(t, status="failed", stage="failed", error=f"{type(exc).__name__}: {exc}", finished=time.time(),
                         active_agent="")
            app.notifications.notify("Task failed", f"{t.title}: {exc}", level="error", category="tasks")

    async def _execute(self, t: Task) -> None:
        limit = self.app.settings.current.agents.max_parallel_steps
        sem = asyncio.Semaphore(limit)
        pending = {s["id"]: s for s in t.steps}
        running: dict[str, asyncio.Task] = {}

        async def run_step(s: dict[str, Any]) -> None:
            async with sem:
                await self._run_step(t, s)

        while pending or running:
            for sid, s in list(pending.items()):
                deps = [next((x for x in t.steps if x["id"] == d), None) for d in s["depends_on"]]
                if any(d and d["status"] in ("failed", "skipped") for d in deps):
                    s["status"] = "skipped"
                    s["error"] = "skipped because a prerequisite step failed"
                    pending.pop(sid)
                    self._update(t)
                    continue
                if all(d and d["status"] == "completed" for d in deps):
                    pending.pop(sid)
                    running[sid] = asyncio.create_task(run_step(s))
            if not running:
                if pending:  # unresolvable dependencies
                    for s in pending.values():
                        s["status"] = "skipped"
                        s["error"] = "unresolvable dependency"
                    pending.clear()
                break
            done, _ = await asyncio.wait(running.values(), return_when=asyncio.FIRST_COMPLETED)
            for sid in [k for k, v in running.items() if v in done]:
                exc = running.pop(sid).exception()
                if exc and not isinstance(exc, asyncio.CancelledError):
                    log.error("step %s crashed: %s", sid, exc)

    async def _run_step(self, t: Task, s: dict[str, Any]) -> None:
        orch = self.app.orchestrator
        s["status"] = "running"
        s["started"] = time.time()
        self._update(t, active_agent=s["agent"], stage=f"{s['title']}")
        dep_context = "\n\n".join(f"Result of '{d['title']}':\n{d['result'][:3000]}" for d in t.steps if d["id"] in s["depends_on"])
        ctx = ToolContext(app=self.app, agent="jarvis", origin=t.origin, task_id=t.id, request_id=t.parent_request or t.id,
                          conversation_id=t.conversation_id, depth=0,
                          budget=Budget(self.app.settings.current.ai.max_tool_calls_per_request,
                                        time.time() + self.app.settings.current.ai.request_time_limit_s),
                          device_scopes=t.device_scopes, agent_max_risk=t.max_risk)
        instructions = f"Overall goal: {t.goal}\n\nYour step: {s['instructions']}"
        last_err = ""
        for attempt in range(2):
            s["attempts"] = attempt + 1
            extra = dep_context
            if last_err:
                extra += f"\n\nA previous attempt at this step failed: {last_err}\nDiagnose why and try a different approach."
            try:
                res = await orch.delegate(ctx, s["agent"], instructions, extra)
            except (RecursionError, PermissionError, ValueError) as exc:
                last_err = str(exc)
                break
            s["actions"] = [a.short() for a in res.actions][-30:]
            failed_actions = [a for a in res.actions if not a.ok]
            if res.stopped_reason == "error" or (res.actions and len(failed_actions) == len(res.actions)):
                last_err = res.text[:600] or "all actions failed"
                continue
            s["status"] = "completed"
            s["result"] = res.text
            s["finished"] = time.time()
            self._update(t)
            return
        s["status"] = "failed"
        s["error"] = last_err[:600]
        s["finished"] = time.time()
        self._update(t)

    async def _synthesise(self, t: Task) -> str:
        lines = []
        for s in t.steps:
            lines.append(f"## {s['title']} [{s['agent']}] — {s['status']}\n{(s['result'] or s['error'])[:4000]}\n"
                         f"Actions: {'; '.join(s.get('actions', [])[-15:])}")
        evidence = "\n\n".join(lines)
        if not self.app.llm.configured():
            return evidence
        prompt = (f"Goal: {t.goal}\n\nStep reports from the specialist agents:\n\n{evidence}\n\n"
                  "Write the final consolidated report for the user in Markdown: a one-paragraph summary first, then findings "
                  "grouped sensibly (use a table where it helps), then recommended next actions. Use ONLY facts present in the "
                  "step reports; clearly mark anything that failed or is unverified.")
        try:
            comp = await self.app.llm.complete([{"role": "user", "content": prompt}], agent="jarvis",
                                               instructions="You are JARVIS writing a precise, factual task report.",
                                               max_output_tokens=3000)
            return comp.text.strip() or evidence
        except AIUnavailable:
            return evidence
