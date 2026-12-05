"""System Uptime & Load – reference extension for the JARVIS Extension SDK."""


def _human(seconds: float) -> str:
    seconds = int(seconds)
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    parts = [f"{days}d"] if days else []
    if hours or days:
        parts.append(f"{hours}h")
    parts.append(f"{minutes}m")
    return " ".join(parts)


def verdict(cpu: float, mem: float, disk: float) -> str:
    worst = max(cpu, mem, disk)
    if worst >= 90:
        return "critical"
    if worst >= 75:
        return "busy"
    return "healthy"


def register(api):
    @api.tool("uptime_report", "Report computer uptime, CPU/memory/disk load and a health verdict.", risk="safe")
    def uptime_report(args):
        snap = api.system_snapshot()
        cpu = float(snap.get("cpu", 0) or 0)
        mem = float((snap.get("memory") or snap.get("mem") or {}).get("percent", 0) or 0)
        disk = float((snap.get("disk") or {}).get("percent", 0) or 0)
        up = snap.get("uptime_s") or snap.get("uptime") or 0
        return {"uptime": _human(up) if up else "unknown", "uptime_seconds": int(up or 0),
                "cpu_percent": cpu, "memory_percent": mem, "disk_percent": disk,
                "verdict": verdict(cpu, mem, disk)}
