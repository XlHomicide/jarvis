"""Mobile agent – Mobile Command Centre: phone connection status, signed-in devices, push notifications to the phone.
Approving requests is never a tool: approvals are decided by the owner (desktop button, voice/text, or Face ID)."""
from __future__ import annotations

from core import mobile
from core.orchestration.registry import registry
from security import faceid

M = "mobile"
S = {"type": "string"}


def _p(req, **props):
    return {"type": "object", "properties": props, "required": req}


@registry.tool(M, "mobile_status", "Mobile Command Centre status: Tailscale connection and secure address, signed-in phones/"
               "devices (last seen, notifications on), Face ID devices, notification settings, pending approvals.", _p([]))
def mobile_status(a):
    c = mobile.connection()
    return {"connection": c, "sessions": mobile.sessions(), "push_devices": mobile.subscriptions(),
            "push_prefs": mobile.prefs(), "faceid_devices": faceid.devices(),
            "pending_approvals": [{"id": x["id"], "action": x["action"], "risk": x["risk"], "privileged": x["privileged"]}
                                  for x in mobile.pending()]}


@registry.tool(M, "notify_phone", "Send a push notification to the owner's phone(s) (only devices where the owner turned "
               "notifications on in Mobile Command Centre). Use for 'tell my phone…', 'ping my iPhone when…'.",
               _p(["message"], message=S, title=S))
def notify_phone(a):
    r = mobile.push((a.get("title") or "JARVIS")[:80], a["message"][:300], "/#/", None, ttl=6 * 3600, urgency="normal", wait=True)
    if not r["results"]:
        return {"sent": 0, "detail": "No phone has notifications turned on – open Mobile Command Centre on the iPhone and tap "
                                     "'Turn on notifications'."}
    return r


@registry.tool(M, "mobile_sign_out_device", "Sign a remote device out of JARVIS (revokes its session at once and stops its "
               "notifications). Takes the session id from mobile_status.", _p(["session_id"], session_id={"type": "integer"}),
               risk=lambda a: ("moderate", "Signs a device out of JARVIS."))
def mobile_sign_out_device(a):
    return mobile.sign_out(int(a["session_id"]))
