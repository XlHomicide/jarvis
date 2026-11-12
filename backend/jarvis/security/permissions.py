"""Central permission system.

All tool executions — whether requested by an AI agent, the HUD, a remote
device, voice or a plugin — pass through ``PermissionManager.check``. Agents
have no other path to side effects, so they cannot bypass it.

Decision order:
 1. Emergency stop active            -> deny everything that acts
 2. Automation disabled               -> deny anything that mutates
 3. Risk BLOCKED                      -> deny
 4. Agent risk ceiling exceeded       -> deny
 5. Remote origin + HIGH (not allowed)-> deny
 6. Policy for risk level:
      LOW     -> allow
      MEDIUM  -> settings: auto | confirm | deny (UI clicks pre-approved by default)
      HIGH    -> always explicit confirmation (or deny)
 7. Remembered grants (MEDIUM only)   -> allow
 8. Otherwise create an approval request and wait for the human.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from jarvis.core.config import SettingsManager
from jarvis.core.db import Database
from jarvis.core.events import EventBus
from jarvis.core.state import RuntimeState
from jarvis.security.audit import AuditLog
from jarvis.security.command_policy import Risk
from jarvis.security.secrets import redact_obj

log = logging.getLogger("jarvis.permissions")


@dataclass
class ActionRequest:
    tool: str
    args: dict[str, Any]
    risk: Risk
    reasons: list[str] = field(default_factory=list)
    summary: str = ""
    agent: str = ""
    task_id: str | None = None
    request_id: str | None = None
    origin: str = "local"  # local | ui | remote | voice | system | plugin
    mutates: bool = True
    agent_max_risk: Risk = Risk.HIGH
    device_id: str | None = None


@dataclass
class Decision:
    allowed: bool
    reason: str = ""
    approval_id: str | None = None
    approved_by: str = ""


class PermissionManager:
    def __init__(self, settings: SettingsManager, db: Database, bus: EventBus, audit: AuditLog, state: RuntimeState):
        self.settings = settings
        self.db = db
        self.bus = bus
        self.audit = audit
        self.state = state
        self._pending: dict[str, asyncio.Future] = {}
        self._pending_meta: dict[str, dict[str, Any]] = {}
        self.ui_connected: Callable[[], bool] = lambda: True

    # ------------------------------------------------------------- checks
    async def check(self, req: ActionRequest) -> Decision:
        sec = self.settings.current.security
        if self.state.emergency_stop and req.mutates:
            return self._deny(req, "Emergency stop is active. Resume operations from the HUD to continue.")
        if self.state.emergency_stop and req.risk > Risk.LOW:
            return self._deny(req, "Emergency stop is active.")
        direct_human = req.agent == "user"  # a person clicked a HUD/device control (not an AI agent acting)
        if not sec.automation_enabled and req.mutates and not (direct_human and req.origin == "ui"):
            return self._deny(req, "Automation is disabled (global switch). Only read-only actions are permitted.")
        if req.risk >= Risk.BLOCKED:
            return self._deny(req, "Blocked: " + "; ".join(req.reasons or ["catastrophic action"]))
        if req.risk > req.agent_max_risk:
            return self._deny(req, f"Agent '{req.agent}' is not permitted to perform {req.risk.label}-risk actions.")
        if req.origin == "remote" and req.risk >= Risk.HIGH and not self.settings.current.remote.allow_high_risk:
            return self._deny(req, "High-risk actions cannot be requested remotely (disabled in Security settings).")

        if req.risk == Risk.LOW:
            return self._allow(req, "low risk")

        if req.risk == Risk.MEDIUM:
            if direct_human and req.origin == "ui" and sec.ui_actions_preapproved_medium:
                return self._allow(req, "explicit user action in HUD")
            policy = sec.medium_risk_policy
            if policy == "auto":
                return self._allow(req, "medium risk auto-approved by policy")
            if policy == "deny":
                return self._deny(req, "Medium-risk actions are disabled by policy.")
            if self._has_grant(req):
                return self._allow(req, "remembered approval")
        else:  # HIGH
            if sec.high_risk_policy == "deny":
                return self._deny(req, "High-risk actions are disabled by policy.")

        return await self._request_approval(req)

    def _allow(self, req: ActionRequest, why: str) -> Decision:
        if req.risk > Risk.LOW:
            self.audit.record("permission.allow", actor=req.agent or req.origin, origin=req.origin, target=req.tool,
                              risk=req.risk.label, outcome="allowed", detail={"why": why, "summary": req.summary})
        return Decision(True, why)

    def _deny(self, req: ActionRequest, why: str) -> Decision:
        self.audit.record("permission.deny", actor=req.agent or req.origin, origin=req.origin, target=req.tool,
                          risk=req.risk.label, outcome="denied", detail={"why": why, "summary": req.summary,
                                                                          "args": redact_obj(req.args)})
        return Decision(False, why)

    # ------------------------------------------------------------- grants
    def _has_grant(self, req: ActionRequest) -> bool:
        now = time.time()
        rows = self.db.query(
            "SELECT * FROM permission_rules WHERE tool IN (?, '*') AND decision='allow' AND (expires_at IS NULL OR expires_at > ?)",
            (req.tool, now),
        )
        for r in rows:
            if r["scope"] == "global":
                return True
            if r["scope"] == "task" and req.task_id and r["scope_id"] == req.task_id:
                return True
            if r["scope"] == "request" and req.request_id and r["scope_id"] == req.request_id:
                return True
        return False

    def add_grant(self, tool: str, scope: str, scope_id: str | None, minutes: int | None) -> None:
        expires = time.time() + minutes * 60 if minutes else None
        self.db.execute(
            "INSERT INTO permission_rules(tool, scope, scope_id, decision, created_at, expires_at) VALUES(?,?,?,?,?,?)",
            (tool, scope, scope_id, "allow", time.time(), expires),
        )

    def list_grants(self) -> list[dict]:
        return self.db.query("SELECT * FROM permission_rules WHERE expires_at IS NULL OR expires_at > ? ORDER BY id DESC",
                             (time.time(),))

    def revoke_grant(self, grant_id: int) -> None:
        self.db.execute("DELETE FROM permission_rules WHERE id=?", (grant_id,))

    # ---------------------------------------------------------- approvals
    async def _request_approval(self, req: ActionRequest) -> Decision:
        approval_id = uuid.uuid4().hex[:12]
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self._pending[approval_id] = fut
        payload = {
            "id": approval_id,
            "tool": req.tool,
            "args": redact_obj(req.args),
            "risk": req.risk.label,
            "reasons": req.reasons,
            "summary": req.summary or req.tool,
            "agent": req.agent,
            "task_id": req.task_id,
            "origin": req.origin,
            "created_at": time.time(),
            "can_remember": req.risk == Risk.MEDIUM,
            "timeout_s": self.settings.current.security.approval_timeout_s,
        }
        self._pending_meta[approval_id] = {"payload": payload, "req": req}
        self.db.execute(
            "INSERT INTO approvals(id, tool, args, risk, reason, summary, agent, task_id, origin, status, created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (approval_id, req.tool, json.dumps(payload["args"], default=str), req.risk.label, "; ".join(req.reasons),
             payload["summary"], req.agent, req.task_id, req.origin, "pending", time.time()),
        )
        self.bus.publish("approval.request", payload)
        log.info("approval requested", extra={"approval_id": approval_id, "tool": req.tool, "risk": req.risk.label})
        timeout = self.settings.current.security.approval_timeout_s
        try:
            result = await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError:
            result = {"approved": False, "by": "timeout", "reason": f"No response within {timeout}s — treated as denied."}
        except asyncio.CancelledError:
            self._finish(approval_id, "cancelled", "system")
            raise
        status = "approved" if result.get("approved") else ("expired" if result.get("by") == "timeout" else "denied")
        self._finish(approval_id, status, result.get("by", ""))
        if result.get("approved"):
            if result.get("remember") and req.risk == Risk.MEDIUM:
                scope = result["remember"]
                scope_id = req.task_id if scope == "task" else (req.request_id if scope == "request" else None)
                self.add_grant(req.tool, scope if scope_id or scope == "global" else "global", scope_id,
                               self.settings.current.security.remember_grant_minutes)
            self.audit.record("permission.approved", actor=result.get("by", "user"), origin=req.origin,
                              target=req.tool, risk=req.risk.label, outcome="approved",
                              detail={"summary": req.summary, "approval_id": approval_id})
            return Decision(True, "approved by user", approval_id, result.get("by", "user"))
        reason = result.get("reason") or "The request was declined."
        self.audit.record("permission.denied_by_user", actor=result.get("by", "user"), origin=req.origin,
                          target=req.tool, risk=req.risk.label, outcome=status,
                          detail={"summary": req.summary, "approval_id": approval_id, "reason": reason})
        return Decision(False, reason, approval_id)

    def _finish(self, approval_id: str, status: str, by: str) -> None:
        self._pending.pop(approval_id, None)
        self._pending_meta.pop(approval_id, None)
        self.db.execute("UPDATE approvals SET status=?, decided_by=?, decided_at=? WHERE id=?",
                        (status, by, time.time(), approval_id))
        self.bus.publish("approval.resolved", {"id": approval_id, "status": status, "by": by})

    def resolve(self, approval_id: str, approved: bool, by: str = "user", remember: str | None = None,
                reason: str = "", device_scopes: set[str] | None = None) -> bool:
        fut = self._pending.get(approval_id)
        meta = self._pending_meta.get(approval_id)
        if not fut or fut.done() or not meta:
            return False
        req: ActionRequest = meta["req"]
        if device_scopes is not None:
            # Remote devices may only approve medium risk, and only with the 'approve' scope.
            if "approve" not in device_scopes or req.risk >= Risk.HIGH:
                return False
        fut.set_result({"approved": approved, "by": by, "remember": remember, "reason": reason})
        return True

    def pending(self) -> list[dict[str, Any]]:
        return [m["payload"] for m in self._pending_meta.values()]

    def cancel_all(self, reason: str = "cancelled") -> int:
        n = 0
        for aid, fut in list(self._pending.items()):
            if not fut.done():
                fut.set_result({"approved": False, "by": "system", "reason": reason})
                n += 1
        return n
