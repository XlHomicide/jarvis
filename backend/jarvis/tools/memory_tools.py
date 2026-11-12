"""Memory tools."""

from __future__ import annotations

from typing import Literal

from jarvis.ai.tools import ToolContext, ToolResult, tool
from jarvis.security.command_policy import Risk
from jarvis.services.memory import KINDS, SecretRefused

Kind = Literal["fact", "preference", "project", "decision", "command", "error_resolution", "location", "bot", "task",
               "episodic", "note"]


@tool("remember", "Store a durable memory (preferences, project facts/locations, decisions, useful commands, error resolutions). "
      "Never store passwords, tokens or API keys.", "memory", Risk.LOW, mutates=True)
async def remember(ctx: ToolContext, content: str, kind: Kind = "fact", project: str = "", tags: list[str] | None = None,
                   importance: int = 3, pinned: bool = False) -> ToolResult:
    try:
        m = ctx.app.memory.add(content, kind=kind, project=project, tags=tags or [], importance=importance,
                               source=f"agent:{ctx.agent}", pinned=pinned)
    except SecretRefused as exc:
        return ToolResult.fail(str(exc))
    except ValueError as exc:
        return ToolResult.fail(str(exc))
    ctx.app.bus.publish("memory.changed", {"id": m["id"]})
    return ToolResult(True, ("Updated existing memory" if m.get("deduplicated") else "Remembered") + f" (#{m['id']})", m, verified=True)


@tool("recall", "Search long-term memory.", "memory")
async def recall(ctx: ToolContext, query: str, project: str = "", kind: str = "", limit: int = 8) -> ToolResult:
    rows = ctx.app.memory.search(query, limit=min(limit, 30), project=project, kind=kind if kind in KINDS else "")
    return ToolResult(True, f"{len(rows)} memory match(es)",
                      [{k: r[k] for k in ("id", "kind", "content", "project", "tags", "importance", "updated_at")} for r in rows])


@tool("list_memories", "List memories, optionally filtered by kind or project.", "memory")
async def list_memories(ctx: ToolContext, kind: str = "", project: str = "", limit: int = 50) -> ToolResult:
    rows = ctx.app.memory.list(kind=kind, project=project, limit=min(limit, 200))
    return ToolResult(True, f"{len(rows)} memories", rows)


@tool("update_memory", "Edit an existing memory.", "memory", Risk.LOW, mutates=True)
async def update_memory(ctx: ToolContext, memory_id: int, content: str | None = None, kind: str | None = None,
                        project: str | None = None, importance: int | None = None, pinned: bool | None = None) -> ToolResult:
    try:
        m = ctx.app.memory.update(memory_id, content=content, kind=kind, project=project, importance=importance, pinned=pinned)
    except (KeyError, ValueError) as exc:
        return ToolResult.fail(str(exc))
    ctx.app.bus.publish("memory.changed", {"id": memory_id})
    return ToolResult(True, f"memory #{memory_id} updated", m, verified=True)


@tool("forget", "Delete a memory by id.", "memory", Risk.MEDIUM, summary=lambda a: f"delete memory #{a.get('memory_id')}")
async def forget(ctx: ToolContext, memory_id: int) -> ToolResult:
    ok = ctx.app.memory.delete(memory_id)
    ctx.app.bus.publish("memory.changed", {"id": memory_id})
    return ToolResult(ok, f"memory #{memory_id} deleted" if ok else "", error="" if ok else "not found", verified=ok)


@tool("memory_stats", "Counts of stored memories by kind and project.", "memory")
async def memory_stats(ctx: ToolContext) -> ToolResult:
    return ToolResult(True, data=ctx.app.memory.stats())
