"""JARVIS Intelligence & Memory – persistent, project-aware memory on top of the existing ``memories`` store.

Adds projects (with their own context), recorded decisions, project to-do items, recall of previous instructions (from the conversation log),
search across everything, a list of unfinished work and ``context_for`` – the relevant memories, project context, decisions and open work that
is retrieved BEFORE new work starts (the agent network calls it for every task). All of it lives in SQLite, so it survives restarts.
"""
from __future__ import annotations

import re
import time

from core.events import bus
from database.db import db
from memory import store

_STOP = set("the a an and or to of in on for is are was be it this that with my me i you your at as by from do does did can could please".split())


class MemError(ValueError):
    pass


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9_\-]{3,}", (text or "").lower()) if w not in _STOP][:12]


def _like(words: list[str], cols: list[str]) -> tuple[str, list[str]]:
    if not words:
        return "0", []
    parts, args = [], []
    for w in words:
        parts.append("(" + " OR ".join(f"lower({c}) LIKE ?" for c in cols) + ")")
        args += [f"%{w}%"] * len(cols)
    return " OR ".join(parts), args


# ------------------------------------------------------------------ projects
def project_create(name: str, description: str = "", context: str = "") -> dict:
    name = (name or "").strip()[:80]
    if not name:
        raise MemError("Give the project a name")
    if db.one("SELECT id FROM projects WHERE lower(name)=lower(?)", (name,)):
        raise MemError(f"A project called '{name}' already exists")
    t = time.time()
    pid = db.insert("projects", name=name, description=description[:2000], context=context[:6000], status="active", created_at=t, updated_at=t)
    bus.publish("memory.changed", {"action": "project", "id": pid})
    return project_get(pid)


def project_update(pid: int, **f) -> dict:
    project_get(pid)
    allowed = {k: str(v)[:6000] for k, v in f.items() if k in ("name", "description", "context", "status") and v is not None}
    if allowed.get("status") and allowed["status"] not in ("active", "paused", "done", "archived"):
        raise MemError("Status must be active, paused, done or archived")
    if allowed:
        db.update("projects", int(pid), **allowed, updated_at=time.time())
    return project_get(pid)


def project_delete(pid: int) -> dict:
    p = project_get(pid)
    for t in ("decisions", "project_items"):
        db.execute(f"DELETE FROM {t} WHERE project_id=?", (int(pid),))
    db.execute("UPDATE memories SET project_id=NULL WHERE project_id=?", (int(pid),))
    db.execute("DELETE FROM projects WHERE id=?", (int(pid),))
    return {"deleted": pid, "name": p["name"]}


def project_list() -> list[dict]:
    rows = db.query("SELECT * FROM projects ORDER BY (status='active') DESC, updated_at DESC")
    for r in rows:
        r["open_items"] = db.one("SELECT COUNT(*) AS n FROM project_items WHERE project_id=? AND status='open'", (r["id"],))["n"]
        r["decisions"] = db.one("SELECT COUNT(*) AS n FROM decisions WHERE project_id=?", (r["id"],))["n"]
        r["memories"] = db.one("SELECT COUNT(*) AS n FROM memories WHERE project_id=?", (r["id"],))["n"]
    return rows


def project_get(pid: int) -> dict:
    p = db.one("SELECT * FROM projects WHERE id=?", (int(pid),))
    if not p:
        raise MemError(f"No project #{pid}")
    p["decisions"] = db.query("SELECT * FROM decisions WHERE project_id=? ORDER BY id DESC", (p["id"],))
    p["items"] = db.query("SELECT * FROM project_items WHERE project_id=? ORDER BY (status='open') DESC, id DESC", (p["id"],))
    p["memories"] = db.query("SELECT * FROM memories WHERE project_id=? ORDER BY updated_at DESC", (p["id"],))
    p["tasks"] = db.query("SELECT id, title, role, status, finished_at FROM agent_tasks WHERE project_id=? ORDER BY id DESC LIMIT 30", (p["id"],))
    return p


def decision_add(project_id: int | None, decision: str, rationale: str = "", source: str = "owner") -> dict:
    decision = (decision or "").strip()
    if not decision:
        raise MemError("Write the decision")
    if project_id:
        project_get(project_id)
    did = db.insert("decisions", project_id=project_id, decision=decision[:1500], rationale=rationale[:3000], source=source, created_at=time.time())
    if project_id:
        db.update("projects", int(project_id), updated_at=time.time())
    return db.one("SELECT * FROM decisions WHERE id=?", (did,))


def decision_delete(did: int) -> dict:
    db.execute("DELETE FROM decisions WHERE id=?", (int(did),))
    return {"deleted": did}


def item_add(project_id: int, title: str) -> dict:
    project_get(project_id)
    if not (title or "").strip():
        raise MemError("Write the to-do item")
    t = time.time()
    iid = db.insert("project_items", project_id=int(project_id), title=title.strip()[:300], status="open", created_at=t, updated_at=t)
    return db.one("SELECT * FROM project_items WHERE id=?", (iid,))


def item_set(iid: int, status: str) -> dict:
    if status not in ("open", "done"):
        raise MemError("Status must be open or done")
    if not db.one("SELECT id FROM project_items WHERE id=?", (int(iid),)):
        raise MemError(f"No item #{iid}")
    db.update("project_items", int(iid), status=status, updated_at=time.time())
    return db.one("SELECT * FROM project_items WHERE id=?", (int(iid),))


def item_delete(iid: int) -> dict:
    db.execute("DELETE FROM project_items WHERE id=?", (int(iid),))
    return {"deleted": iid}


def remember(content: str, kind: str = "note", project_id: int | None = None, source: str = "owner") -> dict:
    if project_id:
        project_get(project_id)
    m = store.add(content, kind=kind, source=source)
    if project_id:
        db.update("memories", m["id"], project_id=int(project_id))
        m = store.get(m["id"])
    return m


# ------------------------------------------------------------------ recall, search, unfinished
def instructions(query: str = "", limit: int = 40) -> list[dict]:
    """Previous instructions the owner gave (their chat messages), newest first."""
    w = _words(query)
    cond, args = _like(w, ["m.content"]) if w else ("1", [])
    return db.query(f"SELECT m.id, m.content, m.created_at, m.source, c.title AS conversation FROM messages m LEFT JOIN conversations c ON c.id=m.conversation_id "
                    f"WHERE m.role='user' AND length(m.content)>3 AND ({cond}) ORDER BY m.id DESC LIMIT ?", (*args, int(limit)))


def search(query: str, limit: int = 20) -> dict:
    w = _words(query)
    if not w:
        return {"query": query, "memories": [], "projects": [], "decisions": [], "tasks": [], "instructions": []}
    c, a = _like(w, ["content", "tags"])
    mem = db.query(f"SELECT * FROM memories WHERE {c} ORDER BY pinned DESC, updated_at DESC LIMIT ?", (*a, limit))
    c, a = _like(w, ["name", "description", "context"])
    proj = db.query(f"SELECT id, name, status, description FROM projects WHERE {c} LIMIT ?", (*a, limit))
    c, a = _like(w, ["decision", "rationale"])
    dec = db.query(f"SELECT d.*, p.name AS project FROM decisions d LEFT JOIN projects p ON p.id=d.project_id WHERE {c} ORDER BY d.id DESC LIMIT ?", (*a, limit))
    c, a = _like(w, ["title", "instruction", "result"])
    tasks = db.query(f"SELECT id, title, role, status, finished_at FROM agent_tasks WHERE {c} ORDER BY id DESC LIMIT ?", (*a, limit))
    return {"query": query, "memories": mem, "projects": proj, "decisions": dec, "tasks": tasks, "instructions": instructions(query, limit)}


def unfinished() -> dict:
    return {"project_items": db.query("SELECT i.*, p.name AS project FROM project_items i JOIN projects p ON p.id=i.project_id WHERE i.status='open' AND p.status='active' ORDER BY i.id DESC"),
            "agent_tasks": db.query("SELECT id, title, role, status, error, created_at FROM agent_tasks WHERE status IN ('queued','running','failed','interrupted') AND kind!='plan' ORDER BY id DESC LIMIT 50"),
            "todos": db.query("SELECT id, title, priority, due_at FROM tasks WHERE status='open' ORDER BY id DESC LIMIT 50"),
            "approvals": db.query("SELECT id, action, agent, created_at FROM approvals WHERE status='pending' ORDER BY id DESC LIMIT 20"),
            "workflow_runs": db.query("SELECT r.id, w.name, r.status, r.started_at FROM workflow_runs r JOIN workflows w ON w.id=r.workflow_id WHERE r.status IN ('running','paused','waiting for approval') ORDER BY r.id DESC LIMIT 20")}


def context_for(text: str, project_id: int | None = None, limit: int = 6) -> str:
    """What JARVIS should know before starting this work: relevant memories, the matching project's context, its decisions and open items, related past tasks."""
    out: list[str] = []
    proj = None
    if project_id:
        proj = db.one("SELECT * FROM projects WHERE id=?", (int(project_id),))
    if not proj:
        low = (text or "").lower()
        for p in db.query("SELECT * FROM projects WHERE status='active'"):
            if p["name"].lower() in low:
                proj = p
                break
    if proj:
        out.append(f"Project '{proj['name']}' ({proj['status']}): {proj['description'] or ''} {proj['context'] or ''}".strip())
        for d in db.query("SELECT decision, rationale FROM decisions WHERE project_id=? ORDER BY id DESC LIMIT 5", (proj["id"],)):
            out.append(f"Decision: {d['decision']}" + (f" (because {d['rationale']})" if d["rationale"] else ""))
        for i in db.query("SELECT title FROM project_items WHERE project_id=? AND status='open' ORDER BY id LIMIT 6", (proj["id"],)):
            out.append(f"Open item: {i['title']}")
        for m in db.query("SELECT content FROM memories WHERE project_id=? ORDER BY updated_at DESC LIMIT 4", (proj["id"],)):
            out.append(f"Project memory: {m['content']}")
    for m in store.relevant_memories(text, limit):
        line = f"Memory: {m['content']}"
        if line not in out:
            out.append(line)
    w = _words(text)
    if w:
        c, a = _like(w, ["title", "instruction"])
        for t in db.query(f"SELECT id, title, status FROM agent_tasks WHERE kind='task' AND ({c}) ORDER BY id DESC LIMIT 3", tuple(a)):
            out.append(f"Earlier task #{t['id']} ({t['status']}): {t['title']}")
    return "\n".join(out)[:4000]
