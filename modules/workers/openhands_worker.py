"""OpenHands worker – runs one OpenHands (Software Agent SDK) task in a workspace; JSON report on the last line.

Started by JARVIS inside a bubblewrap sandbox. Input (stdin JSON): workspace, task, model, max_iterations.
OPENAI_API_KEY comes from the environment and is removed before the agent's tools start, so commands the
agent runs cannot read it.
"""
import json
import os
import sys
import time
import traceback


def check():
    import openhands.sdk  # noqa: F401
    from openhands.tools.file_editor import FileEditorTool  # noqa: F401
    from openhands.tools.terminal import TerminalTool  # noqa: F401
    import importlib.metadata as md
    print(json.dumps({"ok": True, "sdk": md.version("openhands-sdk"), "tools": md.version("openhands-tools")}))


def run(job):
    from pydantic import SecretStr
    from openhands.sdk import LLM, Agent, Conversation, Tool
    from openhands.sdk.event import ActionEvent, MessageEvent, ObservationEvent, AgentErrorEvent
    from openhands.tools.file_editor import FileEditorTool
    from openhands.tools.task_tracker import TaskTrackerTool
    from openhands.tools.terminal import TerminalTool

    key = os.environ.pop("OPENAI_API_KEY", "")
    llm = LLM(model="openai/" + job.get("model", "gpt-4.1"), api_key=SecretStr(key), usage_id="jarvis-openhands")
    agent = Agent(llm=llm, tools=[Tool(name=TerminalTool.name), Tool(name=FileEditorTool.name), Tool(name=TaskTrackerTool.name)])
    steps, final = [], None
    t0 = time.time()

    def cb(ev):
        nonlocal final
        if isinstance(ev, ActionEvent):
            a = ev.action.model_dump(exclude_none=True) if ev.action else {}
            brief = a.get("command") or a.get("path") or ""
            steps.append({"tool": ev.tool_name, "detail": str(brief)[:300], "thought": " ".join(
                t.text for t in (ev.thought or []) if hasattr(t, "text"))[:300]})
        elif isinstance(ev, ObservationEvent) and steps:
            txt = str(getattr(ev.observation, "text", "") or ev.observation)[:400]
            steps[-1]["result"] = txt
        elif isinstance(ev, AgentErrorEvent):
            steps.append({"tool": "error", "detail": str(ev.error)[:400]})
        elif isinstance(ev, MessageEvent) and ev.source == "agent":
            final = " ".join(getattr(c, "text", "") for c in ev.llm_message.content)

    conv = Conversation(agent=agent, workspace=job["workspace"], callbacks=[cb],
                        max_iteration_per_run=int(job.get("max_iterations", 40)), visualizer=None)
    conv.send_message(job["task"])
    conv.run()
    status = str(getattr(conv.state, "execution_status", "") or getattr(conv.state, "agent_status", ""))
    cost = None
    try:
        cost = llm.metrics.accumulated_cost
    except Exception:
        pass
    return {"ok": True, "status": status, "final": final, "steps": steps[-80:], "n_steps": len(steps),
            "seconds": round(time.time() - t0, 1), "cost_usd": cost}


if __name__ == "__main__":
    if "--check" in sys.argv:
        check()
        sys.exit(0)
    job = json.loads(sys.stdin.read())
    try:
        out = run(job)
    except Exception as exc:
        out = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc()[-2000:]}
    print("\n" + json.dumps(out, default=str))
