"""JARVIS intelligence engine – OpenAI is the only AI provider.

* Conversations are persisted (shared by desktop, web, phone calls).
* The model sees every agent's tools via OpenAI function calling and the
  orchestrator executes them under the permission policy.
* Relevant long-term memories and user preferences are injected as context.
* Token usage is recorded for the API usage monitor.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime
from typing import Any

from openai import OpenAI

from core import config
from core.events import bus
from core.orchestration.registry import registry
from database.db import db, now
from security.auth import Principal

MAX_TOOL_ROUNDS = 8
HISTORY_LIMIT = 40

_client_cache: tuple[str, OpenAI] | None = None


class AINotConfigured(RuntimeError):
    pass


def client() -> OpenAI:
    global _client_cache
    key = config.get("openai_api_key")
    if not key:
        raise AINotConfigured("OpenAI API key is not configured. Add it in Settings → API keys.")
    if _client_cache is None or _client_cache[0] != key:
        _client_cache = (key, OpenAI(api_key=key, timeout=90, max_retries=2))
    return _client_cache[1]


def model() -> str:
    return config.get("openai_model") or "gpt-4.1-mini"


def record_usage(usage: Any, model_name: str, purpose: str) -> None:
    if not usage:
        return
    pt = getattr(usage, "prompt_tokens", None) or getattr(usage, "input_tokens", 0) or 0
    ct = getattr(usage, "completion_tokens", None) or getattr(usage, "output_tokens", 0) or 0
    db.insert("api_usage", provider="openai", model=model_name, prompt_tokens=pt, completion_tokens=ct,
              purpose=purpose, created_at=now())


# ---------------------------------------------------------------- conversations
def new_conversation(source: str, title: str | None = None) -> int:
    cid = db.insert("conversations", title=title or "New conversation", created_at=now(), updated_at=now(),
                    source=source)
    bus.publish("conversation.created", {"id": cid, "title": title, "source": source})
    return cid


def latest_conversation(source: str | None = None) -> int:
    row = db.one("SELECT id FROM conversations ORDER BY updated_at DESC LIMIT 1")
    return row["id"] if row else new_conversation(source or "desktop", "Main")


def store_message(cid: int, role: str, content: str | None, source: str, tool_calls: Any = None,
                  tool_call_id: str | None = None, name: str | None = None, broadcast: bool = True) -> dict:
    mid = db.insert("messages", conversation_id=cid, role=role, content=content,
                    tool_calls=json.dumps(tool_calls) if tool_calls else None, tool_call_id=tool_call_id,
                    name=name, source=source, created_at=now())
    db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now(), cid))
    msg = {"id": mid, "conversation_id": cid, "role": role, "content": content, "source": source,
           "name": name, "created_at": now()}
    if broadcast and role in ("user", "assistant") and content:
        bus.publish("chat.message", msg)
    return msg


def history(cid: int, limit: int = HISTORY_LIMIT) -> list[dict]:
    rows = db.query("SELECT * FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT ?", (cid, limit))
    rows.reverse()
    while rows and rows[0]["role"] != "user":  # never start mid tool-exchange
        rows.pop(0)
    out: list[dict] = []
    for r in rows:
        m: dict[str, Any] = {"role": r["role"], "content": r["content"] or ""}
        if r["role"] == "assistant" and r["tool_calls"]:
            m["tool_calls"] = json.loads(r["tool_calls"])
            if not m["content"]:
                m["content"] = None
        if r["role"] == "tool":
            m["tool_call_id"] = r["tool_call_id"]
        out.append(m)
    # drop tool messages whose assistant call fell outside the window
    valid_ids = {tc["id"] for m in out if m.get("tool_calls") for tc in m["tool_calls"]}
    return [m for m in out if m["role"] != "tool" or m.get("tool_call_id") in valid_ids]


# ---------------------------------------------------------------- prompt
def system_prompt(user_text: str = "") -> str:
    from backend.services import kv
    from memory.store import relevant_memories
    s = kv.all_settings()
    name = s.get("user_name") or "sir"
    mems = relevant_memories(user_text, limit=15)
    mem_text = "\n".join(f"- [{m['kind']}] {m['content']}" for m in mems) or "- (none yet)"
    return f"""You are {s.get('assistant_name', 'JARVIS')}, a personal AI assistant running on the owner's Kali Linux computer.
You are one unified system: the desktop app, the web/iPhone app, phone calls and the background core all share you, your memory and your tools.
Current local time: {datetime.now().strftime('%A %d %B %Y, %H:%M')}. Owner: {name}. Location: {s.get('location_name')}.

Behaviour:
- Be concise, capable and calm, with understated wit. Address the owner as "{name}" occasionally.
- Use tools to act on the computer and to fetch real information. Never invent data (weather, prices, files, results). If a tool fails or something is not configured, say so plainly.
- Choose the right agent tool for each request; chain several tools when needed.
- Always call the appropriate tool when the owner asks for an action. Never refuse or ask for approval yourself: the permission system decides. If a tool result contains pending_approval, tell the owner briefly what is waiting (request number) and that they can approve it in the Approvals panel on any device. Do not call it again.
- If a tool result says refused, explain that JARVIS will not perform that action and why.
- Never attempt financial transactions. The market agent is read-only.
- Prefer reversible operations (recycle bin) over permanent deletion.
- When the owner states a lasting preference, instruction or fact about themselves or their projects, save it with the remember tool.

Long-term memory (relevant entries):
{mem_text}
"""


# ---------------------------------------------------------------- main loop
def chat(text: str, principal: Principal, conversation_id: int | None = None, source: str | None = None,
         voice: bool = False) -> dict:
    source = source or principal.client
    cid = conversation_id or latest_conversation(source)
    store_message(cid, "user", text, source)
    bus.publish("chat.thinking", {"conversation_id": cid, "state": "start"})
    actions: list[dict] = []
    try:
        reply = _run_loop(cid, text, principal, source, actions, voice)
    except AINotConfigured as exc:
        reply = f"I can't think without my OpenAI connection: {exc}"
    except Exception as exc:  # surface API errors to the user honestly
        reply = f"I hit an error talking to OpenAI: {type(exc).__name__}: {exc}"
    finally:
        bus.publish("chat.thinking", {"conversation_id": cid, "state": "end"})
    msg = store_message(cid, "assistant", reply, "jarvis")
    _maybe_title(cid, text)
    return {"conversation_id": cid, "reply": reply, "message": msg, "actions": actions}


def _run_loop(cid: int, text: str, principal: Principal, source: str, actions: list, voice: bool) -> str:
    c = client()
    m = model()
    sys = system_prompt(text)
    if voice:
        sys += "\nThis reply will be spoken aloud: keep it short, natural, no markdown or lists."
    tools = registry.schemas()
    for _ in range(MAX_TOOL_ROUNDS):
        messages = [{"role": "system", "content": sys}, *history(cid)]
        resp = c.chat.completions.create(model=m, messages=messages, tools=tools, tool_choice="auto")
        record_usage(resp.usage, m, "chat")
        choice = resp.choices[0].message
        if not choice.tool_calls:
            return (choice.content or "").strip() or "Done."
        calls = [{"id": tc.id, "type": "function",
                  "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                 for tc in choice.tool_calls]
        store_message(cid, "assistant", choice.content, "jarvis", tool_calls=calls, broadcast=False)
        for tc in choice.tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            bus.publish("chat.tool", {"conversation_id": cid, "tool": tc.function.name, "args": args})
            result = registry.execute(tc.function.name, args, principal, cid, tc.id)
            actions.append({"tool": tc.function.name, "args": args, "ok": result.get("ok"),
                            "pending_approval": result.get("pending_approval", False),
                            "approval_id": result.get("approval_id")})
            store_message(cid, "tool", _truncate(json.dumps(result, default=str)), "jarvis",
                          tool_call_id=tc.id, name=tc.function.name, broadcast=False)
    return "I've reached my tool-use limit for this request; here is where things stand. Ask me to continue if needed."


def _truncate(s: str, n: int = 12000) -> str:
    return s if len(s) <= n else s[:n] + f"… [truncated {len(s) - n} chars]"


def _maybe_title(cid: int, text: str) -> None:
    row = db.one("SELECT title FROM conversations WHERE id=?", (cid,))
    if row and row["title"] in ("New conversation", None):
        title = re.sub(r"\s+", " ", text).strip()[:60]
        db.execute("UPDATE conversations SET title=? WHERE id=?", (title, cid))


def post_approval_result(approval: dict, approved: bool, result: dict) -> None:
    """Report the outcome of an approval back into the originating conversation."""
    cid = approval["conversation_id"]
    if not approved:
        text = f"Request #{approval['id']} ({approval['action']}) was declined. I haven't done it."
    elif result.get("ok"):
        body = result.get("result")
        summary = body if isinstance(body, str) else json.dumps(body, default=str)
        text = f"Approved and done: {approval['action']} (#{approval['id']}).\n\n{_truncate(summary, 1500)}"
    else:
        text = f"Approved, but {approval['action']} failed: {result.get('error')}"
    store_message(cid, "assistant", text, "jarvis")


def complete(prompt: str, purpose: str, system: str | None = None, max_tokens: int = 1200) -> str:
    """One-shot completion used by briefings, summaries and the developer agent."""
    c = client()
    m = model()
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    resp = c.chat.completions.create(model=m, messages=msgs, max_completion_tokens=max_tokens)
    record_usage(resp.usage, m, purpose)
    return (resp.choices[0].message.content or "").strip()


def usage_summary(days: int = 30) -> dict:
    since = time.time() - days * 86400
    rows = db.query(
        "SELECT model, purpose, COUNT(*) AS calls, SUM(prompt_tokens) AS prompt, SUM(completion_tokens) AS completion "
        "FROM api_usage WHERE created_at>? GROUP BY model, purpose ORDER BY calls DESC", (since,))
    daily = db.query(
        "SELECT date(created_at, 'unixepoch', 'localtime') AS day, SUM(prompt_tokens) AS prompt, "
        "SUM(completion_tokens) AS completion, COUNT(*) AS calls FROM api_usage WHERE created_at>? "
        "GROUP BY day ORDER BY day", (since,))
    return {"by_model": rows, "daily": daily}
