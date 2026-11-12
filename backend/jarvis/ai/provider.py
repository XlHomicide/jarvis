"""OpenAI intelligence provider.

Supports the OpenAI **Responses API** (default) and **Chat Completions**
(useful for OpenAI-compatible local servers). Provides streaming text,
function/tool calling, structured JSON output, vision, transcription and
speech, with retry, parameter-compatibility recovery and token accounting.
The model is always taken from settings — never hard-coded at call sites.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from jarvis.core.config import SettingsManager
from jarvis.core.db import Database
from jarvis.security.secrets import CredentialStore, parse_env_file, redact

log = logging.getLogger("jarvis.ai")

API_KEY_NAME = "OPENAI_API_KEY"


class AIUnavailable(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind  # not_configured | auth | rate_limit | connection | model | bad_request | server | quota
        self.message = message


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass
class LLMEvent:
    type: str  # text | tool_call | tool_call_start | usage | done
    text: str = ""
    tool_call: ToolCall | None = None
    usage: dict[str, int] = field(default_factory=dict)


@dataclass
class Completion:
    text: str
    tool_calls: list[ToolCall]
    usage: dict[str, int]


def _is_reasoning_model(model: str) -> bool:
    m = model.lower()
    return bool(re.match(r"^(o\d|gpt-5|gpt-6|gpt-oss)", m))


class LLMClient:
    def __init__(self, settings: SettingsManager, credentials: CredentialStore, db: Database | None,
                 env_file: str | None = None):
        self.settings = settings
        self.credentials = credentials
        self.db = db
        self.env_file = env_file
        self._client = None
        self._client_key: tuple | None = None
        self._unsupported: dict[str, set[str]] = {}
        self.last_error: str = ""
        self.last_ok: float = 0.0

    # ------------------------------------------------------------ config
    def api_key(self) -> str | None:
        key = self.credentials.get(API_KEY_NAME)
        if key:
            return key
        env = os.environ.get(API_KEY_NAME)
        if env:
            return env
        if self.env_file and os.path.exists(self.env_file):
            return parse_env_file(__import__("pathlib").Path(self.env_file)).get(API_KEY_NAME) or None
        return None

    def configured(self) -> bool:
        ai = self.settings.current.ai
        if ai.provider == "openai_compatible" and ai.base_url:
            return True
        return bool(self.api_key())

    def model(self, kind: str = "main") -> str:
        ai = self.settings.current.ai
        if kind == "fast" and ai.fast_model:
            return ai.fast_model
        if kind == "vision" and ai.vision_model:
            return ai.vision_model
        return ai.model

    def _get_client(self):
        try:
            from openai import AsyncOpenAI
        except ImportError as exc:  # pragma: no cover
            raise AIUnavailable("not_configured", f"openai package not installed: {exc}")
        ai = self.settings.current.ai
        key = self.api_key()
        if not key and not (ai.provider == "openai_compatible" and ai.base_url):
            raise AIUnavailable("not_configured", "No OpenAI API key is configured. Add it in Settings → AI.")
        ident = (key, ai.base_url, ai.request_timeout, ai.max_retries)
        if self._client is None or self._client_key != ident:
            kwargs: dict[str, Any] = {"api_key": key or "not-needed", "timeout": ai.request_timeout,
                                      "max_retries": ai.max_retries}
            if ai.base_url:
                kwargs["base_url"] = ai.base_url
            self._client = AsyncOpenAI(**kwargs)
            self._client_key = ident
        return self._client

    # --------------------------------------------------------- errors
    def _translate(self, exc: Exception, model: str) -> AIUnavailable:
        import openai

        msg = redact(str(exc))
        if isinstance(exc, AIUnavailable):
            return exc
        if isinstance(exc, openai.AuthenticationError):
            return AIUnavailable("auth", "OpenAI rejected the API key (401). Check it in Settings → AI.")
        if isinstance(exc, openai.PermissionDeniedError):
            return AIUnavailable("auth", f"OpenAI denied access (403): {msg[:300]}")
        if isinstance(exc, openai.RateLimitError):
            if "quota" in msg.lower() or "billing" in msg.lower():
                return AIUnavailable("quota", "OpenAI quota exhausted or billing inactive for this API key.")
            return AIUnavailable("rate_limit", "OpenAI rate limit reached; retries were exhausted. Try again shortly.")
        if isinstance(exc, openai.NotFoundError):
            return AIUnavailable("model", f"Model '{model}' is not available to this API key. Choose another in Settings → AI.")
        if isinstance(exc, (openai.APIConnectionError, openai.APITimeoutError)):
            return AIUnavailable("connection", "Cannot reach the OpenAI API (offline or network blocked).")
        if isinstance(exc, openai.BadRequestError):
            return AIUnavailable("bad_request", f"OpenAI rejected the request: {msg[:500]}")
        if isinstance(exc, openai.InternalServerError):
            return AIUnavailable("server", "OpenAI returned a server error; retries were exhausted.")
        return AIUnavailable("server", f"AI request failed: {type(exc).__name__}: {msg[:300]}")

    def _unsupported_param(self, exc: Exception) -> str | None:
        msg = str(exc).lower()
        for p in ("temperature", "reasoning", "max_output_tokens", "top_p", "parallel_tool_calls", "text.format",
                  "stream_options", "store", "max_completion_tokens", "instructions"):
            if p in msg and ("unsupported" in msg or "not supported" in msg or "unknown parameter" in msg
                             or "unrecognized" in msg or "does not support" in msg):
                return p
        return None

    # ---------------------------------------------------------- usage
    def _record_usage(self, model: str, usage: dict[str, int], agent: str, conversation_id: str | None) -> None:
        if not self.db or not usage:
            return
        try:
            self.db.execute(
                "INSERT INTO usage(ts, model, agent, conversation_id, input_tokens, output_tokens, total_tokens) VALUES(?,?,?,?,?,?,?)",
                (time.time(), model, agent, conversation_id, usage.get("input_tokens", 0),
                 usage.get("output_tokens", 0), usage.get("total_tokens", 0)),
            )
        except Exception:
            log.exception("failed to record usage")

    def usage_summary(self) -> dict[str, Any]:
        if not self.db:
            return {}
        day = time.time() - 86400
        today = self.db.query_one("SELECT COALESCE(SUM(input_tokens),0) i, COALESCE(SUM(output_tokens),0) o, COUNT(*) n FROM usage WHERE ts>?", (day,))
        total = self.db.query_one("SELECT COALESCE(SUM(input_tokens),0) i, COALESCE(SUM(output_tokens),0) o, COUNT(*) n FROM usage")
        by_model = self.db.query("SELECT model, SUM(input_tokens) i, SUM(output_tokens) o, COUNT(*) n FROM usage GROUP BY model ORDER BY n DESC LIMIT 10")
        by_agent = self.db.query("SELECT agent, SUM(total_tokens) t, COUNT(*) n FROM usage WHERE ts>? GROUP BY agent ORDER BY t DESC", (day * 0 + time.time() - 7 * 86400,))
        return {"last_24h": today, "all_time": total, "by_model": by_model, "by_agent_7d": by_agent}

    # --------------------------------------------------------- streaming
    async def stream(self, messages: list[dict[str, Any]], *, tools: list[dict[str, Any]] | None = None,
                     model: str | None = None, instructions: str = "", json_schema: dict[str, Any] | None = None,
                     hosted_tools: list[str] | None = None, agent: str = "jarvis",
                     conversation_id: str | None = None, max_output_tokens: int | None = None,
                     temperature: float | None = None) -> AsyncIterator[LLMEvent]:
        ai = self.settings.current.ai
        model = model or self.model()
        client = self._get_client()
        mode = ai.api_mode
        attempts = 0
        while True:
            attempts += 1
            emitted = False
            try:
                if mode == "responses":
                    gen = self._stream_responses(client, messages, tools, model, instructions, json_schema,
                                                 hosted_tools, max_output_tokens, temperature)
                else:
                    gen = self._stream_chat(client, messages, tools, model, instructions, json_schema,
                                            max_output_tokens, temperature)
                async for ev in gen:
                    emitted = True
                    if ev.type == "usage":
                        self._record_usage(model, ev.usage, agent, conversation_id)
                    yield ev
                self.last_ok = time.time()
                self.last_error = ""
                return
            except Exception as exc:
                bad = self._unsupported_param(exc)
                if bad and attempts <= 3 and not emitted:
                    log.warning("model %s does not support '%s'; retrying without it", model, bad)
                    self._unsupported.setdefault(model, set()).add(bad)
                    continue
                if mode == "responses" and attempts == 1 and ai.provider == "openai_compatible" and "404" in str(exc):
                    mode = "chat"
                    continue
                err = self._translate(exc, model)
                self.last_error = err.message
                raise err from exc

    def _common_opts(self, model: str, max_output_tokens: int | None, temperature: float | None) -> dict[str, Any]:
        ai = self.settings.current.ai
        skip = self._unsupported.get(model, set())
        opts: dict[str, Any] = {}
        temp = temperature if temperature is not None else ai.temperature
        if temp is not None and "temperature" not in skip and not _is_reasoning_model(model):
            opts["temperature"] = temp
        opts["_max"] = max_output_tokens or ai.max_output_tokens
        if ai.reasoning_effort and _is_reasoning_model(model) and "reasoning" not in skip:
            opts["_effort"] = ai.reasoning_effort
        return opts

    @staticmethod
    def _to_responses_input(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
        instructions: list[str] = []
        items: list[dict[str, Any]] = []
        for m in messages:
            role = m.get("role")
            if role == "system":
                instructions.append(m.get("content") or "")
            elif role == "user":
                content: list[dict[str, Any]] = [{"type": "input_text", "text": m.get("content") or ""}]
                for img in m.get("images") or []:
                    content.append({"type": "input_image", "image_url": img, "detail": "auto"})
                items.append({"role": "user", "content": content})
            elif role == "assistant":
                if m.get("content"):
                    items.append({"role": "assistant", "content": m["content"]})
                for tc in m.get("tool_calls") or []:
                    items.append({"type": "function_call", "call_id": tc["id"], "name": tc["name"],
                                  "arguments": tc.get("arguments") or "{}"})
            elif role == "tool":
                items.append({"type": "function_call_output", "call_id": m["tool_call_id"],
                              "output": m.get("content") or ""})
        return "\n\n".join(x for x in instructions if x), items

    async def _stream_responses(self, client, messages, tools, model, instructions, json_schema, hosted_tools,
                                max_output_tokens, temperature) -> AsyncIterator[LLMEvent]:
        sys_text, items = self._to_responses_input(messages)
        opts = self._common_opts(model, max_output_tokens, temperature)
        skip = self._unsupported.get(model, set())
        params: dict[str, Any] = {"model": model, "input": items, "stream": True}
        instr = "\n\n".join(x for x in (instructions, sys_text) if x)
        if instr:
            params["instructions"] = instr
        if "store" not in skip:
            params["store"] = False
        if "max_output_tokens" not in skip:
            params["max_output_tokens"] = opts.pop("_max")
        else:
            opts.pop("_max")
        effort = opts.pop("_effort", None)
        if effort:
            params["reasoning"] = {"effort": effort}
        params.update(opts)
        all_tools: list[dict[str, Any]] = list(tools or [])
        for ht in hosted_tools or []:
            all_tools.append({"type": ht})
        if all_tools:
            params["tools"] = all_tools
        if json_schema and "text.format" not in skip:
            params["text"] = {"format": {"type": "json_schema", "name": json_schema.get("title", "result"),
                                         "schema": json_schema, "strict": False}}
        stream = await client.responses.create(**params)
        seen_calls: set[str] = set()
        async for event in stream:
            et = getattr(event, "type", "")
            if et == "response.output_text.delta":
                yield LLMEvent("text", text=event.delta)
            elif et == "response.output_item.added":
                item = event.item
                if getattr(item, "type", "") == "function_call":
                    yield LLMEvent("tool_call_start", tool_call=ToolCall(item.call_id, item.name, ""))
            elif et == "response.output_item.done":
                item = event.item
                if getattr(item, "type", "") == "function_call" and item.call_id not in seen_calls:
                    seen_calls.add(item.call_id)
                    yield LLMEvent("tool_call", tool_call=ToolCall(item.call_id, item.name, item.arguments or "{}"))
            elif et == "response.completed":
                resp = event.response
                # Some servers omit output_item.done; fall back to the final output list.
                for item in getattr(resp, "output", None) or []:
                    if getattr(item, "type", "") == "function_call" and item.call_id not in seen_calls:
                        seen_calls.add(item.call_id)
                        yield LLMEvent("tool_call", tool_call=ToolCall(item.call_id, item.name, item.arguments or "{}"))
                u = getattr(resp, "usage", None)
                if u is not None:
                    yield LLMEvent("usage", usage={"input_tokens": getattr(u, "input_tokens", 0) or 0,
                                                   "output_tokens": getattr(u, "output_tokens", 0) or 0,
                                                   "total_tokens": getattr(u, "total_tokens", 0) or 0})
            elif et in ("response.failed", "error", "response.error"):
                err = getattr(event, "response", None)
                detail = getattr(getattr(err, "error", None), "message", None) or getattr(event, "message", "") or str(event)
                raise AIUnavailable("server", f"OpenAI reported a failure: {redact(str(detail))[:400]}")
            elif et == "response.incomplete":
                reason = getattr(getattr(event.response, "incomplete_details", None), "reason", "unknown")
                yield LLMEvent("text", text=f"\n\n[response truncated: {reason}]")
        yield LLMEvent("done")

    async def _stream_chat(self, client, messages, tools, model, instructions, json_schema, max_output_tokens,
                           temperature) -> AsyncIterator[LLMEvent]:
        opts = self._common_opts(model, max_output_tokens, temperature)
        skip = self._unsupported.get(model, set())
        msgs: list[dict[str, Any]] = []
        if instructions:
            msgs.append({"role": "system", "content": instructions})
        for m in messages:
            role = m.get("role")
            if role == "user" and m.get("images"):
                parts: list[dict[str, Any]] = [{"type": "text", "text": m.get("content") or ""}]
                parts += [{"type": "image_url", "image_url": {"url": u}} for u in m["images"]]
                msgs.append({"role": "user", "content": parts})
            elif role == "assistant" and m.get("tool_calls"):
                msgs.append({"role": "assistant", "content": m.get("content") or None,
                             "tool_calls": [{"id": tc["id"], "type": "function",
                                             "function": {"name": tc["name"], "arguments": tc.get("arguments") or "{}"}}
                                            for tc in m["tool_calls"]]})
            elif role == "tool":
                msgs.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m.get("content") or ""})
            else:
                msgs.append({"role": role, "content": m.get("content") or ""})
        params: dict[str, Any] = {"model": model, "messages": msgs, "stream": True}
        mx = opts.pop("_max")
        if "max_completion_tokens" not in skip:
            params["max_completion_tokens"] = mx
        effort = opts.pop("_effort", None)
        if effort:
            params["reasoning_effort"] = effort
        params.update(opts)
        if "stream_options" not in skip:
            params["stream_options"] = {"include_usage": True}
        if tools:
            params["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                                                 "parameters": t.get("parameters", {})}} for t in tools]
        if json_schema and "text.format" not in skip:
            params["response_format"] = {"type": "json_schema", "json_schema": {"name": json_schema.get("title", "result"),
                                                                                "schema": json_schema}}
        stream = await client.chat.completions.create(**params)
        pending: dict[int, dict[str, str]] = {}
        async for chunk in stream:
            if getattr(chunk, "usage", None):
                u = chunk.usage
                yield LLMEvent("usage", usage={"input_tokens": u.prompt_tokens or 0, "output_tokens": u.completion_tokens or 0,
                                               "total_tokens": u.total_tokens or 0})
            for choice in chunk.choices or []:
                delta = choice.delta
                if delta is None:
                    continue
                if delta.content:
                    yield LLMEvent("text", text=delta.content)
                for tc in delta.tool_calls or []:
                    slot = pending.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
                    if tc.id:
                        slot["id"] = tc.id
                    if tc.function and tc.function.name:
                        slot["name"] += tc.function.name
                        yield LLMEvent("tool_call_start", tool_call=ToolCall(slot["id"], slot["name"], ""))
                    if tc.function and tc.function.arguments:
                        slot["arguments"] += tc.function.arguments
        for idx in sorted(pending):
            s = pending[idx]
            yield LLMEvent("tool_call", tool_call=ToolCall(s["id"] or f"call_{idx}", s["name"], s["arguments"] or "{}"))
        yield LLMEvent("done")

    # ------------------------------------------------------- non-stream
    async def complete(self, messages: list[dict[str, Any]], **kwargs) -> Completion:
        text: list[str] = []
        calls: list[ToolCall] = []
        usage: dict[str, int] = {}
        async for ev in self.stream(messages, **kwargs):
            if ev.type == "text":
                text.append(ev.text)
            elif ev.type == "tool_call" and ev.tool_call:
                calls.append(ev.tool_call)
            elif ev.type == "usage":
                usage = ev.usage
        return Completion("".join(text), calls, usage)

    async def complete_json(self, messages: list[dict[str, Any]], schema: dict[str, Any], **kwargs) -> dict[str, Any]:
        comp = await self.complete(messages, json_schema=schema, **kwargs)
        return parse_json_loose(comp.text)

    # -------------------------------------------------------- utilities
    async def list_models(self) -> list[str]:
        client = self._get_client()
        try:
            page = await client.models.list()
            ids = [m.id for m in page.data]
        except Exception as exc:
            raise self._translate(exc, "")
        chatty = [i for i in ids if re.match(r"^(gpt|o\d|chatgpt)", i) and not re.search(
            r"(audio|realtime|transcribe|tts|image|embedding|search|moderation|instruct|whisper|dall)", i)]
        return sorted(chatty or ids)

    async def test_connection(self) -> dict[str, Any]:
        started = time.time()
        comp = await self.complete([{"role": "user", "content": "Reply with the single word: online"}],
                                   max_output_tokens=256, agent="healthcheck")
        return {"ok": True, "model": self.model(), "reply": comp.text.strip()[:100],
                "latency_ms": int((time.time() - started) * 1000)}

    async def transcribe(self, audio: bytes, filename: str = "audio.wav", model: str | None = None,
                         language: str | None = None) -> str:
        client = self._get_client()
        model = model or self.settings.current.voice.stt_model
        try:
            kwargs: dict[str, Any] = {"model": model, "file": (filename, audio)}
            if language:
                kwargs["language"] = language
            res = await client.audio.transcriptions.create(**kwargs)
            return getattr(res, "text", "") or ""
        except Exception as exc:
            raise self._translate(exc, model)

    async def speech(self, text: str, *, voice: str, model: str, instructions: str = "", speed: float = 1.0,
                     fmt: str = "wav") -> bytes:
        client = self._get_client()
        try:
            kwargs: dict[str, Any] = {"model": model, "voice": voice, "input": text[:4000], "response_format": fmt}
            if instructions and "tts-1" not in model:
                kwargs["instructions"] = instructions
            if abs(speed - 1.0) > 0.01:
                kwargs["speed"] = speed
            res = await client.audio.speech.create(**kwargs)
            if hasattr(res, "aread"):
                return await res.aread()
            return res.content  # type: ignore[attr-defined]
        except Exception as exc:
            raise self._translate(exc, model)


def parse_json_loose(text: str) -> dict[str, Any]:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.S)
    try:
        val = json.loads(text)
        return val if isinstance(val, dict) else {"value": val}
    except ValueError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                pass
    raise ValueError("model did not return valid JSON")
