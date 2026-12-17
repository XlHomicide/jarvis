"""Performance audit: composes measurements that already exist elsewhere – ``collect_evidence``'s slow
tool-call signal (evolution/improvement.py, from the real ``agent_runs`` table) and the system monitor
(core/monitoring/monitor.py, sampled every 5 seconds since this process started) – with a reading of
*JARVIS's own* process (RSS, threads, open files), which neither of those gives on its own:
``collect_evidence`` has no process-level view, and ``memory_by_app`` groups by program name system-wide,
which would lump the JARVIS core process in with every other ``python3`` on the machine.

Memory-leak claims need a trend, not one sample: each run is recorded in evolution/history.py, and the next
run compares against the last few to say "rising / falling / stable", or "not enough data yet" rather than
guessing from a single number.
"""
from __future__ import annotations

import os

import psutil


def jarvis_process() -> dict:
    p = psutil.Process(os.getpid())
    with p.oneshot():
        mem = p.memory_info()
        return {"pid": p.pid, "rss_mb": round(mem.rss / 2**20, 1), "vms_mb": round(mem.vms / 2**20, 1),
                "threads": p.num_threads(), "open_files": len(p.open_files()) if hasattr(p, "open_files") else None,
                "cpu_percent": p.cpu_percent(interval=0.2), "create_time": p.create_time()}


def _trend(samples: list[float]) -> str:
    if len(samples) < 3:
        return "not enough data yet (need a few more audit runs)"
    first, last = sum(samples[:len(samples) // 2]) / (len(samples) // 2), sum(samples[-(len(samples) // 2):]) / (len(samples) // 2)
    if last > first * 1.15:
        return f"rising ({first:.0f} MB -> {last:.0f} MB across recent runs)"
    if last < first * 0.85:
        return f"falling ({first:.0f} MB -> {last:.0f} MB across recent runs)"
    return f"stable (~{last:.0f} MB across recent runs)"


def run() -> dict:
    from evolution import history, improvement

    proc = jarvis_process()
    ev = improvement.collect_evidence(include_dependencies=False)
    past = [h["details"]["rss_mb"] for h in history.recent(30, kind="analysis")
            if h.get("ref") == "performance_audit" and isinstance(h.get("details"), dict) and "rss_mb" in h["details"]]
    trend = _trend(past + [proc["rss_mb"]])

    try:
        from core.monitoring import monitor
        sys_snapshot = monitor.snapshot()
        services = [s for s in monitor.services("user") if "jarvis" in s["name"].lower()]
    except Exception as exc:
        sys_snapshot, services = {"error": str(exc)}, []

    slow_tools = [t for t in ev.get("agent_performance", []) if (t.get("avg_ms") or 0) > 1000][:10]
    report = {
        "jarvis_process": proc, "rss_trend": trend, "system": sys_snapshot, "jarvis_services": services,
        "slow_tool_calls_over_1s": slow_tools, "findings_summary": [],
    }
    if slow_tools:
        report["findings_summary"].append(f"{len(slow_tools)} tool(s) averaging over 1s – see slow_tool_calls_over_1s.")
    if trend.startswith("rising"):
        report["findings_summary"].append(f"JARVIS's own memory use looks like it's {trend} – worth watching, not yet conclusive.")
    if not report["findings_summary"]:
        report["findings_summary"].append("Nothing stands out right now.")
    history.record("analysis", "Performance audit: " + "; ".join(report["findings_summary"])[:280],
                   {"rss_mb": proc["rss_mb"], "threads": proc["threads"], "slow_tools": len(slow_tools)},
                   ref="performance_audit", outcome="completed")
    return report
