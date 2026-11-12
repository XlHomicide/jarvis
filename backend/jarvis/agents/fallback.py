"""Deterministic command router.

Used (1) as an instant *fast path* for unambiguous desktop commands such as
"open terminal" (no AI round-trip, ideal for voice), and (2) as the *offline
mode* when the OpenAI API is not configured or unreachable, so core laptop
control keeps working. All actions still go through the tool registry and
therefore the permission system.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from jarvis.ai.tools import ToolContext, ToolResult
from jarvis.services.files import human

if TYPE_CHECKING:  # pragma: no cover
    from jarvis.app_context import AppContext

FOLDERS = {"downloads": "~/Downloads", "download": "~/Downloads", "documents": "~/Documents", "desktop": "~/Desktop",
           "home": "~", "home folder": "~", "pictures": "~/Pictures", "music": "~/Music", "videos": "~/Videos",
           "trash": "trash:///"}
POLITE = re.compile(r"^(?:(?:hey|ok|okay)\s+)?(?:jarvis[,!.]?\s*)?(?:(?:could|can|would|will) you\s+|please\s+|kindly\s+)*", re.I)
TRAILING = re.compile(r"[\s,.!?]*(?:please|for me|now|thanks|thank you|jarvis)?[\s,.!?]*$", re.I)


@dataclass
class RouteResult:
    handled: bool
    reply: str = ""
    actions: list[dict[str, Any]] = field(default_factory=list)
    intent: str = ""


def _clean(text: str) -> str:
    t = text.strip()
    t = POLITE.sub("", t)
    t = TRAILING.sub("", t)
    return t.strip()


def _greeting() -> str:
    h = datetime.now().hour
    return "Good morning" if h < 12 else ("Good afternoon" if h < 18 else "Good evening")


class FallbackRouter:
    def __init__(self, app: "AppContext"):
        self.app = app

    async def _call(self, ctx: ToolContext, name: str, args: dict[str, Any], actions: list[dict[str, Any]]) -> ToolResult:
        res = await self.app.tools.execute(name, args, ctx)
        actions.append({"tool": name, "ok": res.ok, "summary": res.summary, "error": res.error, "verified": res.verified})
        return res

    # ----------------------------------------------------------- targets
    def _classify_target(self, raw: str) -> tuple[str, str]:
        t = raw.strip().strip(".")
        low = re.sub(r"^(the|my|a|an)\s+", "", t.lower()).strip()
        low = re.sub(r"\s+(app|application)$", "", low)
        if re.match(r"^(https?://|www\.)", low) or re.match(r"^[a-z0-9\-]+\.(com|org|net|io|dev|co\.uk|uk|ai)(/.*)?$", low):
            url = t if t.lower().startswith("http") else f"https://{t}"
            return "url", url
        if t.startswith(("/", "~", "./")):
            return "path", t
        folder = re.sub(r"\s+(folder|directory|dir)$", "", low)
        if folder in FOLDERS:
            return "path", FOLDERS[folder]
        proj_name = re.sub(r"\s+(project|repo|repository|codebase|folder|directory)$", "", low)
        proj = self.app.projects.get(proj_name) if proj_name else None
        if proj and (low.endswith(("project", "repo", "repository", "codebase", "folder")) or not self.app.desktop.resolve_app(low, {})):
            return "project", proj["name"]
        return "app", low

    # ------------------------------------------------------------ routes
    async def try_fast_path(self, text: str, ctx: ToolContext) -> RouteResult:
        t = _clean(text)
        m = re.match(r"^(?:open|launch|start up|fire up|bring up|load)\s+(.+)$", t, re.I)
        if m and not re.search(r"\b(and then|then|fix|check|why|after|if|install|update|so that|which|find)\b", m.group(1), re.I):
            targets = [x for x in re.split(r"\s*(?:,|\band\b|&)\s*", m.group(1)) if x.strip()]
            if 0 < len(targets) <= 4:
                classified = [self._classify_target(x) for x in targets]
                ok = all(kind != "app" or self.app.desktop.resolve_app(val, self.app.settings.current.desktop.app_aliases)
                         for kind, val in classified)
                if ok and self.app.desktop.info.backend != "none":
                    return await self._open_many(classified, ctx)
        if re.fullmatch(r"(?:take\s+)?(?:a\s+)?screenshot", t, re.I):
            return await self._screenshot(ctx)
        if re.fullmatch(r"what(?:'s| is) the time|what time is it|time", t, re.I):
            return RouteResult(True, f"It's {datetime.now().strftime('%H:%M')}.", intent="time")
        return RouteResult(False)

    async def handle(self, text: str, ctx: ToolContext, reason: str = "") -> RouteResult:
        fast = await self.try_fast_path(text, ctx)
        if fast.handled:
            return fast
        t = _clean(text)
        low = t.lower()
        actions: list[dict[str, Any]] = []
        prefix = ""

        if re.match(r"^(good (morning|afternoon|evening|day)|hello|hi|hey|greetings|evening|morning)\b", low) or low in ("jarvis", "you there", "are you there"):
            snap = self.app.monitor.snapshot()
            root = next((d for d in snap["disks"] if d["mount"] == "/"), None)
            issues = []
            if root and root["percent"] > 90:
                issues.append(f"the main disk is {root['percent']}% full")
            if snap["memory"]["percent"] > 90:
                issues.append(f"memory is at {snap['memory']['percent']}%")
            status = "All systems are operational." if not issues else "One thing needs attention: " + "; ".join(issues) + "."
            return RouteResult(True, f"{_greeting()}. {status}" + (f"\n\n_{reason}_" if reason else ""), intent="greeting")

        if re.search(r"\b(emergency stop|stop everything|abort everything|halt all)\b", low):
            r = await self.app.emergency_stop("voice/chat command")
            return RouteResult(True, f"Emergency stop engaged. {r['cancelled_tasks']} task(s) cancelled and "
                                     f"{r['killed_commands']} command(s) terminated.", intent="emergency")

        m = re.match(r"^(close|quit|exit|kill)\s+(.+)$", low)
        if m:
            force = m.group(1) == "kill"
            res = await self._call(ctx, "close_application", {"name": m.group(2), "force": force}, actions)
            return RouteResult(True, res.summary if res.ok else f"I couldn't close it: {res.error}", actions, "close")

        m = re.match(r"^(?:switch to|focus|go to|show me)\s+(.+)$", low)
        if m and not re.search(r"\b(storage|disk|space|ram|memory)\b", low):
            res = await self._call(ctx, "window_action", {"window": m.group(1), "action": "focus"}, actions)
            return RouteResult(True, f"Switched to {m.group(1)}." if res.ok else res.error, actions, "focus")

        m = re.match(r"^(minimi[sz]e|maximi[sz]e)\s+(.+)$", low)
        if m:
            action = "minimize" if m.group(1).startswith("minim") else "maximize"
            res = await self._call(ctx, "window_action", {"window": m.group(2), "action": action}, actions)
            return RouteResult(True, "Done." if res.ok else res.error, actions, action)

        m = re.match(r"^(start|stop|restart|reboot)\s+(?:the\s+|my\s+)?(.+?)(?:\s+bot)?$", low)
        if m:
            bot = self.app.bots.get(m.group(2))
            if bot:
                tool = {"start": "start_bot", "stop": "stop_bot", "restart": "restart_bot", "reboot": "restart_bot"}[m.group(1)]
                res = await self._call(ctx, tool, {"bot": bot["name"]}, actions)
                return RouteResult(True, res.summary if res.ok else f"That didn't work: {res.error}", actions, "bot_control")

        if re.match(r"^(open|launch|start|run)\s+", low):
            m = re.match(r"^(?:open|launch|start|run)\s+(.+)$", t, re.I)
            targets = [x for x in re.split(r"\s*(?:,|\band\b|&)\s*", m.group(1)) if x.strip()] if m else []
            if targets:
                return await self._open_many([self._classify_target(x) for x in targets], ctx)

        if re.search(r"\b(taking up|filling|eating|using up|using all|what'?s using)\b.*\b(storage|space|disk)\b", low) or \
                re.search(r"\bwhat('?s| is) (taking|using) (up )?(my )?(storage|space|disk)", low):
            res = await self._call(ctx, "directory_sizes", {"path": "~", "depth": 1, "limit": 10}, actions)
            if not res.ok:
                return RouteResult(True, res.error, actions, "storage_usage")
            rows = res.data["entries"][:8]
            lines = "\n".join(f"| `{r['path']}` | {r['size_human']} | {r['percent']}% |" for r in rows)
            return RouteResult(True, f"Your home folder uses **{res.data['total_human']}**. Largest folders:\n\n| Folder | Size | Share |\n|---|---|---|\n{lines}\n\n"
                                     "Ask me for a *storage report* and I'll prepare a cleanup proposal — nothing is deleted without your approval.",
                               actions, "storage_usage")

        if re.search(r"\b(storage report|cleanup report|clean ?up (proposal|report))\b", low):
            res = await self._call(ctx, "storage_report", {}, actions)
            return RouteResult(True, res.summary if res.ok else res.error, actions, "storage_report")

        if re.search(r"\b(how much|what'?s my|check|free|left|remaining)\b.*\b(storage|disk|space)\b|\b(disk|storage) (space|usage)\b", low):
            if "usb" in low:
                res = await self._call(ctx, "usb_storage", {}, actions)
                return RouteResult(True, self._fmt_usb(res), actions, "usb")
            res = await self._call(ctx, "disk_usage", {}, actions)
            if not res.ok:
                return RouteResult(True, res.error, actions, "disk")
            rows = res.data["filesystems"]
            lines = "\n".join(f"| `{r['mount']}` | {r['free']} | {r['total']} | {r['percent_used']}% |" for r in rows)
            return RouteResult(True, f"You have {res.summary}.\n\n| Mount | Free | Size | Used |\n|---|---|---|---|\n{lines}", actions, "disk")

        if "usb" in low:
            res = await self._call(ctx, "usb_storage", {}, actions)
            return RouteResult(True, self._fmt_usb(res), actions, "usb")

        if re.search(r"\b(ram|memory)\b", low) and re.search(r"\b(most|using|hog|top|which|what)\b", low):
            res = await self._call(ctx, "top_processes", {"sort_by": "memory", "limit": 8}, actions)
            rows = res.data or []
            lines = "\n".join(f"| {r['name']} | {r['pid']} | {r['rss_h']} |" for r in rows)
            return RouteResult(True, f"Top memory users:\n\n| Process | PID | Memory |\n|---|---|---|\n{lines}", actions, "memory")

        if re.search(r"\bcpu\b", low) and re.search(r"\b(most|using|hog|top|which|what)\b", low):
            res = await self._call(ctx, "top_processes", {"sort_by": "cpu", "limit": 8}, actions)
            rows = res.data or []
            lines = "\n".join(f"| {r['name']} | {r['pid']} | {r['cpu']}% |" for r in rows)
            return RouteResult(True, f"Top CPU users:\n\n| Process | PID | CPU |\n|---|---|---|\n{lines}", actions, "cpu")

        if re.search(r"\b(slow|sluggish|laggy|lagging)\b", low):
            res = await self._call(ctx, "diagnose_slowness", {}, actions)
            items = "\n".join(f"- **{f['area']}**: {f['detail']}" for f in res.data["findings"])
            return RouteResult(True, f"Here's what I found:\n\n{items}", actions, "slow")

        if re.search(r"\bbots?\b", low) and re.search(r"\b(check|status|running|online|which|all|how)\b", low):
            res = await self._call(ctx, "check_all_bots", {}, actions)
            rows = res.data or []
            if not rows:
                return RouteResult(True, res.summary, actions, "bots")
            lines = "\n".join(f"| {r['name']} | {r['state']} | {r.get('mode', '')} |" for r in rows)
            return RouteResult(True, f"Bot status (verified):\n\n| Bot | State | Control |\n|---|---|---|\n{lines}", actions, "bots")

        if re.search(r"\bdocker\b|\bcontainers?\b", low):
            res = await self._call(ctx, "docker_status", {}, actions)
            if not res.ok:
                return RouteResult(True, f"Docker check failed: {res.error}", actions, "docker")
            rows = res.data["containers"]
            lines = "\n".join(f"| {c['name']} | {c['state']} | {c['status']} |" for c in rows) or "| (none) | | |"
            return RouteResult(True, f"{res.summary}.\n\n| Container | State | Status |\n|---|---|---|\n{lines}", actions, "docker")

        if re.search(r"\b(duplicate|old|copies of|versions of)\b.*\b(folders?|versions?|updates?|copies|projects?)\b", low):
            m = re.search(r"\b(jarvis|omnix|psn\w*|royaldee|[a-z0-9_-]{3,})\b(?=\s+(folders?|updates?|versions?|copies|projects?))", low)
            name = m.group(1) if m and m.group(1) not in ("duplicate", "old", "all", "the", "my") else ""
            res = await self._call(ctx, "find_project_versions", {"name": name}, actions)
            groups = res.data["groups"] if res.ok else []
            if not groups:
                return RouteResult(True, "I didn't find duplicate project versions.", actions, "versions")
            out = []
            for g in groups[:5]:
                out.append(f"**{g['name']}** — {len(g['versions'])} copies, {g['total_human']}")
                out += [f"- `{v['path']}` · {v['size_human']} · modified {v['modified']}" + (" · **in use**" if v['in_use'] else "")
                        for v in g["versions"][:8]]
            return RouteResult(True, "\n".join(out) + "\n\nNothing has been deleted.", actions, "versions")

        if re.search(r"\b(clean ?up|organi[sz]e|tidy)\b.*\bdownloads?\b", low):
            res = await self._call(ctx, "plan_organize_folder", {"folder": "~/Downloads"}, actions)
            return RouteResult(True, (res.summary + ". Say 'apply the Downloads organisation' to sort them (nothing is deleted).")
                               if res.ok else res.error, actions, "organize")

        if re.search(r"\bapply\b.*\bdownloads?\b.*\borgani[sz]", low):
            res = await self._call(ctx, "apply_organize_folder", {"folder": "~/Downloads"}, actions)
            return RouteResult(True, res.summary if res.ok else res.error, actions, "organize")

        if re.search(r"\b(report|inspect (all )?(my )?projects|broken applications|health check)\b", low):
            res = await self._call(ctx, "system_report", {}, actions)
            d = res.data or {}
            issues = d.get("issues", [])
            body = "\n".join(f"- {i}" for i in issues) or "- No issues detected."
            return RouteResult(True, f"**System report** ({d.get('generated')}):\n\n{body}\n\n"
                                     f"Projects checked: {len(d.get('projects', []))} · Bots: {len(d.get('bots', []))}", actions, "report")

        m = re.match(r"^remember(?: that)?\s+(.+)$", t, re.I)
        if m:
            res = await self._call(ctx, "remember", {"content": m.group(1)}, actions)
            return RouteResult(True, "Noted — I'll remember that." if res.ok else res.error, actions, "remember")

        if re.search(r"\b(status|system status|how are (you|things)|diagnostics|systems? check)\b", low):
            res = await self._call(ctx, "system_status", {}, actions)
            return RouteResult(True, f"Systems report: {res.summary}.", actions, "status")

        if re.search(r"\btime\b|\bdate\b|\bwhat day\b", low):
            res = await self._call(ctx, "get_time", {}, actions)
            return RouteResult(True, f"It's {res.summary}.", actions, "time")

        return RouteResult(False, reply=prefix)

    async def _open_many(self, classified: list[tuple[str, str]], ctx: ToolContext) -> RouteResult:
        actions: list[dict[str, Any]] = []
        replies = []
        for kind, val in classified:
            if kind in ("url", "path"):
                res = await self._call(ctx, "open_path", {"target": val}, actions)
                label = val
            elif kind == "project":
                res = await self._call(ctx, "open_project", {"project": val}, actions)
                label = f"the {val} project"
            else:
                res = await self._call(ctx, "launch_application", {"name": val}, actions)
                label = res.data.get("app", val) if isinstance(res.data, dict) else val
            if res.ok:
                replies.append(res.summary or f"{label} is open.")
            else:
                sugg = ""
                if isinstance(res.data, dict) and res.data.get("suggestions"):
                    sugg = " Did you mean: " + ", ".join(res.data["suggestions"][:3]) + "?"
                replies.append(f"I couldn't open {label}: {res.error}{sugg}")
        return RouteResult(True, " ".join(replies), actions, "open")

    async def _screenshot(self, ctx: ToolContext) -> RouteResult:
        actions: list[dict[str, Any]] = []
        res = await self._call(ctx, "take_screenshot", {}, actions)
        return RouteResult(True, f"Screenshot saved to `{res.data.get('path')}`." if res.ok else f"Screenshot failed: {res.error}",
                           actions, "screenshot")

    @staticmethod
    def _fmt_usb(res: ToolResult) -> str:
        if not res.ok:
            return res.error
        devs = res.data["devices"]
        pers = res.data["persistence"]
        if not devs and not pers.get("mounts"):
            return "No removable drives are connected."
        lines = [f"| {d.get('label') or d['name']} | {d.get('mount') or '(not mounted)'} | {d['size_h']} | "
                 f"{d.get('free_h', '—')} | {str(d.get('percent', '—')) + '%' if d.get('percent') is not None else '—'} |" for d in devs]
        out = "| Device | Mount | Size | Free | Used |\n|---|---|---|---|---|\n" + "\n".join(lines) if lines else ""
        if pers.get("mounts"):
            out += "\n\n**Persistence:** " + "; ".join(f"{m['mount']} {human(m.get('free', 0))} free ({m.get('percent', '?')}% used)"
                                                     for m in pers["mounts"])
        return out.strip()


def offline_help(reason: str) -> str:
    return (f"{reason}\n\nI can still handle direct commands offline, for example: *open terminal*, *open Discord and my Omnix "
            "project*, *how much space do I have left*, *what's using the most RAM*, *check all my bots*, *restart Omnix*, "
            "*find duplicate JARVIS folders*, *take a screenshot*, *system report*.")
