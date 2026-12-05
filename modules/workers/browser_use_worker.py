"""Browser Use worker (browser-use 1.x) – runs one browser task and prints a JSON report on the last stdout line.

Runs inside the module's bubblewrap sandbox (see modules/browser_use.py).
Input (stdin JSON): task, model, max_steps, timeout, allowed_domains, headless, executable, profile_dir,
                    workspace (the agent's working dir; downloads land in workspace/downloads),
                    files (copies of permitted upload files, inside the workspace), mode ("read" | "interact").
The OpenAI key comes from the OPENAI_API_KEY environment variable (never argv).
"""
import asyncio
import json
import os
import re
import sys
import traceback

READ_RULES = ("\n\nRules: this is a READ-ONLY task. Navigate and extract information only. Do not submit forms, "
              "log in, post, buy, send messages or change anything on any website.")
URL_RE = re.compile(r"https?://[^\s'\"<>)\]]+")


def _steps(messages) -> tuple[list[dict], list[str]]:
    """Summarise the agent's actions (1.x: each step is one Python cell) from the pydantic-ai transcript."""
    steps, urls = [], []
    for msg in messages or []:
        for part in getattr(msg, "parts", []) or []:
            kind = getattr(part, "part_kind", "")
            if kind == "tool-call":
                args = getattr(part, "args", "")
                code = args.get("code", args) if isinstance(args, dict) else args
                code = code if isinstance(code, str) else json.dumps(code, default=str)
                steps.append({"step": len(steps) + 1, "tool": getattr(part, "tool_name", ""), "action": code[:400]})
                urls += URL_RE.findall(code)
            elif kind == "tool-return" and steps:
                content = str(getattr(part, "content", ""))
                steps[-1]["result"] = content[:300]
                if "Error" in content[:200] or "Traceback" in content[:200]:
                    steps[-1]["error"] = content[:400]
    seen = []
    for u in urls:
        if u not in seen:
            seen.append(u)
    return steps, seen


async def main(job):
    os.makedirs("/tmp/bh", mode=0o700, exist_ok=True)
    from browser_use import Agent, Browser
    from browser_use.llm import ChatOpenAI
    # 'chromium' = launch the local Chromium. (A bare Browser() is a browser-use *cloud* browser: never used.)
    browser = Browser("chromium", executable_path=job.get("executable"), headless=job.get("headless", True),
                      user_data_dir=job["profile_dir"], allowed_domains=job.get("allowed_domains") or None)
    task = job["task"] + (READ_RULES if job.get("mode", "read") == "read" else "")
    if job.get("files"):
        task += "\n\nFiles you may upload (already in your workspace): " + ", ".join(job["files"])
    agent = Agent(task=task, llm=ChatOpenAI(model=job.get("model") or "gpt-4.1-mini"), browser=browser,
                  workspace=job["workspace"], judge=False)
    try:
        h = await agent.run(max_steps=int(job.get("max_steps", 20)), timeout=float(job.get("timeout", 570)))
    finally:
        try:
            await browser.kill()
        except Exception:
            pass
    steps, urls = _steps(getattr(h, "messages", []))
    return {"ok": True, "status": h.status, "done": h.is_done(), "success": h.is_successful(),
            "result": h.final_result(), "partial": None if h.is_done() else str(h.partial)[:1000] if h.partial else None,
            "steps": steps[-30:], "urls": urls[:20], "errors": [e[:400] for e in h.errors() if e],
            "n_steps": h.number_of_steps(), "seconds": round(h.total_duration_seconds(), 1),
            "cost_usd": h.cost_usd, "downloads": [str(p) for p in (h.downloads or [])]}


if __name__ == "__main__":
    job = json.loads(sys.stdin.read())
    try:
        out = asyncio.run(main(job))
    except Exception as exc:
        out = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc()[-1500:]}
    print("\n" + json.dumps(out, default=str))
