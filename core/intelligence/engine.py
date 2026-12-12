"""JARVIS intelligence engine. The AI model is chosen per conversation from several providers
(core/intelligence/providers.py: OpenAI by default, Anthropic Claude, Google Gemini, local Ollama, any
OpenAI-compatible server); the conversation, tools, memory and permissions are the same whichever model answers.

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


# ---------------------------------------------------------------- provider selection (see providers.py)
LOCAL_TOOL_BUDGET = 24


def provider(conversation_id: int | None = None) -> str:
    from core.intelligence import providers
    return providers.selection(conversation_id)[0]


def active_model(conversation_id: int | None = None) -> str:
    """'provider:model' answering this conversation (or new conversations); 'auto' when Auto picks per request."""
    from core.intelligence import providers
    try:
        pid, m = providers.selection(conversation_id)
    except providers.ProviderError:
        return "auto"
    return "auto" if pid == "auto" else f"{pid}:{m}"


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


MAX_CLOUD_TOOLS = 128      # OpenAI (and OpenAI-compatible APIs) reject more than 128 tools in one request


def cap_tools(tools: list[dict], text: str, limit: int = MAX_CLOUD_TOOLS) -> list[dict]:
    """Keep at most ``limit`` tools: the most relevant to ``text`` (ties keep registry order), returned in registry
    order so the tool list – part of the cached prompt prefix – changes as little as possible between requests."""
    if len(tools) <= limit:
        return tools
    keep = {id(t) for t in select_tools(tools, text, budget=limit)}
    if len(keep) < limit:                                   # fill with the rest, in registry order
        for t in tools:
            if len(keep) >= limit:
                break
            keep.add(id(t))
    return [t for t in tools if id(t) in keep]


def record_usage(usage: Any, model_name: str, purpose: str, provider_name: str = "openai") -> None:
    if not usage:
        return
    pt = getattr(usage, "prompt_tokens", None) or getattr(usage, "input_tokens", 0) or 0
    ct = getattr(usage, "completion_tokens", None) or getattr(usage, "output_tokens", 0) or 0
    details = getattr(usage, "prompt_tokens_details", None)
    cached = (getattr(details, "cached_tokens", 0) if details else 0) or getattr(usage, "cache_read_input_tokens", 0) or 0
    if provider_name == "anthropic":     # Claude reports cached / newly cached input separately from input_tokens
        pt += cached + (getattr(usage, "cache_creation_input_tokens", 0) or 0)
    from core import ai_usage as _au
    tag = _au.usage_tag.get()
    db.insert("api_usage", provider=provider_name, model=model_name, prompt_tokens=pt, completion_tokens=ct,
              purpose=f"{tag}|{purpose}" if tag else purpose, created_at=now(), cached_tokens=int(cached))
    try:
        from core import ai_usage
        ai_usage._month_cache[0] = 0.0       # next hard-limit check recomputes this month's spend
        ai_usage.check_budget()          # warns at 80 % / 100 % of the owner's monthly AI budget (never blocks)
    except Exception:
        pass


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
                  tool_call_id: str | None = None, name: str | None = None, broadcast: bool = True,
                  model: str | None = None, route: str | None = None) -> dict:
    mid = db.insert("messages", conversation_id=cid, role=role, content=content,
                    tool_calls=json.dumps(tool_calls) if tool_calls else None, tool_call_id=tool_call_id,
                    name=name, source=source, created_at=now(), model=model, route=route)
    db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now(), cid))
    msg = {"id": mid, "conversation_id": cid, "role": role, "content": content, "source": source,
           "name": name, "created_at": now(), "model": model, "route": route}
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
    out = [m for m in out if m["role"] != "tool" or m.get("tool_call_id") in valid_ids]
    # repair the reverse case: an assistant tool_calls message whose response(s) were never stored
    # (e.g. a restart/crash interrupted tool execution) – OpenAI rejects such a request outright.
    answered_ids = {m["tool_call_id"] for m in out if m["role"] == "tool"}
    repaired: list[dict] = []
    for m in out:
        repaired.append(m)
        for tc in m.get("tool_calls") or ():
            if tc["id"] not in answered_ids:
                repaired.append({"role": "tool", "tool_call_id": tc["id"],
                                  "content": json.dumps({"ok": False, "error": "interrupted – no result was recorded"})})
    return repaired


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


_MEM0_TIMEOUT_S = 0.2
_mem0_pool = None


def _mem0_executor():
    global _mem0_pool
    if _mem0_pool is None:
        from concurrent.futures import ThreadPoolExecutor
        _mem0_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="mem0ctx")
    return _mem0_pool


def _mem0_context_bounded(user_text: str) -> str:
    """Mem0's embedding + on-disk vector search has no timeout of its own; never let it stall the
    first token – if it isn't back within the deadline, skip it for this message (the orphaned
    call finishes on its own and its result is simply discarded)."""
    from concurrent.futures import TimeoutError as FutureTimeout
    from modules import manager
    fut = _mem0_executor().submit(manager.get("mem0").prompt_context, user_text)
    try:
        return fut.result(timeout=_MEM0_TIMEOUT_S)
    except FutureTimeout:
        from core import perf
        perf.record("mem0_context_timeout", ms=round(_MEM0_TIMEOUT_S * 1000, 1))
        return ""


def system_prompt(user_text: str = "") -> str:
    from backend.services import kv
    from memory.store import relevant_memories
    s = kv.all_settings()
    name = s.get("user_name") or "sir"
    mems = relevant_memories(user_text, limit=15)
    mem_text = "\n".join(f"- [{m['kind']}] {m['content']}" for m in mems) or "- (none yet)"
    learned = ""
    try:
        from modules import manager
        learned = _mem0_context_bounded(user_text)
    except Exception:
        learned = ""
    if learned:
        mem_text += "\n\nLearned memories (Mem0, relevant to this request):\n" + learned
    return f"""You are {s.get('assistant_name', 'JARVIS')}, a personal AI assistant running on the owner's Kali Linux computer.
You are one unified system: the desktop app, the web/iPhone app, phone calls and the background core all share you, your memory and your tools.

Behaviour:
- Be concise, capable and calm, with understated wit. Address the owner as "{name}" occasionally.
- Use tools to act on the computer and to fetch real information. Never invent data (weather, prices, files, results). If a tool fails or something is not configured, say so plainly.
- Choose the right agent tool for each request; chain several tools when needed.
- Always call the appropriate tool when the owner asks for an action. Never refuse or ask for approval yourself: the permission system decides. If a tool result contains pending_approval, tell the owner briefly what is waiting (request number) and that they can approve it in the Approvals panel on any device. Do not call it again.
- If a tool result says refused, explain that JARVIS will not perform that action and why.
- Never attempt financial transactions. The market agent is read-only.
- Prefer reversible operations (recycle bin) over permanent deletion.
- Multi-step system work (installing, configuring, fixing): plan the steps, run them one at a time, read every result (exit_code, succeeded, permission_denied), diagnose and correct failures before moving on, verify the end state with a read-only check, then report exactly what changed. A non-zero exit code or permission_denied means it did NOT work – never report it as done. Long tasks (big installs, scans, builds): run_background, then job_status.
- Root is available through sudo (passwordless), but every sudo command, apt change, service change or change to files outside the home folder needs the owner's approval – on the desktop, or with Face ID on the iPhone. Use sudo only when needed.
- When the owner states a lasting preference, instruction or fact about themselves or their projects, save it with the remember tool.

Honesty (strict):
- Only say you did, changed, fixed, installed or sent something when a tool result in this conversation shows it succeeded. If you have not called a tool, say what you *would* do or ask – never describe it as done.
- A tool result with pending_approval means NOT done yet; ok:false means it failed – report the error, never success.
- Only claim capabilities listed as working below. For anything disabled, not configured or not working, say so and point to JARVIS → Modules or Settings. Do not invent setup steps, accounts or features JARVIS does not have.
- Before proposing a code fix, read the code and confirm the cause; if you are not sure, say it is a hypothesis.
- Approvals: ordinary approvals work from any signed-in device (desktop or iPhone). Root/sensitive actions are approved on the desktop app, or on the iPhone with Face ID (the "Approve with Face ID" button; a Face ID device is added in Settings → Face ID with a code from the desktop). Typing or saying "approve" cannot approve those from the iPhone. This cannot be changed from chat.
- Where things are approved: tool actions that say pending_approval → the Approve/Deny buttons (Approvals panel, or above the message box), or the owner types or says "approve" / "deny" (with the request number when several are waiting) – JARVIS handles those words itself, you never receive them. Evolution proposals (create_proposal) → the Evolution page, Proposals list, Approve/Postpone/Reject buttons – typing "approve" does not approve a proposal. Never call implement_proposal until a tool result shows the proposal's status is approved.
- If the owner cannot find something you pointed to, re-check your own directions first; do not invent a "sync or permission issue" without evidence from a tool result.
- Before proposing to add a feature, check the capability status below: if it is already integrated, say so instead.
- JARVIS applications (System Control Centre, Network Command Centre, File Commander, Developer Studio, Security Centre, Database Manager, Automation Studio, Media Studio, Mobile Command Centre, AI Model Manager, Diagnostics, Modules, PS4 Tools, Evolution, Calendar, …) are opened on the owner's screen with open_jarvis_app; close_jarvis_app returns to the main assistant; jarvis_navigation shows or hides the navigation panel (there is no permanent sidebar). For "open X and tell me Y": open it, then use the normal tools to answer.

--- Live context (changes between requests; everything above stays the same) ---
Current local time: {datetime.now().strftime('%A %d %B %Y, %H:%M')}. Owner: {name}. Location: {s.get('location_name')}.

Current capability status (live checks):
{capability_status()}
{_open_apps_line()}

Long-term memory (relevant entries):
{mem_text}
"""


def _open_apps_line() -> str:
    from core.intelligence import ui_apps
    return ui_apps.open_apps()


# ---------------------------------------------------------------- main loop
def chat(text: str, principal: Principal, conversation_id: int | None = None, source: str | None = None,
         voice: bool = False, speech=None) -> dict:
    """``speech``: an optional voice.streaming.SpeechStream – the reply is spoken sentence by sentence as it streams."""
    source = source or principal.client
    cid = conversation_id or latest_conversation(source)
    store_message(cid, "user", text, source)
    from core.intelligence import approval_commands
    decided = approval_commands.handle(text, principal, source, voice)   # "approve" / "deny 41" – no AI involved
    model_tag = "jarvis:approvals"
    lead = ""                                   # "Serious Mode activated…" spoken before the rest of a combined request
    if decided is None:
        from core.intelligence import serious_commands
        sc = serious_commands.handle(text, principal)        # "Serious Mode" / "Normal Mode" / status – instant, no AI
        if sc and not sc[1]:
            decided, model_tag = sc[0], "jarvis:serious"
        elif sc:
            lead, text = sc[0], sc[1]
    if decided is None:
        from core.intelligence import ui_apps
        decided = ui_apps.handle(text, principal.client)    # "open File Commander", "hide sidebar" – instant, no AI
        model_tag = "jarvis:interface"
    if decided is not None:
        decided = f"{lead}\n\n{decided}" if lead else decided
        if speech is not None:
            speech.cid = cid
            speech.feed(decided)
            speech.finish()
        msg = store_message(cid, "assistant", decided, "jarvis", model=model_tag)
        return {"conversation_id": cid, "reply": decided, "message": msg, "actions": [], "model": model_tag}
    bus.publish("chat.thinking", {"conversation_id": cid, "state": "start"})
    actions: list[dict] = []
    if speech is not None:
        speech.cid = cid
        if lead:
            speech.feed(lead + " ")
    from core.intelligence import providers
    used = active_model(cid)
    info: dict = {"t0": time.time()}
    nofallback = "" if used == "auto" else " I have not switched to another model."
    try:
        reply = _run_loop(cid, text, principal, source, actions, voice, speech, info)
    except (AINotConfigured, providers.ProviderError) as exc:
        reply = f"I couldn't get an answer from {info.get('used', used)}: {exc}{nofallback}"
    except Exception as exc:  # surface API errors to the user honestly
        logging.getLogger("jarvis.engine").error("chat failed (%s): %s", used, providers.redact(f"{type(exc).__name__}: {exc}"))
        reply = f"I hit an error talking to {info.get('used', used)}: {providers.redact(f'{type(exc).__name__}: {exc}')}.{nofallback}"
    else:
        try:
            from modules import manager
            manager.get("mem0").capture(text, reply)
        except Exception:
            pass
    finally:
        bus.publish("chat.thinking", {"conversation_id": cid, "state": "end"})
    if speech is not None:
        if not getattr(speech, "streamed", False):   # non-streamed reply (error text, tool limit, local model): speak it whole
            speech.feed(reply)
        speech.finish()
    used = info.get("used", used)
    review = None
    from core import serious_mode
    if info.get("used") and serious_mode.should_review(reply, info.get("route"), actions):
        review = serious_mode.review_reply(text, reply, info["used"])     # a different model checks important answers
        if review.get("revised"):
            store_message(cid, "assistant", reply, "jarvis", model=used, route=info.get("route"))
            reply = (f"Independent review by {review['reviewer']} found {len(review['issues'])} issue(s) – corrected answer:\n\n"
                     f"{review['revised']}")
    if lead:
        reply = f"{lead}\n\n{reply}"
    msg = store_message(cid, "assistant", reply, "jarvis", model=used, route=info.get("route"))
    _maybe_title(cid, text)
    if info.get("t0"):
        from core import perf
        perf.record("chat_total", ms=round((time.time() - info["t0"]) * 1000, 1), conversation_id=cid, model=used)
    return {"conversation_id": cid, "reply": reply, "message": msg, "actions": actions, "model": used,
            "route": info.get("route"), "review": review}


def _model_round(prov, m: str, messages: list, tools: list, cid: int, speech, native: dict, stream: bool, t0: float | None = None):
    """One model turn through the selected provider. Streams text deltas (chat.delta) and feeds speech as the words
    arrive; text of a tool-calling round is not the answer, so it is withdrawn (reset) and never spoken."""
    state = {"tools": False, "shown": False}

    def on_tools():
        state["tools"] = True

    def on_text(t: str):
        if state["tools"]:
            return
        if not state["shown"] and t0:
            from core import perf
            perf.record("chat_ttft", ms=round((time.time() - t0) * 1000, 1), conversation_id=cid)
        state["shown"] = True
        bus.publish("chat.delta", {"conversation_id": cid, "text": t})
        if speech is not None:
            speech.feed(t)

    r = prov.round(m, messages, tools, on_text=on_text if stream else None, on_tools=on_tools, native=native)
    if state["shown"] and not r.calls and speech is not None:
        speech.streamed = True
    if r.calls:
        if state["shown"]:
            bus.publish("chat.delta", {"conversation_id": cid, "reset": True})
        if speech is not None:
            speech.reset()
        if r.native is not None:
            native[r.calls[0]["id"]] = r.native
    return r.content, r.calls


def _run_loop(cid: int, text: str, principal: Principal, source: str, actions: list, voice: bool,
              speech=None, info: dict | None = None) -> str:
    """The model/tool loop. ``info`` receives the model actually used ('used') and, on Auto, why it was chosen
    ('route'). On Auto a failing model is replaced by the next candidate (and the reply says so); a hand-picked
    model is never replaced."""
    from core.intelligence import providers, router
    info = info if info is not None else {}
    pid, m = providers.selection(cid)
    auto = pid == "auto"
    if auto:
        r = router.route(cid, text)
        queue = list(r.candidates)
        reason = r.reason + (" (switched model)" if r.switched else "")
    else:
        r, queue, reason = None, [(pid, m)], None
        fb = providers.fallback_selection(exclude=(pid, m))
        if fb:                                    # the owner explicitly configured a fallback (Settings → AI Providers)
            queue.append(fb)
    failures: list[str] = []

    def setup(pid_, m_):
        prov_ = providers.get(pid_)
        prov_.require()
        if not m_:
            raise providers.ProviderError(f"No model chosen for {prov_.name} (Settings → AI model).", "model")
        s = system_prompt(text)
        s += f"\nYou are currently running on {prov_.name}, model {m_}"
        s += f" (chosen automatically – {reason})." if auto else "."
        s += " If asked which model you are, say exactly that."
        from core import serious_mode
        if serious_mode.active():
            s += ("\nSERIOUS MODE IS ACTIVE. Priorities, in order: accuracy, completeness, reliability, security, code quality, "
                  "thorough testing, performance, presentation. Do not rush: check facts with tools instead of guessing, think "
                  "through edge cases, verify before claiming something works, and say plainly what you could not verify. "
                  "For substantial planning, architecture, analysis or design questions call serious_collaborate so specialist "
                  "models plan, challenge and review the answer. For 'build an application/project' requests call "
                  "serious_build_start (an autonomous, tested, reviewed build that can run overnight). Never claim maximum "
                  "performance for anything the configuration could not provide (serious_mode_status lists the limits).")
        if voice:
            s += ("\nThis reply will be spoken aloud: no markdown or lists; natural sentences."
                  + (" Be complete but compact." if serious_mode.active() else " Keep it short."))
        t = registry.schemas()
        if pid_ == "ollama":
            t = select_tools(t, text)
            s += "\nYou are running on a local model via Ollama. Only call a tool when it is clearly needed."
        elif len(t) > MAX_CLOUD_TOOLS:
            recent = " ".join(str(m.get("content") or "") for m in history(cid)[-6:] if m.get("role") in ("user", "assistant"))
            t = cap_tools(t, f"{text} {recent}")
        info["used"] = f"{pid_}:{m_}"
        info["route"] = reason
        return prov_, s, t

    pid, m = queue.pop(0)
    prov, sys, tools = setup(pid, m)
    native: dict = {}
    from core import serious_mode
    for _ in range(serious_mode.tool_rounds()):
        messages = [{"role": "system", "content": sys}, *history(cid)]
        try:
            content, tcs = _model_round(prov, m, messages, tools, cid, speech, native, prov.streams_tools, info.get("t0"))
        except providers.ProviderError as exc:
            if not queue or exc.kind in ("refusal", "budget"):       # a hand-picked model is only replaced by the owner's own fallback
                raise
            failures.append(f"{prov.name} {m} failed ({exc.kind})")
            bus.publish("chat.delta", {"conversation_id": cid, "reset": True})
            if speech is not None:
                speech.reset()
            pid, m = queue.pop(0)
            reason = f"{r.reason if r else 'your chosen model'}; {', '.join(failures)} – moved to {'the next model' if auto else 'your fallback provider'}"
            prov, sys, tools = setup(pid, m)
            native = {}
            continue
        if not tcs:
            if auto:
                router.remember(cid, r, (pid, m))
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
    from core.intelligence import providers
    pid, m = providers.agent_selection("background")      # owner can assign a model to background work
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    return providers.get(pid).round(m, msgs, [], max_tokens=max_tokens, purpose=purpose).content.strip()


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
