"""AI providers behind one interface, so JARVIS can switch models without changing anything else.

Every provider takes the conversation in JARVIS's stored format (OpenAI-style chat messages and tool schemas, the
format the database already holds) and returns the same thing: the reply text, the tool calls the model asked for,
and token usage. Tool calling, streaming, memory, agents and permissions stay in the engine and the registry.

* openai     – OpenAI (the default).
* anthropic  – Claude through the official ``anthropic`` SDK (Messages API); history and tools are translated here.
* gemini     – Google Gemini through Google's OpenAI-compatible endpoint.
* ollama     – local models through the Ollama module (only when it is installed, enabled and running).
* custom     – any other OpenAI-compatible server (OpenRouter, Groq, LM Studio, vLLM …): base URL + optional key.

Failures raise ProviderError with a plain message naming the provider and model. Nothing here ever switches to a
different provider or model on its own, and API keys never appear in messages or logs (``redact``).
"""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from core import config

OPENAI_DEFAULT = "gpt-4.1-mini"
ANTHROPIC_DEFAULT = "claude-opus-5-5"
GEMINI_DEFAULT = "gemini-2.5-flash"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
MODELS_TTL = 600            # seconds a discovered model list is reused (avoids an API call per page view)

_KEYISH = re.compile(r"(sk-[A-Za-z0-9_\-]{8,}|sk-ant-[A-Za-z0-9_\-]{8,}|AIza[0-9A-Za-z_\-]{20,}|gsk_[A-Za-z0-9]{16,}|"
                     r"(?i:bearer)\s+[A-Za-z0-9._\-]{12,}|key=[A-Za-z0-9_\-]{12,})")


def redact(text: Any) -> str:
    """Remove anything that looks like a credential from a message before it is shown or logged."""
    s = str(text)
    try:
        from core import credentials
        for v in credentials.all_secret_values():          # every saved provider key, built-in or added by the owner
            s = s.replace(v, "[redacted]")
    except Exception:                                       # redaction must never fail a request
        pass
    return _KEYISH.sub("[redacted]", s)


class ProviderError(RuntimeError):
    """A failure the owner should see as-is (already redacted, names the provider/model)."""

    def __init__(self, message: str, kind: str = "error"):
        super().__init__(redact(message))
        self.kind = kind            # not_configured | auth | model | rate_limit | connection | refusal | error


@dataclass
class Round:
    content: str
    calls: list[dict]               # [{"id", "name", "arguments" (JSON string)}]
    native: Any = None              # provider-native assistant content to replay within the same request (Claude)
    stop: str = ""


@dataclass
class Provider:
    id: str
    name: str
    key_name: str | None = None
    needs_key: bool = True
    streams_tools: bool = True      # can stream text and tool calls together reliably
    _models: tuple[float, list[str]] | None = field(default=None, repr=False)

    # ---- configuration
    def key(self) -> str:
        return config.get(self.key_name) if self.key_name else ""

    def configured(self) -> tuple[bool, str]:
        if self.needs_key and not self.key():
            return False, f"{self.name} API key is not set (Settings → API keys)"
        return True, "configured"

    def default_model(self) -> str:
        return ""

    def require(self) -> None:
        ok, why = self.configured()
        if not ok:
            raise ProviderError(why, "not_configured")

    # ---- discovery
    def list_models(self, refresh: bool = False) -> list[str]:
        if self._models and not refresh and time.time() - self._models[0] < MODELS_TTL:
            return self._models[1]
        self.require()
        try:
            ids = sorted(set(self._discover()))
        except ProviderError:
            raise
        except Exception as exc:
            raise self._error(exc, None) from None
        self._models = (time.time(), ids)
        return ids

    def _discover(self) -> list[str]:
        raise NotImplementedError

    def test_connection(self, model: str | None = None) -> dict:
        """Prove the key works by asking the provider itself: a model-list request is authenticated and costs no tokens.
        Never reports success unless the provider answered. If the endpoint has no model list, say so instead of guessing."""
        t0 = time.time()
        ok, why = self.configured()
        if not ok:
            return {"ok": False, "kind": "not_configured", "detail": why, "seconds": 0}
        try:
            ids = self.list_models(refresh=True)
        except ProviderError as exc:
            return {"ok": False, "kind": exc.kind, "detail": str(exc), "seconds": round(time.time() - t0, 2)}
        res = {"ok": True, "detail": f"{self.name} accepted the key and listed {len(ids)} model(s).", "models": len(ids),
               "seconds": round(time.time() - t0, 2)}
        chosen = model or model_for(self.id)
        if chosen:
            res["model"] = chosen
            res["model_available"] = (chosen in ids) if ids else None      # None = the provider returned no list to check against
            if ids and chosen not in ids:
                res["detail"] += f" The selected model '{chosen}' is NOT in that list."
        return res

    # ---- one model turn
    def round(self, model: str, messages: list[dict], tools: list[dict], on_text: Callable[[str], None] | None = None,
              on_tools: Callable[[], None] | None = None, native: dict | None = None, max_tokens: int | None = None,
              purpose: str = "chat") -> Round:
        raise NotImplementedError

    def _error(self, exc: Exception, model: str | None) -> ProviderError:
        return classify(exc, self.name, model)


def spend_guard(pid: str, model: str, messages: list, tools: list | None, max_out: int | None) -> None:
    """Refuse a paid call that could break the owner's hard monthly limit (or a build mission's budget)."""
    from core import ai_usage
    chars = sum(len(str(m.get("content") or "")) for m in messages) + (len(json.dumps(tools)) if tools else 0)
    try:
        ai_usage.guard(pid, model, chars, max_out)
    except ai_usage.BudgetExceeded as exc:
        raise ProviderError(str(exc), "budget") from None


def classify(exc: Exception, provider_name: str, model: str | None) -> ProviderError:
    """Turn SDK exceptions (OpenAI or Anthropic – both expose status_code) into a clear, redacted message."""
    status = getattr(exc, "status_code", None)
    body = getattr(exc, "body", None)              # the provider's own error text (Gemini returns a list body)
    detail = redact(f"{exc} {json.dumps(body, default=str) if body and str(body) not in str(exc) else ''}".strip())[:300]
    what = f"{provider_name}" + (f" model '{model}'" if model else "")
    cls = type(exc).__name__
    low = detail.lower()
    keyish = any(k in low for k in ("api_key_invalid", "api key not valid", "invalid api key", "invalid x-api-key",
                                    "incorrect api key", "valid api key"))
    if status in (401, 403) or "Authentication" in cls or "PermissionDenied" in cls or keyish:
        return ProviderError(f"{provider_name} rejected the API key ({status}). Check it in Settings → API keys.", "auth")
    if status == 404 or "NotFound" in cls:
        return ProviderError(f"{what} is not available to this account ({detail}).", "model")
    if status == 429 or "RateLimit" in cls:
        return ProviderError(f"{provider_name} is rate-limiting requests or the account is out of credit ({detail}). "
                             "Try again shortly, or pick another model yourself.", "rate_limit")
    if "Connection" in cls or "Timeout" in cls:
        return ProviderError(f"Could not reach {provider_name} ({cls}). Check the network or the server address.",
                             "connection")
    if status == 400 or "BadRequest" in cls:
        return ProviderError(f"{what} rejected the request as invalid (400): {detail}", "model")
    return ProviderError(f"{what} failed: {cls}: {detail}")


# ------------------------------------------------------------------ OpenAI-compatible family
class OpenAICompatible(Provider):
    base_url: str | None = None
    usage_in_stream = True

    def __init__(self, id, name, key_name=None, needs_key=True, base_url=None, streams_tools=True, usage_in_stream=True):
        super().__init__(id, name, key_name, needs_key, streams_tools)
        self.base_url = base_url
        self.usage_in_stream = usage_in_stream
        self._client: tuple[tuple, Any] | None = None
        self._lock = threading.Lock()

    def url(self) -> str | None:
        return self.base_url

    def client(self):
        from openai import OpenAI
        sig = (self.key(), self.url())
        with self._lock:
            if self._client is None or self._client[0] != sig:
                self._client = (sig, OpenAI(api_key=self.key() or "none", base_url=self.url(), timeout=120,
                                            max_retries=1))
            return self._client[1]

    def _discover(self) -> list[str]:
        return [m.id for m in self.client().models.list()]

    def round(self, model, messages, tools, on_text=None, on_tools=None, native=None, max_tokens=None, purpose="chat"):
        from core.intelligence.engine import record_usage
        self.require()
        kw: dict[str, Any] = {"model": model, "messages": messages}
        if tools:
            kw.update(tools=tools, tool_choice="auto")
        if max_tokens:
            kw["max_completion_tokens" if self.id == "openai" else "max_tokens"] = max_tokens
        if self.id == "openai" and not tools and re.match(r"(gpt-5|o\d)", model) and "-chat" not in model:
            # reasoning models without tools: low effort = fast replies (Serious Mode: high). Not sent with tools – GPT-5.4
            # and later reject tools + reasoning_effort on /v1/chat/completions (verified 2026-12-05).
            from core import serious_mode
            kw["reasoning_effort"] = serious_mode.effort(self.id, model)
        spend_guard(self.id, model, messages, tools, max_tokens)
        try:
            if on_text is None or not self.streams_tools:
                resp = self.client().chat.completions.create(**kw)
                record_usage(resp.usage, model, purpose, self.id)
                msg = resp.choices[0].message
                calls = [{"id": tc.id, "name": tc.function.name, "arguments": tc.function.arguments}
                         for tc in (msg.tool_calls or [])]
                return Round(msg.content or "", calls, stop=resp.choices[0].finish_reason or "")
            if self.usage_in_stream:
                kw["stream_options"] = {"include_usage": True}
            parts: list[str] = []
            calls: dict[int, dict] = {}
            for chunk in self.client().chat.completions.create(stream=True, **kw):
                if getattr(chunk, "usage", None):
                    record_usage(chunk.usage, model, purpose, self.id)
                if not chunk.choices:
                    continue
                d = chunk.choices[0].delta
                for tc in (d.tool_calls or []):
                    if not calls and on_tools:
                        on_tools()
                    slot = calls.setdefault(tc.index if tc.index is not None else len(calls),
                                            {"id": None, "name": "", "arguments": ""})
                    if tc.id:
                        slot["id"] = tc.id
                    if tc.function and tc.function.name:
                        slot["name"] += tc.function.name
                    if tc.function and tc.function.arguments:
                        slot["arguments"] += tc.function.arguments
                if d.content:
                    parts.append(d.content)
                    on_text(d.content)
            out = [calls[i] for i in sorted(calls)]
            for n, c in enumerate(out):              # some compatible servers omit ids
                c["id"] = c["id"] or f"call_{int(time.time() * 1000)}_{n}"
            return Round("".join(parts), out)
        except ProviderError:
            raise
        except Exception as exc:
            raise self._error(exc, model) from None


class OpenAIProvider(OpenAICompatible):
    def __init__(self):
        super().__init__("openai", "OpenAI", "openai_api_key")

    def default_model(self):
        return config.get("openai_model") or OPENAI_DEFAULT

    def _discover(self):
        # "-pro" and deep-research models only work through the Responses API, not chat completions
        # (verified 2026-12-06: gpt-5.5-pro → 404 "not a chat model") – never offer them
        skip = ("embedding", "whisper", "tts", "dall-e", "moderation", "image", "transcribe", "audio", "realtime",
                "search", "babbage", "davinci", "computer-use", "-pro", "deep-research")
        return [m.id for m in self.client().models.list()
                if m.id.startswith(("gpt-", "o1", "o3", "o4", "o5", "chatgpt-")) and not any(s in m.id for s in skip)]


class GeminiProvider(OpenAICompatible):
    def __init__(self):
        super().__init__("gemini", "Google Gemini", "gemini_api_key", base_url=GEMINI_URL)

    def default_model(self):
        return GEMINI_DEFAULT

    def _discover(self):
        out = []
        for m in self.client().models.list():
            mid = m.id.removeprefix("models/")
            if mid.startswith("gemini") and not any(s in mid for s in ("embedding", "tts", "image", "live", "aqa")):
                out.append(mid)
        return out


class OllamaProvider(OpenAICompatible):
    """Local models via the Ollama module. One request per round: Ollama's streamed tool calls are unreliable."""

    def __init__(self):
        super().__init__("ollama", "Ollama (local)", None, needs_key=False, streams_tools=False)

    def configured(self):
        from modules import manager
        ok, why = manager.available("ollama")
        return (True, "running") if ok else (False, f"Ollama: {why}")

    def url(self):
        from modules import manager
        return manager.get("ollama").url() + "/v1"

    def default_model(self):
        from modules import manager
        try:
            return manager.get("ollama").cfg("model") or ""
        except Exception:
            return ""


class ListedProvider(OpenAICompatible):
    """OpenAI-compatible hosted provider (OpenRouter, DeepSeek, Groq, Mistral…). Models come from the provider's own /models
    list – none is assumed – so the owner picks one that really exists on their account."""
    SKIP = ("embed", "moderation", "whisper", "tts", "transcri", "audio", "ocr", "guard", "rerank", "image", "vision-preview", "speech")

    def __init__(self, id, name, key_name, base_url):
        super().__init__(id, name, key_name, needs_key=True, base_url=base_url)

    def default_model(self):
        return ""

    def _discover(self):
        return [m.id for m in self.client().models.list() if not any(x in m.id.lower() for x in self.SKIP)]


class UserProvider(ListedProvider):
    """A provider the owner added (any OpenAI-compatible endpoint). Its key is stored under provider_key.<id>."""

    def __init__(self, id, name, base_url):
        super().__init__(id, name, f"{config.PROVIDER_KEY_PREFIX}{id}", base_url)
        self.user_added = True

    def configured(self):
        if not self.base_url:
            return False, f"{self.name}: no server address"
        return True, "configured"


class CustomProvider(OpenAICompatible):
    def __init__(self):
        super().__init__("custom", "Custom (OpenAI-compatible)", "custom_ai_api_key", needs_key=False)

    def url(self):
        from backend.services import kv
        return (kv.get("custom_ai_base_url", "") or "").strip() or None

    def configured(self):
        if not self.url():
            return False, "No server address set (Settings → AI model → Custom server URL)"
        return True, "configured"


# ------------------------------------------------------------------ Anthropic (official SDK, Messages API)
LIVE_MARKER = "--- Live context"      # engine.system_prompt: everything before it is the same on every request
OLD_CLAUDE_NO_EFFORT = ("claude-3", "claude-haiku-4-5", "claude-sonnet-4-5", "claude-opus-4-1", "claude-opus-4-0",
                        "claude-sonnet-4-0", "claude-opus-4-2025", "claude-sonnet-4-2025")


class AnthropicProvider(Provider):
    def __init__(self):
        super().__init__("anthropic", "Anthropic Claude", "anthropic_api_key")
        self._client: tuple[str, Any] | None = None
        self._lock = threading.Lock()

    def default_model(self):
        return ANTHROPIC_DEFAULT

    def client(self):
        import anthropic
        with self._lock:
            if self._client is None or self._client[0] != self.key():
                self._client = (self.key(), anthropic.Anthropic(api_key=self.key(), timeout=300, max_retries=1))
            return self._client[1]

    def _discover(self):
        return [m.id for m in self.client().models.list()]

    @staticmethod
    def to_anthropic(messages: list[dict], native: dict | None = None) -> tuple[str, list[dict]]:
        """JARVIS history (OpenAI format) -> (system, Claude messages).

        Assistant turns of the *current* request that Claude itself produced are replayed verbatim (``native``,
        keyed by their first tool-call id) so their thinking blocks stay with their tool calls. Earlier turns carry
        text and tool calls only: JARVIS rebuilds its system prompt every request, so earlier thinking blocks could
        not be replayed validly anyway, and leaving all of them out is allowed."""
        native = native or {}
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system" and m.get("content"))
        out: list[dict] = []

        def add(role, blocks):
            if out and out[-1]["role"] == role and role == "user":
                out[-1]["content"].extend(blocks)          # all tool results of one turn in one user message
            else:
                out.append({"role": role, "content": blocks})

        for m in messages:
            r = m["role"]
            if r == "system":
                continue
            if r == "user":
                add("user", [{"type": "text", "text": m.get("content") or "(empty)"}])
            elif r == "assistant":
                calls = m.get("tool_calls") or []
                key = calls[0]["id"] if calls else None
                if key and key in native:
                    out.append({"role": "assistant", "content": native[key]})
                    continue
                blocks: list[dict] = []
                if m.get("content"):
                    blocks.append({"type": "text", "text": m["content"]})
                for c in calls:
                    try:
                        args = json.loads(c["function"].get("arguments") or "{}")
                    except ValueError:
                        args = {}
                    blocks.append({"type": "tool_use", "id": c["id"], "name": c["function"]["name"],
                                   "input": args if isinstance(args, dict) else {"value": args}})
                if blocks:
                    out.append({"role": "assistant", "content": blocks})
            elif r == "tool":
                add("user", [{"type": "tool_result", "tool_use_id": m["tool_call_id"],
                              "content": m.get("content") or ""}])
        return system, out

    @staticmethod
    def tools_to_anthropic(tools: list[dict]) -> list[dict]:
        out = []
        for t in tools or []:
            f = t["function"]
            out.append({"name": f["name"], "description": f.get("description", "")[:4000],
                        "input_schema": f.get("parameters") or {"type": "object", "properties": {}}})
        return out

    def round(self, model, messages, tools, on_text=None, on_tools=None, native=None, max_tokens=None, purpose="chat"):
        from backend.services import kv
        from core.intelligence.engine import record_usage
        self.require()
        system, msgs = self.to_anthropic(messages, native)
        from core import serious_mode
        kw: dict[str, Any] = {"model": model, "max_tokens": serious_mode.output_tokens(max_tokens or 16000), "messages": msgs}
        spend_guard(self.id, model, messages, tools, kw["max_tokens"])
        if system:
            # cache the unchanging part (tool definitions + fixed instructions) – the live context after the marker
            # changes every request. Cached input is read much faster and cheaper on every later request.
            static, sep, live = system.partition(LIVE_MARKER)
            kw["system"] = [{"type": "text", "text": static, "cache_control": {"type": "ephemeral"}}]
            if sep:
                kw["system"].append({"type": "text", "text": sep + live})
        if tools:
            kw["tools"] = self.tools_to_anthropic(tools)
        if not model.startswith(OLD_CLAUDE_NO_EFFORT):
            kw["output_config"] = {"effort": serious_mode.effort(self.id, model)}   # chat: fast replies; Serious Mode: max
        try:
            with self.client().messages.stream(**kw) as stream:
                for ev in stream:
                    if ev.type == "content_block_start" and ev.content_block.type == "tool_use" and on_tools:
                        on_tools()
                    elif ev.type == "content_block_delta" and ev.delta.type == "text_delta" and on_text:
                        on_text(ev.delta.text)
                final = stream.get_final_message()
        except Exception as exc:
            raise self._error(exc, model) from None
        record_usage(final.usage, model, purpose, self.id)
        text = "".join(b.text for b in final.content if b.type == "text")
        calls = [{"id": b.id, "name": b.name, "arguments": json.dumps(b.input)} for b in final.content
                 if b.type == "tool_use"]
        if final.stop_reason == "refusal":
            cat = getattr(getattr(final, "stop_details", None), "category", None)
            raise ProviderError(f"Claude ({model}) declined this request" + (f" (category: {cat})" if cat else "") +
                                ". No other model was tried.", "refusal")
        if final.stop_reason == "max_tokens" and calls:
            raise ProviderError(f"Claude ({model}) ran out of output space mid tool call; nothing was run.", "error")
        return Round(text, calls, native=list(final.content) if calls else None, stop=final.stop_reason or "")


# ------------------------------------------------------------------ registry + selection
PROVIDERS: dict[str, Provider] = {p.id: p for p in (
    OpenAIProvider(), AnthropicProvider(), GeminiProvider(),
    ListedProvider("openrouter", "OpenRouter", "openrouter_api_key", "https://openrouter.ai/api/v1"),
    ListedProvider("deepseek", "DeepSeek", "deepseek_api_key", "https://api.deepseek.com"),
    ListedProvider("groq", "Groq", "groq_api_key", "https://api.groq.com/openai/v1"),
    ListedProvider("mistral", "Mistral", "mistral_api_key", "https://api.mistral.ai/v1"),
    OllamaProvider(), CustomProvider())}
BUILTIN_IDS = tuple(PROVIDERS)


def load_user_providers() -> None:
    """(Re)register the providers the owner added (Settings → AI Providers). Safe to call repeatedly."""
    from backend.services import kv
    try:
        wanted = list(kv.get("custom_providers", []) or [])
    except Exception:
        return
    for pid in [k for k, p in PROVIDERS.items() if getattr(p, "user_added", False) and k not in {c["id"] for c in wanted}]:
        PROVIDERS.pop(pid, None)
    for c in wanted:
        cur = PROVIDERS.get(c["id"])
        if isinstance(cur, UserProvider) and cur.base_url == c["base_url"] and cur.name == c["name"]:
            continue
        PROVIDERS[c["id"]] = UserProvider(c["id"], c["name"], c["base_url"])


def warm() -> None:
    """Load the AI client libraries, open the connections and fetch the model lists in the background at start-up,
    so the owner's first question does not wait for them (seconds on a USB disk). Only providers that are configured;
    listing models is a free metadata call. Failures are ignored here – they are reported when a model is used."""
    load_user_providers()

    def run():
        for p in PROVIDERS.values():
            try:
                if p.configured()[0] and p.id != "custom":
                    p.list_models()
            except Exception:
                pass
    threading.Thread(target=run, name="ai-warm", daemon=True).start()


def get(pid: str) -> Provider:
    if pid not in PROVIDERS:
        raise ProviderError(f"Unknown AI provider '{pid}'. Available: {', '.join(PROVIDERS)}", "not_configured")
    return PROVIDERS[pid]


def model_for(pid: str) -> str:
    """The model chosen for a provider (Settings), else that provider's default."""
    from backend.services import kv
    chosen = (kv.get("ai_models", {}) or {}).get(pid)
    return chosen or get(pid).default_model()


def parse(spec: str | None) -> tuple[str, str] | None:
    """'provider:model' -> (provider, model). The model part may itself contain ':' (Ollama tags)."""
    if not spec or ":" not in spec:
        return None
    pid, model = spec.split(":", 1)
    return (pid, model) if pid in PROVIDERS and model else None


AGENT_TASK = {"developer": "code", "evolution": "code", "research": "research", "market": "reasoning"}


def _auto_pick(task: str) -> tuple[str, str]:
    from core.intelligence import router
    c = router.candidates(task)
    if not c:
        raise ProviderError("Auto has no configured AI provider to choose from (Settings → API keys).", "not_configured")
    return c[0]


def default_selection() -> tuple[str, str]:
    """The default provider and model. With Auto as the default, work that is not a conversation (briefings,
    summaries) gets Auto's quick-task model."""
    from backend.services import kv
    from core import serious_mode
    if serious_mode.active():
        return _auto_pick("reasoning")
    pid = kv.get("ai_provider", "openai")
    if pid == "auto":
        return _auto_pick("quick")
    if pid not in PROVIDERS:
        pid = "openai"
    return pid, model_for(pid)


def selection(conversation_id: int | None = None) -> tuple[str, str]:
    """Provider and model for a conversation: its own choice if the owner switched it, else the default.
    ("auto", "") when the conversation is on Auto – the router then picks per request (core/intelligence/router.py)."""
    from core.intelligence import router
    if router.is_auto(conversation_id):
        return "auto", ""
    from backend.services import kv
    if conversation_id is not None:
        own = parse((kv.get("ai_conversation_models", {}) or {}).get(str(conversation_id)))
        if own:
            return own
    return default_selection()


def fallback_selection(exclude: tuple[str, str] | None = None) -> tuple[str, str] | None:
    """The owner's fallback (provider, model) if one is set, configured and different from what is already being used."""
    from backend.services import kv
    spec = parse(kv.get("ai_fallback", "") or "")
    if not spec or spec == exclude or spec[0] not in PROVIDERS:
        return None
    return spec if PROVIDERS[spec[0]].configured()[0] else None


def agent_selection(agent: str) -> tuple[str, str]:
    """Model for a specialist agent (delegate): its assigned model if set, else the default (on Auto: the strongest
    model for that agent's kind of work)."""
    from backend.services import kv
    from core import serious_mode
    if serious_mode.active():          # Serious Mode: the strongest model for the agent's kind of work
        return _auto_pick(serious_mode.serious_task(AGENT_TASK.get(agent, "quick")))
    own = parse((kv.get("agent_models", {}) or {}).get(agent))
    if own:
        return own
    if kv.get("ai_provider", "openai") == "auto":
        return _auto_pick(AGENT_TASK.get(agent, "quick"))
    return default_selection()
