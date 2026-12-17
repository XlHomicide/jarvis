"""Background scheduler for the JARVIS core (runs whether or not a GUI is open).

Jobs: metric sampling, reminders, morning briefing, daily summary, update checks,
market watchlist, calendar sync, recycle-bin housekeeping and DB backups.
Each job is isolated – a failure is logged and retried on the next tick.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime

from backend.services import kv

log = logging.getLogger("jarvis.scheduler")


class Scheduler:
    def __init__(self) -> None:
        self._last: dict[str, float] = {}
        self._daily: dict[str, str] = {}
        self._task: asyncio.Task | None = None
        self.started_at = time.time()
        self.job_status: dict[str, dict] = {}
        self._auto: asyncio.Task | None = None          # one automation tick at a time (file triggers keep state)

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="jarvis-scheduler")
        import os
        if os.environ.get("JARVIS_SANDBOX") != "1":      # Serious Mode build missions carry on after a restart (overnight)
            try:
                from core import serious_builds
                serious_builds.resume_all()
            except Exception as exc:
                print(f"serious build resume failed: {exc}")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    def _every(self, name: str, seconds: float) -> bool:
        if time.time() - self._last.get(name, 0) >= seconds:
            self._last[name] = time.time()
            return True
        return False

    def _daily_at(self, name: str, hhmm: str) -> bool:
        today = datetime.now().strftime("%Y-%m-%d")
        if self._daily.get(name) == today:
            return False
        try:
            h, m = (int(x) for x in hhmm.split(":"))
        except ValueError:
            return False
        nowdt = datetime.now()
        if (nowdt.hour, nowdt.minute) >= (h, m) and (nowdt.hour * 60 + nowdt.minute) - (h * 60 + m) < 90:
            self._daily[name] = today
            return True
        return False

    async def _run(self, name: str, fn, *args) -> None:
        t0 = time.time()
        try:
            await asyncio.to_thread(fn, *args)
            self.job_status[name] = {"last_run": t0, "ok": True, "ms": int((time.time() - t0) * 1000)}
        except Exception as exc:
            log.exception("job %s failed", name)
            self.job_status[name] = {"last_run": t0, "ok": False, "error": str(exc)}

    async def _loop(self) -> None:
        from backend.integrations import info
        from backend.services import briefing, personal
        from core.computer_control import files
        from core.monitoring import monitor
        from database.db import db
        from updater.manager import updater

        await asyncio.sleep(2)
        while True:
            try:
                if self._every("metrics", 5):
                    await self._run("metrics", monitor.sample_and_store)
                if self._every("automations", 15) and not (self._auto and not self._auto.done()):
                    from core import automations
                    self._auto = asyncio.create_task(self._run("automations", automations.tick))
                if self._every("workflows", 15):
                    from core import workflows
                    await self._run("workflows", workflows.tick)
                if self._every("reminders", 15):
                    await self._run("reminders", self._deliver_reminders)
                if kv.get("briefing_enabled", True) and self._daily_at("briefing", kv.get("briefing_time", "07:30")):
                    asyncio.create_task(self._run("briefing", briefing.deliver))
                if self._daily_at("daily_summary", kv.get("summary_time", "21:00")):
                    await self._run("daily_summary", briefing.daily_summary)
                if kv.get("auto_check_updates", True) and self._every("updates", 6 * 3600):
                    asyncio.create_task(self._run("updates", self._check_updates))
                if self._every("watchlist", 15 * 60):
                    asyncio.create_task(self._run("watchlist", info.check_watchlist))
                if kv.get("calendar_ics_urls") and self._every("calendar", 30 * 60):
                    asyncio.create_task(self._run("calendar", personal.sync_ics, kv.get("calendar_ics_urls")))
                if self._every("capabilities", 3600):
                    asyncio.create_task(self._run("capabilities", self._evolution_hourly))
                if self._every("maintenance", 24 * 3600):
                    asyncio.create_task(self._run("maintenance", self._maintenance))
                if self._every("hunt", 30):
                    asyncio.create_task(self._run("hunt", self._tick_hunt))
                if self._every("housekeeping", 24 * 3600):
                    await self._run("housekeeping", lambda: (files.empty_recycle(30), db.backup(), _prune_backups()))
            except Exception:
                log.exception("scheduler tick failed")
            await asyncio.sleep(1)

    def _deliver_reminders(self) -> None:
        from backend.services import personal
        from backend.services.notifications import notify
        for r in personal.due_reminders():
            notify("Reminder", r["text"], level="warning", category="reminder", call=r["channel"] == "call")
            if r["channel"] in ("speak", "call"):
                try:
                    from voice.fish_audio import speak_anywhere
                    speak_anywhere(f"Reminder: {r['text']}")
                except Exception as exc:
                    log.warning("could not speak reminder: %s", exc)
            personal.mark_reminder_delivered(r)

    def _check_updates(self) -> None:
        from backend.services.notifications import notify
        from evolution import autonomy
        from updater.manager import policy, updater
        st = updater.status()
        if not st.get("available"):
            return
        pol = policy()
        if pol == "auto" and st["channel"] == "stable" and autonomy.mode() == 3:
            res = updater.apply(st["target"])
            notify("JARVIS updated" if res.get("ok") else "Automatic update failed",
                   f"{st['target']}: " + ("applied, verifying after restart" if res.get("ok") else res.get("error", "")),
                   level="info" if res.get("ok") else "warning", category="updates")
            return
        notify("Update available", f"{st['behind']} new commit(s) on the {st['channel']} channel ({st['target']}). "
               "Review in Evolution → Updates.", category="updates")

    def _evolution_hourly(self) -> None:
        """Keep the capability registry truthful and catch tampered extensions."""
        from backend.services.notifications import notify
        from evolution import capabilities, extensions, history, improvement
        improvement.revisit_due()
        for e in extensions.installed():
            if e["status"] == "installed" and not e["integrity_ok"]:
                extensions.set_enabled(e["id"], False)
                history.record("bug", f"Extension {e['id']} disabled: files changed since installation",
                               ref=e["id"], outcome="disabled")
                notify("Extension disabled", f"{e['name']} failed its integrity check and was disabled.",
                       level="warning", category="security")
        try:
            from modules import manager as modmgr
            for problem in modmgr.watch():
                history.record("bug", f"Module stopped working: {problem}", ref="modules", outcome="unavailable")
                notify("Module unavailable", problem, level="warning", category="system")
            if self._every("module_updates", 24 * 3600):
                ups = [u for u in modmgr.check_updates() if u["update_available"]]
                if ups:
                    notify("Module updates available", ", ".join(f"{u['id']} {u['installed']} → {u['latest']}" for u in ups),
                           level="info", category="updates")
        except Exception as exc:
            log.warning("module watch failed: %s", exc)
        capabilities.discover()

    def _tick_hunt(self) -> None:
        """Advance an active overnight error hunt by at most one cycle (evolution/overnight.py). A no-op
        when nothing is running, not due yet, or outside the configured maintenance window."""
        from evolution import overnight
        overnight.tick()

    def _maintenance(self) -> None:
        """Low-risk maintenance – only in autonomy modes 3 and 4, and only inside the configured
        maintenance window (unset = always allowed, unchanged from before that setting existed)."""
        from evolution import autonomy, history, testing
        if not autonomy.policy()["maintenance"]:
            return
        in_window, _ = autonomy.in_maintenance_window()
        if not in_window:
            return
        from backend.services.notifications import notify
        from diagnostics import engine as diag
        from updater.manager import updater
        report = diag.run()
        deps = updater.check_dependencies()
        t0 = time.time()
        run = testing.record_run("jarvis-core", "core", [testing.run_core_suite()], t0)
        failing = [{"key": k, **c} for k, c in report["results"].items() if c.get("status") == "error"]
        history.record("analysis", "Scheduled maintenance", {"diagnostics_failed": [c.get("key") for c in failing],
                       "deps_consistent": deps["consistent"], "outdated": len(deps["outdated"]),
                       "core_tests": run["passed"]}, outcome="completed")
        if failing or not run["passed"] or not deps["consistent"]:
            notify("Maintenance found problems", f"{len(failing)} diagnostic issue(s); core tests "
                   f"{'passed' if run['passed'] else 'FAILED'}; dependencies {'ok' if deps['consistent'] else 'inconsistent'}.",
                   level="warning", category="maintenance")


def _prune_backups(keep: int = 14) -> None:
    from core.config import settings
    files = sorted(settings.backup_dir.glob("jarvis-*.db"))
    for f in files[:-keep]:
        f.unlink(missing_ok=True)


scheduler = Scheduler()
