"""JARVIS intelligence engine – OpenAI is the only AI provider.

* Conversations are persisted (shared by desktop, web, phone calls).
* The model sees every agent's tools via OpenAI function calling and the
  orchestrator executes them under the permission policy.
* Relevant long-term memories and user preferences are injected as context.
* Token usage is recorded for the API usage monitor.
"""
from __future__ import annotations

import json
import logging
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


# ---------------------------------------------------------------- provider (OpenAI primary, Ollama optional)
LOCAL_TOOL_BUDGET = 24
_ollama_cache: tuple[str, OpenAI] | None = None


def provider() -> str:
    from backend.services import kv
    return kv.get("ai_provider", "openai")


def _ollama() -> tuple[OpenAI, str]:
    """Ollama's OpenAI-compatible endpoint, when the Ollama module is enabled and operational."""
    global _ollama_cache
    from modules import manager
    ok, why = manager.available("ollama")
    if not ok:
        raise AINotConfigured(why)
    url = manager.get("ollama").url() + "/v1"
    if _ollama_cache is None or _ollama_cache[0] != url:
        _ollama_cache = (url, OpenAI(base_url=url, api_key="ollama", timeout=600, max_retries=0))
    return _ollama_cache[1], manager.get("ollama").cfg("model")


def chat_backend() -> tuple[OpenAI, str, str]:
    """Client, model and provider name for conversations. Development/evolution always use OpenAI (client())."""
    if provider() == "ollama":
        c, m = _ollama()
        return c, m, "ollama"
    return client(), model(), "openai"


def select_tools(tools: list[dict], text: str, budget: int = LOCAL_TOOL_BUDGET) -> list[dict]:
    """Small local models cannot handle 150 tool schemas: keep the most relevant ones for this request."""
    words = {w for w in re.findall(r"[a-z0-9]{3,}", text.lower())}
    core = {"remember", "get_time", "system_status", "web_search"}

    def score(t):
        f = t["function"]
        hay = (f["name"].replace("_", " ") + " " + f["description"]).lower()
        return (5 if f["name"] in core else 0) + sum(3 if w in f["name"] else 1 for w in words if w in hay)
    ranked = sorted(tools, key=score, reverse=True)
    return [t for t in ranked[:budget] if score(t) > 0] or ranked[:8]


def record_usage(usage: Any, model_name: str, purpose: str, provider_name: str = "openai") -> None:
    if not usage:
        return
    pt = getattr(usage, "prompt_tokens", None) or getattr(usage, "input_tokens", 0) or 0
    ct = getattr(usage, "completion_tokens", None) or getattr(usage, "output_tokens", 0) or 0
    db.insert("api_usage", provider=provider_name, model=model_name, prompt_tokens=pt, completion_tokens=ct,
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
def capability_status() -> str:
    """What actually works right now, from real checks (cached module health, configured keys) – so the AI never
    claims a capability or action that is not there. Never triggers new (slow) health checks itself."""
    from core import config as _cfg
    lines = []
    try:
        from voice import fish_audio
        from modules import manager
        k = manager._health.get("kokoro") or {}
        lines.append(f"- Spoken voice (Kokoro): {'working' if k.get('operational') else ('NOT working: ' + str(k['status'])) if k else 'status not checked yet'}")
        lines.append(f"- Speech recognition (Fish Audio): {'key configured' if fish_audio.configured() else 'not configured'}"
                     f"{'; OpenAI transcription fallback configured' if _cfg.get('openai_api_key') else ''}")
    except Exception:
        pass
    tw = all(_cfg.get(x) for x in ("twilio_account_sid", "twilio_auth_token", "twilio_from_number"))
    pub = bool(_cfg.settings.public_base_url)
    if not pub:
        try:
            from backend.services import kv as _kv
            pub = bool(_kv.get("public_url", ""))
        except Exception:
            pass
    lines.append(f"- Phone calls (Twilio): {'configured' if tw and pub else 'NOT available (' + ('no Twilio credentials' if not tw else 'no public URL for the Kokoro voice') + ')'}")
    lines.append(f"- Email (IMAP): {'configured' if _cfg.get('imap_host') and _cfg.get('imap_user') else 'not configured'}")
    try:
        from modules import manager
        for mid, m in list(manager.modules.items()):
            if mid == "kokoro":
                continue
            h = manager._health.get(mid) or {}
            if not m.enabled:
                state = "disabled"
            elif h.get("operational"):
                state = "working"
            elif not h:
                state = "enabled, status not checked yet (do not claim it works)"
            else:
                state = f"enabled but NOT working ({h.get('status')})"
            lines.append(f"- {m.name} (integrated into JARVIS as a module): {state}")
    except Exception:
        pass
    return "\n".join(lines)


def system_prompt(user_text: str = "") -> str:
    from backend.services import kv
    from memory.store import relevant_memories
    s = kv.all_settings()
    name = s.get("user_name") or "sir"
    mems = relevant_memories(user_text, limit=15)
    mem_text = "\n".join(f"- [{m['kind']}] {m['content']}" for m in mems) or "- (none yet)"
    try:
        from modules import manager
        learned = manager.get("mem0").prompt_context(user_text)
    except Exception:
        learned = ""
    if learned:
        mem_text += "\n\nLearned memories (Mem0, relevant to this request):\n" + learned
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

Honesty (strict):
- Only say you did, changed, fixed, installed or sent something when a tool result in this conversation shows it succeeded. If you have not called a tool, say what you *would* do or ask – never describe it as done.
- A tool result with pending_approval means NOT done yet; ok:false means it failed – report the error, never success.
- Only claim capabilities listed as working below. For anything disabled, not configured or not working, say so and point to JARVIS → Modules or Settings. Do not invent setup steps, accounts or features JARVIS does not have.
- Before proposing a code fix, read the code and confirm the cause; if you are not sure, say it is a hypothesis.
- Approvals: ordinary approvals work from any signed-in device (desktop or iPhone). Root/sensitive actions can only be approved on the desktop app, by design – this cannot be changed from chat.
- Where things are approved: tool actions that say pending_approval → the Approvals panel. Evolution proposals (create_proposal) → the Evolution page, Proposals list, Approve/Postpone/Reject buttons – NOT the Approvals panel. The owner saying "I approve" in chat does not approve anything; never call implement_proposal until a tool result shows the proposal's status is approved.
- If the owner cannot find something you pointed to, re-check your own directions first; do not invent a "sync or permission issue" without evidence from a tool result.
- Before proposing to add a feature, check the capability status below: if it is already integrated, say so instead.

Current capability status (live checks):
{capability_status()}

Long-term memory (relevant entries):
{mem_text}
"""


# ---------------------------------------------------------------- main loop
def chat(text: str, principal: Principal, conversation_id: int | None = None, source: str | None = None,
         voice: bool = False, speech=None) -> dict:
    """``speech``: an optional voice.streaming.SpeechStream – the reply is spoken sentence by sentence as it streams."""
    source = source or principal.client
    cid = conversation_id or latest_conversation(source)
    store_message(cid, "user", text, source)
    bus.publish("chat.thinking", {"conversation_id": cid, "state": "start"})
    actions: list[dict] = []
    if speech is not None:
        speech.cid = cid
    try:
        reply = _run_loop(cid, text, principal, source, actions, voice, speech)
    except AINotConfigured as exc:
        reply = f"I can't think without my AI connection ({provider()}): {exc}"
    except Exception as exc:  # surface API errors to the user honestly
        logging.getLogger("jarvis.engine").exception("chat failed")   # full traceback in the log, not just the message
        reply = f"I hit an error talking to {'Ollama' if provider() == 'ollama' else 'OpenAI'}: {type(exc).__name__}: {exc}"
    else:
        try:
            from modules import manager
            manager.get("mem0").capture(text, reply)
        except Exception:
            pass
    finally:
        bus.publish("chat.thinking", {"conversation_id": cid, "state": "end"})
    if speech is not None:
        if not speech.fed:                 # non-streamed reply (error text, tool limit, local model): speak it whole
            speech.feed(reply)
        speech.finish()
    msg = store_message(cid, "assistant", reply, "jarvis")
    _maybe_title(cid, text)
    return {"conversation_id": cid, "reply": reply, "message": msg, "actions": actions}


def _stream_round(c, m, prov, messages, tools, cid, speech):
    """One streamed completion: publishes text deltas (chat.delta) and feeds speech as the words arrive.
    Returns (content, tool_calls as plain dicts)."""
    stream = c.chat.completions.create(model=m, messages=messages, tools=tools, tool_choice="auto", stream=True,
                                       stream_options={"include_usage": True})
    parts: list[str] = []
    calls: dict[int, dict] = {}
    for chunk in stream:
        if getattr(chunk, "usage", None):
            record_usage(chunk.usage, m, "chat", prov)
        if not chunk.choices:
            continue
        d = chunk.choices[0].delta
        for tc in (d.tool_calls or []):
            slot = calls.setdefault(tc.index, {"id": None, "name": "", "arguments": ""})
            if tc.id:
                slot["id"] = tc.id
            if tc.function and tc.function.name:
                slot["name"] += tc.function.name
            if tc.function and tc.function.arguments:
                slot["arguments"] += tc.function.arguments
        if d.content:
            parts.append(d.content)
            if not calls:                  # text of a tool-calling round is not the answer: not shown or spoken
                bus.publish("chat.delta", {"conversation_id": cid, "text": d.content})
                if speech is not None:
                    speech.feed(d.content)
    if calls:
        bus.publish("chat.delta", {"conversation_id": cid, "reset": True})
        if speech is not None:
            speech.reset()
    return "".join(parts), [calls[i] for i in sorted(calls)]


def _run_loop(cid: int, text: str, principal: Principal, source: str, actions: list, voice: bool,
              speech=None) -> str:
    c, m, prov = chat_backend()
    sys = system_prompt(text)
    if voice:
        sys += "\nThis reply will be spoken aloud: keep it short, natural, no markdown or lists."
    tools = registry.schemas()
    if prov == "ollama":
        tools = select_tools(tools, text)
        sys += "\nYou are running on a local model via Ollama. Only call a tool when it is clearly needed."
    streaming = prov == "openai"           # Ollama: one request per round (its streamed tool calls are unreliable)
    for _ in range(MAX_TOOL_ROUNDS):
        messages = [{"role": "system", "content": sys}, *history(cid)]
        if streaming:
            content, tcs = _stream_round(c, m, prov, messages, tools, cid, speech)
        else:
            resp = c.chat.completions.create(model=m, messages=messages, tools=tools, tool_choice="auto")
            record_usage(resp.usage, m, "chat", prov)
            choice = resp.choices[0].message
            content = choice.content or ""
            tcs = [{"id": tc.id, "name": tc.function.name, "arguments": tc.function.arguments}
                   for tc in (choice.tool_calls or [])]
        if not tcs:
            return content.strip() or "Done."
        calls = [{"id": tc["id"], "type": "function", "function": {"name": tc["name"], "arguments": tc["arguments"]}}
                 for tc in tcs]
        store_message(cid, "assistant", content or None, "jarvis", tool_calls=calls, broadcast=False)
        for tc in tcs:
            try:
                args = json.loads(tc["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}
            _t = registry.tools.get(tc["name"])
            _a = registry.agents.get(_t.agent) if _t else None
            bus.publish("chat.tool", {"conversation_id": cid, "tool": tc["name"], "args": args,
                                      "agent": _t.agent if _t else None, "agent_name": _a.name if _a else None})
            result = registry.execute(tc["name"], args, principal, cid, tc["id"])
            actions.append({"tool": tc["name"], "args": args, "ok": result.get("ok"),
                            "pending_approval": result.get("pending_approval", False),
                            "approval_id": result.get("approval_id")})
            store_message(cid, "tool", _truncate(json.dumps(result, default=str)), "jarvis",
                          tool_call_id=tc["id"], name=tc["name"], broadcast=False)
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
