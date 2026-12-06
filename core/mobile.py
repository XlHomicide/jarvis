"""Mobile Command Centre: the owner's phone as a remote control for JARVIS.

* Signed-in devices – every remote session token (JWT) is recorded the first time it is used, with a device name taken
  from its browser, and can be signed out from the desktop (the token is revoked at once).
* Pairing – a phone is "paired" when it is signed in over the tailnet and has enrolled Face ID with a one-time code from
  the desktop (security/faceid.py). Nothing here adds a second way in: remote access stays Tailscale-only.
* Push notifications – standard Web Push (VAPID, RFC 8291 encryption: the push service only sees ciphertext). Only the
  official browser push services are accepted as endpoints, so a remote client can't make JARVIS POST anywhere else.
* Connection status, remote task monitoring and approval history for the Mobile view.

Approving from the phone still goes through registry.decide(): privileged actions need Face ID, and nothing here can
approve anything by itself."""
from __future__ import annotations

import base64
import json

import threading
import time
from urllib.parse import urlparse

from database.db import db, now

PUSH_HOSTS = ("web.push.apple.com", "fcm.googleapis.com", "updates.push.services.mozilla.com", "push.services.mozilla.com")
PUSH_SUFFIXES = (".notify.windows.com", ".push.apple.com")
TOUCH_EVERY = 60          # seconds between last_seen writes for one session
MAX_SUBS = 20
_touched: dict[str, float] = {}
_lock = threading.Lock()


class MobileError(Exception):
    pass


# ------------------------------------------------------------------ devices / sessions
def device_name(ua: str | None) -> str:
    ua = ua or ""
    dev = ("iPhone" if "iPhone" in ua else "iPad" if "iPad" in ua else "Android" if "Android" in ua else
           "Mac" if "Macintosh" in ua else "Windows PC" if "Windows" in ua else "Linux" if "Linux" in ua else "Device")
    br = ("Edge" if "Edg/" in ua else "Firefox" if ("Firefox" in ua or "FxiOS" in ua) else
          "Chrome" if ("Chrome" in ua or "CriOS" in ua) else "Safari" if "Safari" in ua else "")
    return f"{dev} · {br}" if br else dev


def touch(jti: str | None, username: str, ua: str | None, ip: str | None) -> None:
    """Called for each authenticated remote request: records the session, at most one write a minute."""
    if not jti:
        return
    t = time.time()
    with _lock:
        if t - _touched.get(jti, 0) < TOUCH_EVERY:
            return
        _touched[jti] = t
        if len(_touched) > 500:
            for k in sorted(_touched, key=_touched.get)[:250]:
                _touched.pop(k, None)
    try:
        db.execute("INSERT INTO remote_sessions(jti, username, device, user_agent, ip, first_seen, last_seen) VALUES(?,?,?,?,?,?,?) "
                   "ON CONFLICT(jti) DO UPDATE SET last_seen=excluded.last_seen, ip=excluded.ip",
                   (jti, username, device_name(ua), (ua or "")[:300], ip or "", now(), now()))
    except Exception:
        pass   # never fail a request because the bookkeeping did


def sessions(include_revoked: bool = False) -> list[dict]:
    rows = db.query("SELECT rowid AS id, jti, username, device, ip, first_seen, last_seen, revoked_at FROM remote_sessions "
                    + ("" if include_revoked else "WHERE revoked_at IS NULL AND last_seen > ? ") + "ORDER BY last_seen DESC LIMIT 50",
                    () if include_revoked else (now() - 8 * 86400,))
    subs = {r["jti"] for r in db.query("SELECT jti FROM push_subscriptions WHERE jti IS NOT NULL")}
    out = []
    for r in rows:
        r["push"] = r["jti"] in subs
        r["online"] = time.time() - r["last_seen"] < 3 * TOUCH_EVERY
        r.pop("jti")                 # session ids act as revocation handles – the UI uses the row id
        out.append(r)
    return out


def session_jti(sid: int) -> str | None:
    r = db.one("SELECT jti FROM remote_sessions WHERE rowid=?", (sid,))
    return r["jti"] if r else None


def current_session_id(jti: str | None) -> int | None:
    if not jti:
        return None
    r = db.one("SELECT rowid AS id FROM remote_sessions WHERE jti=?", (jti,))
    return r["id"] if r else None


def sign_out(sid: int) -> dict:
    from security import auth
    jti = session_jti(sid)
    if not jti:
        raise MobileError("No such session")
    auth.revoke(jti)
    db.execute("UPDATE remote_sessions SET revoked_at=? WHERE jti=?", (now(), jti))
    gone = db.execute("DELETE FROM push_subscriptions WHERE jti=?", (jti,))
    return {"signed_out": sid, "push_removed": bool(gone)}


def sign_out_all() -> int:
    n = 0
    for r in db.query("SELECT rowid AS id FROM remote_sessions WHERE revoked_at IS NULL"):
        sign_out(r["id"])
        n += 1
    return n


# ------------------------------------------------------------------ Web Push
def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _vapid():
    from py_vapid import Vapid
    from security.secrets import secret_store
    pem = secret_store.get("vapid_private_key")
    if pem:
        return Vapid.from_pem(pem.encode())
    v = Vapid()
    v.generate_keys()
    secret_store.set("vapid_private_key", v.private_pem().decode())
    return v


def public_key() -> str:
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    return _b64(_vapid().public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint))


def _allowed_endpoint(url: str) -> bool:
    u = urlparse(url)
    host = (u.hostname or "").lower()
    return u.scheme == "https" and (host in PUSH_HOSTS or host.endswith(PUSH_SUFFIXES))


def subscribe(sub: dict, jti: str | None, ua: str | None, origin: str | None) -> dict:
    endpoint = str(sub.get("endpoint") or "")
    keys = sub.get("keys") or {}
    if not _allowed_endpoint(endpoint):
        raise MobileError("That isn't a browser push service address (Apple, Google, Mozilla or Microsoft).")
    if not keys.get("p256dh") or not keys.get("auth") or len(endpoint) > 1000:
        raise MobileError("Incomplete push subscription")
    if not origin or not origin.startswith("https://"):
        raise MobileError("Notifications need the secure tailnet address (https://…ts.net)")
    if db.one("SELECT COUNT(*) AS n FROM push_subscriptions")["n"] >= MAX_SUBS and \
            not db.one("SELECT 1 FROM push_subscriptions WHERE endpoint=?", (endpoint,)):
        raise MobileError(f"Too many devices get notifications (max {MAX_SUBS}) – remove one first")
    db.execute("INSERT INTO push_subscriptions(endpoint, p256dh, auth, jti, device, origin, created_at) VALUES(?,?,?,?,?,?,?) "
               "ON CONFLICT(endpoint) DO UPDATE SET p256dh=excluded.p256dh, auth=excluded.auth, jti=excluded.jti, "
               "device=excluded.device, origin=excluded.origin, failures=0",
               (endpoint, keys["p256dh"], keys["auth"], jti, device_name(ua), origin, now()))
    return {"subscribed": True, "device": device_name(ua)}


def unsubscribe(endpoint: str | None = None, sub_id: int | None = None, jti: str | None = None) -> bool:
    if sub_id is not None:
        return bool(db.execute("DELETE FROM push_subscriptions WHERE id=?", (sub_id,)))
    if endpoint:
        return bool(db.execute("DELETE FROM push_subscriptions WHERE endpoint=?", (endpoint,)))
    if jti:
        return bool(db.execute("DELETE FROM push_subscriptions WHERE jti=?", (jti,)))
    return False


def subscriptions() -> list[dict]:
    return db.query("SELECT id, device, created_at, last_ok, failures, (jti IS NOT NULL) AS bound FROM push_subscriptions ORDER BY id")


def _send_one(sub: dict, payload: dict, ttl: int, urgency: str) -> str:
    from pywebpush import WebPushException, webpush
    origin = sub.get("origin") or ""
    try:
        webpush({"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}},
                data=json.dumps(payload), vapid_private_key=_vapid(), vapid_claims={"sub": origin},
                ttl=ttl, timeout=10, headers={"Urgency": urgency})
        db.execute("UPDATE push_subscriptions SET last_ok=?, failures=0 WHERE id=?", (now(), sub["id"]))
        return "ok"
    except WebPushException as exc:
        code = getattr(exc.response, "status_code", None)
        if code in (404, 410):          # the phone unsubscribed or the app was removed
            db.execute("DELETE FROM push_subscriptions WHERE id=?", (sub["id"],))
            return "expired"
        db.execute("UPDATE push_subscriptions SET failures=failures+1 WHERE id=?", (sub["id"],))
        return f"failed ({code or 'network'})"
    except Exception as exc:
        db.execute("UPDATE push_subscriptions SET failures=failures+1 WHERE id=?", (sub["id"],))
        return f"failed ({type(exc).__name__})"


def push(title: str, body: str = "", url: str = "/#/mobile", tag: str | None = None, ttl: int = 3600,
         urgency: str = "high", wait: bool = False) -> dict:
    """Send to every subscribed device. In a thread unless wait=True (the test button wants the result)."""
    subs = db.query("SELECT * FROM push_subscriptions WHERE failures < 20")
    if not subs:
        return {"sent": 0, "results": []}
    payload = {"title": title[:120], "body": body[:300], "url": url, "tag": tag or f"j{int(time.time() * 1000)}"}

    def run():
        return [{"device": s["device"], "result": _send_one(s, payload, ttl, urgency)} for s in subs]
    if wait:
        res = run()
        return {"sent": sum(r["result"] == "ok" for r in res), "results": res}
    threading.Thread(target=run, daemon=True, name="webpush").start()
    return {"sent": None, "queued": len(subs)}


def prefs() -> dict:
    from backend.services import kv
    p = kv.get("mobile_push_prefs", {}) or {}
    return {"approvals": p.get("approvals", True), "alerts": p.get("alerts", False)}


def set_prefs(approvals: bool | None = None, alerts: bool | None = None) -> dict:
    from backend.services import kv
    p = prefs()
    if approvals is not None:
        p["approvals"] = bool(approvals)
    if alerts is not None:
        p["alerts"] = bool(alerts)
    kv.set("mobile_push_prefs", p)
    return p


def on_notification(item: dict) -> None:
    """notify() hook: approvals always (if enabled), other warnings/errors only if the owner asked for alerts."""
    try:
        p = prefs()
        if item.get("category") == "approval":
            if p["approvals"]:
                push(item["title"], item.get("body", ""), "/#/mobile", f"n{item['id']}", ttl=3600, urgency="high")
        elif p["alerts"] and item.get("level") in ("warning", "error", "critical"):
            push(item["title"], item.get("body", ""), "/#/", f"n{item['id']}", ttl=6 * 3600, urgency="normal")
    except Exception:
        pass


# ------------------------------------------------------------------ status / tasks / history
def connection() -> dict:
    from core.computer_control import network as net
    from core.events import bus
    ts = net.tailscale(max_age=30)
    dns = (ts.get("self") or {}).get("dns")
    return {"tailscale": {"installed": ts.get("installed"), "running": ts.get("running"), "state": ts.get("state"),
                          "name": dns, "serve": ts.get("serve"), "funnel": ts.get("funnel"), "note": ts.get("note"),
                          "phones": [{**p, "name": (p.get("dns") or "").split(".")[0] or p.get("name")}   # iOS reports "localhost"
                                     for p in ts.get("peers") or [] if (p.get("os") or "").lower() in ("ios", "android")]},
            "url": f"https://{dns}" if dns and ts.get("serve") else None,
            "live_clients": bus.client_count}


def qr_svg(text: str) -> str:
    import segno
    q = segno.make(text, error="m")
    import io
    b = io.BytesIO()
    q.save(b, kind="svg", scale=5, border=2, dark="#000000", light="#ffffff", xmldecl=False, svgns=True)
    return b.getvalue().decode()


def tasks() -> dict:
    from core.computer_control import jobs
    js = jobs.recent(10)
    runs = db.query("SELECT r.id, r.automation_id, a.name, r.ts, r.status, r.reason, r.ms FROM automation_runs r "
                    "LEFT JOIN automations a ON a.id=r.automation_id ORDER BY r.id DESC LIMIT 8")
    agent = db.query("SELECT agent, tool, status, duration_ms, created_at FROM agent_runs ORDER BY id DESC LIMIT 12")
    return {"jobs": [{k: j.get(k) for k in ("id", "command", "status", "started_at", "ended_at", "exit_code")} for j in js],
            "automations": runs, "agent_runs": agent}


def history(limit: int = 40) -> list[dict]:
    rows = db.query("SELECT id, action, agent, risk, status, source, requested_by, decided_by, decided_via, created_at, decided_at "
                    "FROM approvals WHERE status != 'pending' ORDER BY COALESCE(decided_at, created_at) DESC LIMIT ?", (limit,))
    return rows


def pending() -> list[dict]:
    from core.orchestration.registry import registry
    return registry.pending()          # each row says whether it is privileged (desktop, or Face ID on the phone)


def overview(jti: str | None, client: str) -> dict:
    from security import faceid
    return {"client": client, "this_session": current_session_id(jti), "connection": connection(),
            "sessions": sessions(), "faceid_devices": faceid.devices(), "push": {"subscriptions": subscriptions(), "prefs": prefs()},
            "pending": pending(), "history": history(25), "tasks": tasks()}
