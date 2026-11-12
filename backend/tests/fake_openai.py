"""A scripted, protocol-faithful fake of the OpenAI Responses + Chat Completions streaming APIs.

Used to exercise JARVIS' real OpenAI SDK integration (streaming, tool calling, structured output,
retries) without network access or an API key. Behaviour is driven by the conversation content.
"""

from __future__ import annotations

import json
import socket
import threading
import time
import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()
REQUESTS: list[dict[str, Any]] = []


def _sse(event: dict[str, Any]) -> str:
    return f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"


def _texts(items: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]], str]:
    """Return (last user text, function outputs after it, all text)."""
    last_user = ""
    outputs: list[dict[str, Any]] = []
    everything = []
    for it in items:
        if it.get("role") == "user":
            c = it.get("content")
            t = c if isinstance(c, str) else " ".join(p.get("text", "") for p in c if isinstance(p, dict))
            last_user = t
            outputs = []
            everything.append(t)
        elif it.get("type") == "function_call_output":
            outputs.append(it)
            everything.append(str(it.get("output")))
    return last_user, outputs, "\n".join(everything)


def decide(user: str, outputs: list[dict[str, Any]], tools: list[str], schema_name: str | None, instructions: str) -> dict[str, Any]:
    low = user.lower()
    if schema_name == "plan":
        return {"text": json.dumps({"title": "Fake multi-agent plan", "steps": [
            {"id": "s1", "title": "Check system health", "agent": "monitor", "instructions": "Report CPU and memory.", "depends_on": []},
            {"id": "s2", "title": "Check disks", "agent": "files", "instructions": "Report disk usage.", "depends_on": []},
            {"id": "s3", "title": "Summarise", "agent": "monitor", "instructions": "Use previous results.", "depends_on": ["s1", "s2"]}]})}
    if schema_name == "memories":
        return {"text": json.dumps({"memories": [{"content": "The user's Omnix project lives in ~/projects/omnix", "kind": "location", "project": "Omnix"}]})}
    if outputs:
        last = str(outputs[-1].get("output", ""))
        return {"text": f"Done. Verified result: {last[:300]}"}
    if "task from jarvis" in low and "echo" in low and "run_command" in tools:
        return {"call": ("run_command", {"command": "echo jarvis-fake-delegation"})}
    if "task from jarvis" in low and "system_status" in tools:
        return {"call": ("system_status", {})}
    if "task from jarvis" in low and "disk_usage" in tools:
        return {"call": ("disk_usage", {})}
    if "delegate" in low and "delegate_to_agent" in tools:
        return {"call": ("delegate_to_agent", {"agent": "terminal", "task": "run echo to prove delegation works"})}
    if "complex" in low and "run_complex_task" in tools:
        return {"call": ("run_complex_task", {"goal": "Check system health and disks, then report", "title": "Health report"})}
    if "loop forever" in low and "get_time" in tools:
        return {"call": ("get_time", {})}
    if ("space" in low or "storage" in low) and "disk_usage" in tools:
        return {"call": ("disk_usage", {})}
    if "delete" in low and "delete_path" in tools:
        return {"call": ("delete_path", {"path": user.split()[-1]})}
    return {"text": "Good evening. All systems are operational."}


@app.post("/v1/responses")
async def responses(request: Request):
    body = await request.json()
    REQUESTS.append({"endpoint": "responses", "body": body, "auth": request.headers.get("authorization", "")})
    if "sk-bad" in request.headers.get("authorization", ""):
        return JSONResponse({"error": {"message": "Incorrect API key provided", "type": "invalid_request_error", "code": "invalid_api_key"}}, status_code=401)
    if body.get("model") == "no-temperature-model" and "temperature" in body:
        return JSONResponse({"error": {"message": "Unsupported parameter: 'temperature' is not supported with this model.",
                                       "type": "invalid_request_error", "param": "temperature", "code": "unsupported_parameter"}}, status_code=400)
    tools = [t.get("name") for t in body.get("tools", []) if t.get("type") == "function"]
    fmt = (body.get("text") or {}).get("format") or {}
    user, outputs, _ = _texts(body.get("input", []))
    if "loop forever" in user.lower():
        outputs = []  # never satisfied -> tests loop prevention
    d = decide(user, outputs, tools, fmt.get("name"), body.get("instructions", ""))
    rid = "resp_" + uuid.uuid4().hex[:12]
    usage = {"input_tokens": 120, "output_tokens": 30, "total_tokens": 150, "input_tokens_details": {"cached_tokens": 0},
             "output_tokens_details": {"reasoning_tokens": 0}}
    base = {"id": rid, "object": "response", "created_at": int(time.time()), "model": body.get("model"), "status": "in_progress",
            "output": [], "parallel_tool_calls": True, "tool_choice": "auto", "tools": []}

    def gen():
        seq = 0

        def ev(**kw):
            nonlocal seq
            seq += 1
            return _sse({**kw, "sequence_number": seq})

        yield ev(type="response.created", response=base)
        output = []
        if "call" in d:
            name, args = d["call"]
            item = {"type": "function_call", "id": "fc_" + uuid.uuid4().hex[:8], "call_id": "call_" + uuid.uuid4().hex[:8],
                    "name": name, "arguments": "", "status": "in_progress"}
            yield ev(type="response.output_item.added", output_index=0, item=item)
            a = json.dumps(args)
            yield ev(type="response.function_call_arguments.delta", item_id=item["id"], output_index=0, delta=a)
            done = {**item, "arguments": a, "status": "completed"}
            yield ev(type="response.function_call_arguments.done", item_id=item["id"], output_index=0, arguments=a)
            yield ev(type="response.output_item.done", output_index=0, item=done)
            output.append(done)
        else:
            text = d["text"]
            mid = "msg_" + uuid.uuid4().hex[:8]
            msg = {"type": "message", "id": mid, "role": "assistant", "status": "in_progress", "content": []}
            yield ev(type="response.output_item.added", output_index=0, item=msg)
            for i in range(0, len(text), 12):
                yield ev(type="response.output_text.delta", item_id=mid, output_index=0, content_index=0, delta=text[i:i + 12], logprobs=[])
            done = {**msg, "status": "completed", "content": [{"type": "output_text", "text": text, "annotations": []}]}
            yield ev(type="response.output_item.done", output_index=0, item=done)
            output.append(done)
        yield ev(type="response.completed", response={**base, "status": "completed", "output": output, "usage": usage})

    if body.get("stream"):
        return StreamingResponse(gen(), media_type="text/event-stream")
    return JSONResponse({**base, "status": "completed", "output": [], "usage": usage})


@app.post("/v1/chat/completions")
async def chat(request: Request):
    body = await request.json()
    REQUESTS.append({"endpoint": "chat", "body": body})
    tools = [t["function"]["name"] for t in body.get("tools", [])]
    msgs = body.get("messages", [])
    user = next((m["content"] for m in reversed(msgs) if m["role"] == "user" and isinstance(m["content"], str)), "")
    outputs = []
    for m in reversed(msgs):
        if m["role"] == "tool":
            outputs.insert(0, {"output": m["content"]})
        elif m["role"] == "user":
            break
    d = decide(user, outputs, tools, None, "")
    cid = "chatcmpl-" + uuid.uuid4().hex[:10]

    def chunk(delta, finish=None, usage=None):
        c = {"id": cid, "object": "chat.completion.chunk", "created": int(time.time()), "model": body.get("model"),
             "choices": [{"index": 0, "delta": delta, "finish_reason": finish}] if delta is not None else []}
        if usage:
            c["usage"] = usage
        return f"data: {json.dumps(c)}\n\n"

    def gen():
        if "call" in d:
            name, args = d["call"]
            yield chunk({"role": "assistant", "tool_calls": [{"index": 0, "id": "call_x1", "type": "function", "function": {"name": name, "arguments": ""}}]})
            yield chunk({"tool_calls": [{"index": 0, "function": {"arguments": json.dumps(args)}}]})
            yield chunk({}, "tool_calls")
        else:
            for i in range(0, len(d["text"]), 10):
                yield chunk({"content": d["text"][i:i + 10]})
            yield chunk({}, "stop")
        yield chunk(None, usage={"prompt_tokens": 80, "completion_tokens": 20, "total_tokens": 100})
        yield "data: [DONE]\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.get("/v1/models")
async def models():
    return {"object": "list", "data": [{"id": m, "object": "model", "created": 0, "owned_by": "fake"} for m in
                                       ("gpt-fake-1", "gpt-fake-mini", "text-embedding-3-small", "whisper-1")]}


@app.post("/v1/audio/speech")
async def speech():
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * 1600)
    from fastapi.responses import Response

    return Response(buf.getvalue(), media_type="audio/wav")


@app.post("/v1/audio/transcriptions")
async def transcriptions():
    return {"text": "open terminal"}


class FakeOpenAI:
    def __init__(self) -> None:
        import uvicorn

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="error", lifespan="off"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def __enter__(self) -> "FakeOpenAI":
        self.thread.start()
        for _ in range(100):
            if self.server.started:
                break
            time.sleep(0.05)
        return self

    def __exit__(self, *exc) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=5)
