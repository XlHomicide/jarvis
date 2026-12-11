"""/api/ai/providers – the AI Provider & API Key Manager. Keys are written, tested and removed here and nowhere else.
Saving/removing keys, adding providers and the fallback are desktop-only; no response ever contains a saved key (only a ••••last4 hint)."""
from __future__ import annotations

import asyncio
import re
import time
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.api.app import local_only, principal
from backend.services import kv
from core import ai_usage, credentials
from core.intelligence import providers as pv
from security.auth import Principal
from security.policy import audit

router = APIRouter(prefix="/api/ai/providers")
Auth = Depends(principal)
Local = Depends(local_only)


def _prov(pid: str) -> pv.Provider:
    pv.load_user_providers()
    if pid not in pv.PROVIDERS:
        raise HTTPException(404, f"Unknown AI provider '{pid}'")
    return pv.PROVIDERS[pid]


def _entry(p: pv.Provider, spend: dict, primary: str, fallback: str | None) -> dict:
    ok, why = p.configured()
    models = p._models[1] if p._models else None
    return {"id": p.id, "name": p.name, "kind": "custom" if getattr(p, "user_added", False) else "builtin", "needs_key": p.needs_key,
            "key_set": credentials.has_key(p.id), "key_hint": credentials.key_hint(p.id), "configured": ok, "status": why,
            "base_url": getattr(p, "base_url", None) if p.id != "custom" else (kv.get("custom_ai_base_url", "") or None),
            "model": pv.model_for(p.id), "models_known": len(models) if models is not None else None,
            "is_primary": primary == p.id, "is_fallback": bool(fallback and fallback == p.id), "last_test": credentials.last_test(p.id),
            "spend_30d": spend.get(p.id)}


def _dashboard() -> dict:
    pv.load_user_providers()
    spend = {r["provider"]: {"cost": r.get("cost"), "calls": r.get("calls")} for r in ai_usage.summary(30).get("by_provider", [])}
    primary = kv.get("ai_provider", "openai")
    fb = pv.parse(kv.get("ai_fallback", "") or "")
    return {"primary": primary, "fallback": {"provider": fb[0], "model": fb[1]} if fb else None,
            "providers": [_entry(p, spend, primary, fb[0] if fb else None) for p in pv.PROVIDERS.values()],
            "note": "Usage figures are estimates from the app's own call log; your provider's dashboard is the authority."}


@router.get("")
def dashboard(p: Principal = Auth):
    return _dashboard()


class KeyIn(BaseModel):
    key: str


@router.put("/{pid}/key")
def save_key(pid: str, body: KeyIn, p: Principal = Local):
    prov = _prov(pid)
    if not prov.needs_key and pid != "custom":
        raise HTTPException(400, f"{prov.name} does not use an API key.")
    try:
        st = credentials.set_key(pid, body.key)
    except credentials.CredentialError as exc:
        raise HTTPException(400, str(exc))
    audit(p, "ai_provider.key_set", {"provider": pid}, "ok", None, "settings", "dangerous")        # never logs the key
    return st


@router.delete("/{pid}/key")
def delete_key(pid: str, p: Principal = Local):
    _prov(pid)
    try:
        st = credentials.remove_key(pid)
    except credentials.CredentialError as exc:
        raise HTTPException(400, str(exc))
    audit(p, "ai_provider.key_removed", {"provider": pid}, "ok", None, "settings", "dangerous")
    return st


class TestIn(BaseModel):
    model: str | None = None


@router.post("/{pid}/test")
async def test_connection(pid: str, body: TestIn | None = None, p: Principal = Auth):
    """Contacts the provider (an authenticated model-list request – no tokens spent). Success only if the provider answered."""
    prov = _prov(pid)
    res = await asyncio.to_thread(prov.test_connection, (body.model if body else None))
    saved = credentials.record_test(pid, res)
    return {**res, "provider": pid, "tested_at": saved["at"]}


class CustomIn(BaseModel):
    name: str
    base_url: str
    key: str | None = None


@router.post("/custom")
def add_custom(body: CustomIn, p: Principal = Local):
    name = body.name.strip()
    if not 2 <= len(name) <= 40:
        raise HTTPException(400, "Give the provider a name (2–40 characters).")
    u = urlparse(body.base_url.strip())
    if u.scheme not in ("http", "https") or not u.netloc:
        raise HTTPException(400, "The server address must start with https:// (or http:// for a server on this computer or your network).")
    host = (u.hostname or "").lower()
    if u.scheme == "http" and not (host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local") or re.match(r"^(10|192\.168|172\.(1[6-9]|2\d|3[01]))\.", host)):
        raise HTTPException(400, "Plain http:// is only allowed for localhost and private-network servers; use https:// for anything on the internet.")
    pid = "custom-" + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    existing = credentials.custom_providers()
    if pid in pv.PROVIDERS or any(c["id"] == pid for c in existing) or name.lower() in {x.name.lower() for x in pv.PROVIDERS.values()}:
        raise HTTPException(409, "A provider with that name already exists.")
    kv.set("custom_providers", existing + [{"id": pid, "name": name, "base_url": body.base_url.strip().rstrip("/")}])
    pv.load_user_providers()
    if body.key:
        try:
            credentials.set_key(pid, body.key)
        except credentials.CredentialError as exc:
            raise HTTPException(400, f"Provider added, but the key was refused: {exc}")
    audit(p, "ai_provider.added", {"provider": pid, "base_url": body.base_url}, "ok", None, "settings", "moderate")
    return _dashboard()


@router.delete("/custom/{pid}")
def remove_custom(pid: str, p: Principal = Local):
    if pid not in {c["id"] for c in credentials.custom_providers()}:
        raise HTTPException(404, "Not a provider you added.")
    credentials.remove_key(pid)
    kv.set("custom_providers", [c for c in credentials.custom_providers() if c["id"] != pid])
    # nothing may keep pointing at a provider that no longer exists
    models = {k: v for k, v in (kv.get("ai_models", {}) or {}).items() if k != pid}; kv.set("ai_models", models)
    kv.set("agent_models", {a: s for a, s in (kv.get("agent_models", {}) or {}).items() if not str(s).startswith(f"{pid}:")})
    if str(kv.get("ai_fallback", "")).startswith(f"{pid}:"):
        kv.set("ai_fallback", "")
    if kv.get("ai_provider") == pid:
        kv.set("ai_provider", "openai")
    pv.load_user_providers()
    audit(p, "ai_provider.removed", {"provider": pid}, "ok", None, "settings", "dangerous")
    return _dashboard()


class FallbackIn(BaseModel):
    provider: str | None = None
    model: str | None = None


@router.put("/fallback")
def set_fallback(body: FallbackIn, p: Principal = Local):
    if not body.provider:
        kv.set("ai_fallback", "")
        return _dashboard()
    prov = _prov(body.provider)
    ok, why = prov.configured()
    if not ok:
        raise HTTPException(409, f"Cannot use {prov.name} as the fallback: {why}")
    model = (body.model or "").strip() or pv.model_for(prov.id)
    if not model:
        raise HTTPException(400, f"Choose a model for {prov.name} first.")
    if kv.get("ai_provider") == prov.id and pv.model_for(prov.id) == model:
        raise HTTPException(400, "The fallback must differ from the primary provider/model.")
    kv.set("ai_fallback", f"{prov.id}:{model}")
    audit(p, "ai_provider.fallback", {"provider": prov.id, "model": model}, "ok", None, "settings", "moderate")
    return _dashboard()
