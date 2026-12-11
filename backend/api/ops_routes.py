"""Operations Centre, AI Agent Network, Intelligence & Memory, Automation Studio workflows and Remote Command System – the REST layer.
All logic lives in core/operations.py, core/agent_network.py, core/intelligence_memory.py, core/workflows.py and core/remote.py."""
from __future__ import annotations

import asyncio
import logging
from functools import wraps

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.api.app import principal
from core import agent_network as an
from core import intelligence_memory as im
from core import operations as ops
from core import remote, workflows as wf
from security.auth import Principal

log = logging.getLogger("jarvis.ops_api")
router = APIRouter()
Auth = Depends(principal)
_ERR = (ops.OpsError, an.AgentNetError, im.MemError, wf.WorkflowError, remote.RemoteError)


def guarded(fn):
    """Domain errors become 400s with the real message; KeyError becomes 404; anything else is logged and becomes a 500 with the real reason."""
    @wraps(fn)
    async def inner(*a, **kw):
        try:
            return await fn(*a, **kw)
        except HTTPException:
            raise
        except _ERR as e:
            raise HTTPException(400, str(e))
        except KeyError as e:
            raise HTTPException(404, str(e).strip("'\""))
        except Exception as e:
            log.exception("%s failed", fn.__name__)
            raise HTTPException(500, f"{type(e).__name__}: {str(e)[:300]}")
    return inner


def blocking(fn, *a):
    return asyncio.to_thread(fn, *a)


# ------------------------------------------------------------------ Operations Centre
class Control(BaseModel):
    kind: str
    ref: str
    action: str


@router.get("/api/ops")
@guarded
async def ops_snapshot(p: Principal = Auth):
    return await blocking(ops.snapshot)


@router.get("/api/ops/history")
@guarded
async def ops_history(limit: int = 100, status: str | None = None, p: Principal = Auth):
    return await blocking(ops.history, min(limit, 500), status)


@router.get("/api/ops/logs/{kind}/{ref}")
@guarded
async def ops_logs(kind: str, ref: str, p: Principal = Auth):
    return await blocking(ops.logs, kind, ref)


@router.post("/api/ops/control")
@guarded
async def ops_control(b: Control, p: Principal = Auth):
    return await blocking(ops.control, b.kind, b.ref, b.action)


# ------------------------------------------------------------------ AI Agent Network
class TaskIn(BaseModel):
    instruction: str = Field(min_length=1, max_length=6000)
    role: str = "main"
    title: str | None = None
    depends_on: list[int] = []
    project_id: int | None = None


class PlanIn(BaseModel):
    goal: str = Field(min_length=3, max_length=2000)
    project_id: int | None = None


class MsgIn(BaseModel):
    to: str
    content: str = Field(min_length=1, max_length=3000)
    from_role: str = "owner"


@router.get("/api/agentnet")
@guarded
async def agentnet_status(p: Principal = Auth):
    return await blocking(an.status)


@router.get("/api/agentnet/tasks")
@guarded
async def agentnet_tasks(status: str | None = None, limit: int = 100, p: Principal = Auth):
    return await blocking(an.list_tasks, status, min(limit, 300))


@router.post("/api/agentnet/tasks")
@guarded
async def agentnet_create(b: TaskIn, p: Principal = Auth):
    return await blocking(lambda: an.create(b.instruction, b.role, b.title, b.depends_on, None, b.project_id, p.username, p.client))


@router.get("/api/agentnet/tasks/{tid}")
@guarded
async def agentnet_task(tid: int, p: Principal = Auth):
    try:
        t = an.get(tid)
    except an.AgentNetError as e:
        raise HTTPException(404, str(e))
    return {**t, "logs": an.logs(tid), "messages": an.messages(50, tid)}


@router.post("/api/agentnet/tasks/{tid}/cancel")
@guarded
async def agentnet_cancel(tid: int, p: Principal = Auth):
    return await blocking(an.cancel, tid)


@router.post("/api/agentnet/tasks/{tid}/retry")
@guarded
async def agentnet_retry(tid: int, p: Principal = Auth):
    return await blocking(an.retry, tid)


@router.post("/api/agentnet/plan")
@guarded
async def agentnet_plan(b: PlanIn, p: Principal = Auth):
    return await blocking(an.plan, b.goal, p.client, b.project_id)


@router.get("/api/agentnet/messages")
@guarded
async def agentnet_messages(limit: int = 100, p: Principal = Auth):
    return await blocking(an.messages, min(limit, 300))


@router.post("/api/agentnet/messages")
@guarded
async def agentnet_message(b: MsgIn, p: Principal = Auth):
    return await blocking(an.post_message, b.from_role, b.to, b.content)


# ------------------------------------------------------------------ Intelligence & Memory
class ProjectIn(BaseModel):
    name: str | None = None
    description: str | None = None
    context: str | None = None
    status: str | None = None


class DecisionIn(BaseModel):
    project_id: int | None = None
    decision: str
    rationale: str = ""


class ItemIn(BaseModel):
    title: str | None = None
    status: str | None = None


class RememberIn(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    kind: str = "note"
    project_id: int | None = None


@router.get("/api/intel/projects")
@guarded
async def intel_projects(p: Principal = Auth):
    return await blocking(im.project_list)


@router.post("/api/intel/projects")
@guarded
async def intel_project_new(b: ProjectIn, p: Principal = Auth):
    return await blocking(im.project_create, b.name or "", b.description or "", b.context or "")


@router.get("/api/intel/projects/{pid}")
@guarded
async def intel_project(pid: int, p: Principal = Auth):
    return await blocking(im.project_get, pid)


@router.patch("/api/intel/projects/{pid}")
@guarded
async def intel_project_edit(pid: int, b: ProjectIn, p: Principal = Auth):
    return await blocking(lambda: im.project_update(pid, **b.model_dump(exclude_none=True)))


@router.delete("/api/intel/projects/{pid}")
@guarded
async def intel_project_del(pid: int, p: Principal = Auth):
    return await blocking(im.project_delete, pid)


@router.post("/api/intel/decisions")
@guarded
async def intel_decision(b: DecisionIn, p: Principal = Auth):
    return await blocking(im.decision_add, b.project_id, b.decision, b.rationale, p.username)


@router.delete("/api/intel/decisions/{did}")
@guarded
async def intel_decision_del(did: int, p: Principal = Auth):
    return await blocking(im.decision_delete, did)


@router.post("/api/intel/projects/{pid}/items")
@guarded
async def intel_item_new(pid: int, b: ItemIn, p: Principal = Auth):
    return await blocking(im.item_add, pid, b.title or "")


@router.patch("/api/intel/items/{iid}")
@guarded
async def intel_item_edit(iid: int, b: ItemIn, p: Principal = Auth):
    return await blocking(im.item_set, iid, b.status or "")


@router.delete("/api/intel/items/{iid}")
@guarded
async def intel_item_del(iid: int, p: Principal = Auth):
    return await blocking(im.item_delete, iid)


@router.post("/api/intel/remember")
@guarded
async def intel_remember(b: RememberIn, p: Principal = Auth):
    return await blocking(im.remember, b.content, b.kind, b.project_id, p.username)


@router.get("/api/intel/search")
@guarded
async def intel_search(q: str, p: Principal = Auth):
    return await blocking(im.search, q)


@router.get("/api/intel/unfinished")
@guarded
async def intel_unfinished(p: Principal = Auth):
    return await blocking(im.unfinished)


@router.get("/api/intel/context")
@guarded
async def intel_context(q: str, project_id: int | None = None, p: Principal = Auth):
    return {"query": q, "context": await blocking(im.context_for, q, project_id)}


@router.get("/api/intel/instructions")
@guarded
async def intel_instructions(q: str = "", limit: int = 40, p: Principal = Auth):
    return await blocking(im.instructions, q, min(limit, 200))


# ------------------------------------------------------------------ Automation Studio workflows
class WorkflowIn(BaseModel):
    name: str
    graph: dict
    trigger: dict | None = None
    description: str = ""


class RunCtl(BaseModel):
    action: str


@router.get("/api/workflows")
@guarded
async def wf_list(p: Principal = Auth):
    return await blocking(wf.list_all)


@router.post("/api/workflows")
@guarded
async def wf_new(b: WorkflowIn, p: Principal = Auth):
    return await blocking(lambda: wf.save(b.name, b.graph, b.trigger, b.description, None, p.client))


@router.put("/api/workflows/{wid}")
@guarded
async def wf_edit(wid: int, b: WorkflowIn, p: Principal = Auth):
    return await blocking(lambda: wf.save(b.name, b.graph, b.trigger, b.description, wid, p.client))


@router.delete("/api/workflows/{wid}")
@guarded
async def wf_del(wid: int, p: Principal = Auth):
    return await blocking(wf.delete, wid)


@router.post("/api/workflows/{wid}/enable")
@guarded
async def wf_enable(wid: int, on: bool = True, p: Principal = Auth):
    return await blocking(wf.set_enabled, wid, on)


@router.post("/api/workflows/{wid}/run")
@guarded
async def wf_run(wid: int, p: Principal = Auth):
    return await blocking(lambda: wf.start(wid, None, "run by hand", p.client))


@router.get("/api/workflows/runs")
@guarded
async def wf_runs(workflow_id: int | None = None, limit: int = 50, p: Principal = Auth):
    return await blocking(wf.runs, workflow_id, min(limit, 200))


@router.get("/api/workflows/runs/{rid}")
@guarded
async def wf_run_get(rid: int, p: Principal = Auth):
    return await blocking(wf.get_run, rid)


@router.post("/api/workflows/runs/{rid}/control")
@guarded
async def wf_run_ctl(rid: int, b: RunCtl, p: Principal = Auth):
    return await blocking(wf.control, rid, b.action)


@router.post("/api/workflows/risks")
@guarded
async def wf_risks(b: WorkflowIn, p: Principal = Auth):
    return await blocking(lambda: wf.risks(wf.validate_graph(b.graph)))


# ------------------------------------------------------------------ Remote Command System
class CommandIn(BaseModel):
    kind: str = "task"
    command: str = Field(min_length=1, max_length=2000)
    device: str | None = None


@router.get("/api/remote/overview")
@guarded
async def remote_overview(p: Principal = Auth):
    t, l = await asyncio.gather(blocking(remote.tailnet), blocking(remote.laptop))
    return {"tailnet": t, "laptop": l, "viewer": {"client": p.client, "is_local": p.is_local}}


@router.get("/api/remote/metrics")
@guarded
async def remote_metrics(p: Principal = Auth):
    return await blocking(remote.metrics)


@router.get("/api/remote/apps")
@guarded
async def remote_apps(p: Principal = Auth):
    return await blocking(remote.apps)


@router.get("/api/remote/commands")
@guarded
async def remote_commands(limit: int = 50, p: Principal = Auth):
    return await blocking(remote.recent, min(limit, 200))


@router.post("/api/remote/commands")
@guarded
async def remote_send(b: CommandIn, p: Principal = Auth):
    return await blocking(remote.submit, b.kind, b.command, p.client, p.username, b.device)


@router.get("/api/remote/commands/{cid}")
@guarded
async def remote_command(cid: int, p: Principal = Auth):
    return await blocking(remote.get, cid)


@router.post("/api/remote/commands/{cid}/cancel")
@guarded
async def remote_cancel(cid: int, p: Principal = Auth):
    return await blocking(remote.cancel, cid)
