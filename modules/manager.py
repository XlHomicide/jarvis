"""Central module manager: registry of adapters, health cache, gated tools, lifecycle jobs, audit."""
from __future__ import annotations

import threading
import time
import traceback
import uuid
from typing import Any, Callable

from core.events import bus
from core.orchestration.registry import registry
from modules.base import Module, ModuleError, log

HEALTH_TTL = 60


class ModuleManager:
    def __init__(self) -> None:
        self.modules: dict[str, Module] = {}
        self._health: dict[str, dict] = {}
        self._refreshing: set[str] = set()
        self._deep: dict[str, tuple[float, bool, str]] = {}   # last expensive connection check per module
        self._lock = threading.Lock()
        self.jobs: dict[str, dict] = {}
        self.duplicates: dict[str, int] = {}      # module id -> times registered again (audit)

    def register(self, mod: Module) -> Module:
        if mod.id in self.modules:
            self.duplicates[mod.id] = self.duplicates.get(mod.id, 0) + 1
        self.modules[mod.id] = mod
        registry.agent(mod.agent, f"{mod.name} module", mod.description)
        return mod

    def get(self, mid: str) -> Module:
        if mid not in self.modules:
            raise KeyError(f"Unknown module '{mid}'. Known: {', '.join(self.modules)}")
        return self.modules[mid]

    # ------------------------------------------------------------- health
    def health(self, mid: str, refresh: bool = False, deep: bool | None = None) -> dict:
        """``refresh``: re-check now. ``deep`` (default = refresh): also rerun expensive connection checks
        (modules with deep_check_ttl) instead of reusing their recent result."""
        m = self.get(mid)
        cached = self._health.get(mid)
        if not cached and not refresh and mid in self._refreshing:
            # first check after startup still running: report "checking" (not operational) rather than block a chat
            return {"id": mid, "enabled": m.enabled, "checked_at": 0, "operational": False, "status": "checking",
                    "connected": False, "connected_detail": "first health check still running", "error": None}
        if cached and not refresh:
            if time.time() - cached["checked_at"] >= HEALTH_TTL:
                # stale: answer with the last real result now and re-check in the background. Some checks are slow
                # (Browser Use starts a browser, ~17 s) and must never hold up a chat reply.
                self._refresh_async(mid)
            return cached
        return self._check(mid, m, deep=refresh if deep is None else deep)

    def _refresh_async(self, mid: str) -> None:
        import threading
        with self._lock:
            if mid in self._refreshing:
                return
            self._refreshing.add(mid)

        def run():
            try:
                self._check(mid, self.get(mid))
            except Exception as exc:  # never let a background check crash anything
                log.warning("background health check %s failed: %s", mid, exc)
            finally:
                with self._lock:
                    self._refreshing.discard(mid)
        threading.Thread(target=run, name=f"health-{mid}", daemon=True).start()

    def warm(self, deep_delay: float = 90) -> None:
        """At startup: check every module in the background, so the first chat finds results ready. Modules whose
        check starts the real tool (Browser Use launches Chromium) wait ``deep_delay`` s, so their heavy disk reads
        do not stall JARVIS's first replies and speech; until then they report "checking" and are not offered."""
        import threading
        cheap = [mid for mid, m in self.modules.items() if not m.deep_check_ttl]
        heavy = [mid for mid, m in self.modules.items() if m.deep_check_ttl]
        for mid in cheap:
            self._refresh_async(mid)
        with self._lock:
            self._refreshing.update(heavy)        # report "checking" (not operational) until checked

        def later():
            time.sleep(deep_delay)
            for mid in heavy:
                with self._lock:
                    self._refreshing.discard(mid)
                self._refresh_async(mid)
        threading.Thread(target=later, name="health-warm-heavy", daemon=True).start()

    def _connection(self, mid: str, m: Module, deep: bool) -> tuple[bool, str]:
        prev = self._deep.get(mid)
        if m.deep_check_ttl and not deep and prev and time.time() - prev[0] < m.deep_check_ttl:
            return prev[1], prev[2] + f" (verified {int((time.time() - prev[0]) / 60)} min ago)"
        ok, detail = m.check_connection()
        if m.deep_check_ttl:
            self._deep[mid] = (time.time(), ok, detail)
        return ok, detail

    def _check(self, mid: str, m: Module, deep: bool = False) -> dict:
        h: dict[str, Any] = {"id": mid, "enabled": m.enabled, "checked_at": time.time()}
        t0 = time.time()
        try:
            h["installed"], h["installed_detail"] = m.check_installed()
            h["configured"], h["configured_detail"] = m.check_configured()
            h["running"], h["running_detail"] = m.check_running() if h["installed"] else (False, "not installed")
            if h["installed"] and h["configured"] and h["running"] is not False:
                h["connected"], h["connected_detail"] = self._connection(mid, m, deep)
            else:
                h["connected"], h["connected_detail"] = False, "not checked: " + (
                    h["installed_detail"] if not h["installed"] else h["configured_detail"] if not h["configured"]
                    else h["running_detail"])
            h["version"] = m.version() if h["installed"] else None
            h["error"] = None
        except Exception as exc:  # a broken adapter must not break JARVIS
            h.update(connected=False, error=m.redact(f"{type(exc).__name__}: {exc}"))
            h.setdefault("installed", False)
            log.warning("health check %s failed: %s", mid, h["error"])
        for k in ("installed_detail", "configured_detail", "running_detail", "connected_detail"):
            if k in h:
                h[k] = m.redact(h[k])
        h["operational"] = bool(h.get("connected"))
        h["status"] = ("disabled" if not m.enabled else "operational" if h["operational"] else
                       "error" if h.get("error") else "not_installed" if not h.get("installed") else
                       "not_configured" if not h.get("configured") else "stopped" if h.get("running") is False else
                       "unavailable")
        h["ms"] = int((time.time() - t0) * 1000)
        with self._lock:
            prev = self._health.get(mid)
            self._health[mid] = h
        if not prev or prev.get("status") != h["status"]:
            bus.publish("module.status", {"id": mid, "status": h["status"]})
        return h

    def available(self, mid: str) -> tuple[bool, str]:
        m = self.get(mid)
        if not m.enabled:
            return False, f"The {m.name} module is disabled. Enable it in JARVIS → Modules."
        h = self.health(mid)
        if not h["operational"]:
            return False, (f"The {m.name} module is not operational ({h['status']}): "
                           f"{h.get('error') or h.get('connected_detail')}. See JARVIS → Modules.")
        return True, "ok"

    def running_heavy(self, exclude: str | None = None) -> list[str]:
        """Names of resource-heavy modules whose service is currently active."""
        from modules.base import unit_active
        out = []
        for mid, m in self.modules.items():
            if mid != exclude and m.heavy_mb and m.service_unit:
                try:
                    if unit_active(m.service_unit)[0]:
                        out.append(m.name)
                except Exception:
                    pass
        return out

    def invalidate(self, mid: str) -> None:
        self._health.pop(mid, None)
        self._deep.pop(mid, None)      # state changed: the next check must really run the tool again

    def summary(self, refresh: bool = False) -> list[dict]:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as ex:
            healths = dict(zip(self.modules, ex.map(lambda i: self.health(i, refresh), list(self.modules))))
        out = []
        for mid, m in self.modules.items():
            h = healths[mid]
            out.append({"id": mid, "name": m.name, "description": m.description, "homepage": m.homepage,
                        "kind": m.kind, "requirements": m.requirements, "service_unit": m.service_unit,
                        "tools": [n for n, t in list(registry.tools.items()) if t.agent == m.agent],
                        "config": m.public_config(), "launch_tool": m.launch_tool, "install": m.install_plan(), "instructions": m.instructions(),
                        "health": h})
        return out

    def check_updates(self) -> list[dict]:
        from backend.services import kv
        out = []
        for mid, m in self.modules.items():
            cur = m.version() if self.health(mid).get("installed") else None
            try:
                latest = m.latest_version()
                err = None
            except Exception as exc:
                latest, err = None, m.redact(exc)
            avail = bool(cur and latest and _newer(latest, cur))
            kv.set(f"module.{mid}.latest_known", latest if avail else None)
            out.append({"id": mid, "installed": cur, "latest": latest, "update_available": avail, "error": err})
        return out

    def watch(self) -> list[str]:
        """Scheduled: re-check enabled modules; report ones that stopped being operational."""
        from backend.services import kv
        problems = []
        for mid, m in self.modules.items():
            if not m.enabled:
                continue
            was = kv.get(f"module.{mid}.last_operational", None)
            h = self.health(mid, refresh=True, deep=False)   # scheduled: expensive checks at most every deep_check_ttl
            kv.set(f"module.{mid}.last_operational", h["operational"])
            if was and not h["operational"]:
                problems.append(f"{m.name}: {h['status']} – {h.get('error') or h.get('connected_detail')}")
        return problems

    # ------------------------------------------------------------- tools
    def tool(self, mid: str, name: str, description: str, parameters: dict | None = None, risk: Any = "safe",
             local_approval_only: Any = False):
        """Register a module tool: hidden from the AI and refused while the module is not operational."""
        mod = self.modules[mid]

        def deco(fn: Callable) -> Callable:
            registry.tool(mod.agent, name, description, parameters, risk, local_approval_only)(fn)
            registry.tools[name].available = lambda _mid=mid: self.available(_mid)
            registry.tools[name].module = mid
            return fn
        return deco

    # ------------------------------------------------------------- lifecycle jobs (background, audited)
    def run_job(self, mid: str, action: str, principal, fn: Callable[[Callable[[str], None]], Any]) -> dict:
        from security.policy import audit
        m = self.get(mid)
        jid = uuid.uuid4().hex[:10]
        job = {"id": jid, "module": mid, "action": action, "status": "running", "log": [], "started": time.time()}
        self.jobs[jid] = job

        def progress(line: str) -> None:
            line = m.redact(line)
            job["log"] = (job["log"] + [line])[-400:]
            bus.publish("module.job", {"id": jid, "module": mid, "action": action, "line": line})

        def run():
            from modules.resources import HEAVY_ACTIONS, heavy_slot
            heavy = action in HEAVY_ACTIONS
            if heavy and not heavy_slot.acquire(blocking=False):
                job["status"] = "queued"
                progress("Queued: another install/update is running (heavy jobs run one at a time).")
                heavy_slot.acquire()
                job["status"] = "running"
                progress("Starting.")
            try:
                job["result"] = fn(progress)
                job["status"] = "done"
            except Exception as exc:
                job["status"], job["error"] = "error", m.redact(f"{type(exc).__name__}: {exc}")
                progress(f"FAILED: {job['error']}")
                log.warning("module %s %s failed: %s", mid, action, m.redact(traceback.format_exc()))
            finally:
                if heavy:
                    heavy_slot.release()
            job["finished"] = time.time()
            self.invalidate(mid)
            audit(principal, f"module.{action}", {"module": mid}, "ok" if job["status"] == "done" else "error",
                  job.get("error") or "completed", "modules", "dangerous" if action in ("install", "update") else "moderate")
            try:
                from evolution import history
                history.record("module", f"{m.name}: {action} {'succeeded' if job['status'] == 'done' else 'failed'}",
                               {"error": job.get("error")}, ref=f"module:{mid}",
                               outcome="ok" if job["status"] == "done" else "failed")
            except Exception:
                pass
            bus.publish("module.job", {"id": jid, "module": mid, "action": action, "status": job["status"],
                                       "error": job.get("error")})
            self.health(mid, refresh=True)
        threading.Thread(target=run, name=f"module-{mid}-{action}", daemon=True).start()
        return {"job_id": jid, "status": "running"}


def _newer(a: str, b: str) -> bool:
    def parts(v):
        return [int(x) if x.isdigit() else 0 for x in str(v).lstrip("v").replace("-", ".").split(".")[:4]]
    try:
        return parts(a) > parts(b)
    except Exception:
        return a != b


manager = ModuleManager()
