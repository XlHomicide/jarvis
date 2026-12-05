"""Outbound phone calls via Twilio with two-way voice.

Flow:
  1. JARVIS creates a call (REST: POST /2010-04-01/Accounts/{sid}/Calls.json) whose
     TwiML webhook is {JARVIS_PUBLIC_URL}/api/telephony/voice/{call_id}.
  2. The webhook answers with the message in JARVIS's Kokoro voice (<Play> of locally generated audio)
     followed by <Gather input="speech">. There is no fallback voice: Kokoro is the only TTS engine, so calls
     need a public URL Twilio can fetch the audio from, and a Kokoro failure ends the call with a notification.
  3. Your spoken reply is posted to /api/telephony/gather/{call_id}; JARVIS sends it
     through the OpenAI engine (same memory/agents) and answers with another <Play>.

Two-way calls need a public HTTPS URL that Twilio can reach (e.g. Tailscale Funnel,
Cloudflare Tunnel) set as JARVIS_PUBLIC_URL. Webhooks are verified with Twilio's
X-Twilio-Signature HMAC.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json

import httpx

from core import config
from core.events import bus
from database.db import db, now


class Telephony:
    def configured(self) -> bool:
        return all(config.get(k) for k in ("twilio_account_sid", "twilio_auth_token", "twilio_from_number"))

    def _auth(self):
        return (config.get("twilio_account_sid"), config.get("twilio_auth_token"))

    def public_url(self) -> str:
        from backend.services import kv
        return (config.settings.public_base_url or kv.get("public_url", "") or "").rstrip("/")

    def call(self, to: str, message: str, purpose: str = "manual") -> dict:
        if not self.configured():
            raise RuntimeError("Telephony not configured: add Twilio SID, auth token and from-number in Settings.")
        if not to or not to.startswith("+"):
            raise ValueError("Phone number must be in E.164 format, e.g. +447700900123")
        cid = db.insert("calls", to_number=to, purpose=purpose, status="initiating",
                        transcript=json.dumps([{"role": "jarvis", "text": message}]), created_at=now())
        base = self.public_url()
        if not base:  # Twilio must fetch the Kokoro audio; its own voices (<Say>/Polly) are never used
            db.update("calls", cid, status="failed", updated_at=now())
            raise RuntimeError("Calls speak with JARVIS's Kokoro voice, which Twilio must fetch from a public URL: "
                               "set JARVIS_PUBLIC_URL (e.g. Tailscale Funnel). No other voice is used.")
        from voice import fish_audio
        if not fish_audio.tts_available():
            db.update("calls", cid, status="failed", updated_at=now())
            raise RuntimeError("Kokoro voice is not operational – call not placed (no fallback voice).")
        data = {"To": to, "From": config.get("twilio_from_number"),
                "Url": f"{base}/api/telephony/voice/{cid}", "StatusCallback": f"{base}/api/telephony/status/{cid}"}
        sid = config.get("twilio_account_sid")
        r = httpx.post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls.json", data=data,
                       auth=self._auth(), timeout=30)
        if r.status_code >= 300:
            db.update("calls", cid, status="failed", updated_at=now())
            raise RuntimeError(f"Twilio error {r.status_code}: {r.text[:300]}")
        j = r.json()
        db.update("calls", cid, sid=j.get("sid"), status=j.get("status", "queued"), updated_at=now())
        bus.publish("call.updated", {"id": cid, "status": j.get("status")})
        return {"call_id": cid, "sid": j.get("sid"), "status": j.get("status"), "two_way": bool(base)}

    def call_owner(self, message: str, purpose: str = "alert") -> dict:
        number = config.get("owner_phone_number")
        if not number:
            raise RuntimeError("Owner phone number not configured")
        return self.call(number, message, purpose)

    # ------------------------------------------------------------ webhooks
    def verify(self, url: str, params: dict, signature: str) -> bool:
        token = config.get("twilio_auth_token")
        if not token or not signature:
            return False
        payload = url + "".join(f"{k}{params[k]}" for k in sorted(params))
        digest = base64.b64encode(hmac.new(token.encode(), payload.encode(), hashlib.sha1).digest()).decode()
        return hmac.compare_digest(digest, signature)

    def _speech(self, text: str) -> str:
        """Kokoro audio for the call. On failure: notify and hang up – never another voice."""
        from voice import fish_audio
        try:
            path = fish_audio.synthesize(text)
            return f"<Play>{self.public_url()}/api/telephony/audio/{path.name}</Play>"
        except Exception as exc:
            try:
                from backend.services.notifications import notify
                notify("Call voice failed", f"Kokoro could not speak on the call, so it was ended: {exc}",
                       level="warning", category="telephony")
            except Exception:
                pass
            return "<Hangup/>"

    def twiml_greeting(self, call_id: int) -> str:
        row = db.one("SELECT * FROM calls WHERE id=?", (call_id,))
        msg = json.loads(row["transcript"])[0]["text"] if row else "Hello, this is JARVIS."
        return self._gather(call_id, msg + " Is there anything you'd like me to do?")

    def _gather(self, call_id: int, text: str) -> str:
        base = self.public_url()
        return ("<?xml version=\"1.0\" encoding=\"UTF-8\"?><Response>"
                f"{self._speech(text)}"
                f"<Gather input=\"speech\" speechTimeout=\"auto\" action=\"{base}/api/telephony/gather/{call_id}\" method=\"POST\"/>"
                f"{self._speech('Goodbye.')}<Hangup/></Response>")

    def handle_speech(self, call_id: int, speech: str) -> str:
        from core.intelligence.engine import chat
        from security.auth import Principal
        row = db.one("SELECT * FROM calls WHERE id=?", (call_id,))
        transcript = json.loads(row["transcript"]) if row else []
        transcript.append({"role": "owner", "text": speech})
        if any(w in speech.lower() for w in ("goodbye", "bye", "hang up", "that's all", "nothing")):
            transcript.append({"role": "jarvis", "text": "Goodbye."})
            db.update("calls", call_id, transcript=json.dumps(transcript), updated_at=now())
            return f"<?xml version=\"1.0\" encoding=\"UTF-8\"?><Response>{self._speech('Very well. Goodbye.')}<Hangup/></Response>"
        # calls act as a remote client: dangerous actions still need approval in the app
        res = chat(speech, Principal(username="owner", client="remote"), source="phone", voice=True)
        transcript.append({"role": "jarvis", "text": res["reply"]})
        db.update("calls", call_id, transcript=json.dumps(transcript), updated_at=now())
        bus.publish("call.updated", {"id": call_id, "transcript": transcript})
        return self._gather(call_id, res["reply"])

    def status(self, call_id: int, status: str) -> None:
        db.update("calls", call_id, status=status, updated_at=now())
        bus.publish("call.updated", {"id": call_id, "status": status})

    def history(self, limit: int = 50) -> list[dict]:
        rows = db.query("SELECT * FROM calls ORDER BY id DESC LIMIT ?", (limit,))
        for r in rows:
            r["transcript"] = json.loads(r["transcript"] or "[]")
        return rows


telephony = Telephony()
