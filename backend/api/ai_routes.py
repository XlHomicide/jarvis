"""/api/ai – AI provider and model selection.

The default model, a per-conversation model (switching inside a conversation keeps its history: every model reads
the same stored conversation), per-agent models, model discovery, manually added model ids and a connection test.
API keys stay in the encrypted secret store (Settings → API keys) and are never returned or logged. Choosing models is
an ordinary setting (desktop or iPhone); the custom server address decides where conversations are sent, so only the
desktop can change it.
"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.api.app import local_only, principal
from backend.services import kv
from core.events import bus
from core.intelligence import providers as pv
from core.orchestration.registry import registry
from security.auth import Principal
from security.policy import audit

router = APIRouter(prefix="/api/ai")
Auth = Depends(principal)


def _provider(pid: str) -> pv.Provider:
    if pid not in pv.PROVIDERS:
        raise HTTPException(404, f"Unknown AI provider '{pid}'")
    return pv.PROVIDERS[pid]


def _state() -> dict:
    from core.intelligence import router
    auto = kv.get("ai_provider", "openai") == "auto"
    try:
        dp, dm = ("auto", "auto") if auto else pv.default_selection()
    except pv.ProviderError:
        dp, dm = "auto", "auto"
    out = []
    for p in pv.PROVIDERS.values():
        ok, why = p.configured()
        out.append({"id": p.id, "name": p.name, "configured": ok, "status": why, "model": pv.model_for(p.id),
                    "default_model": p.default_model(), "needs_key": p.needs_key, "key_name": p.key_name,
                    "manual_models": (kv.get("ai_manual_models", {}) or {}).get(p.id, [])})
    return {"default": {"provider": dp, "model": dm}, "providers": out,
            "agent_models": kv.get("agent_models", {}) or {}, "agents": sorted(registry.agents) + ["background"],
            "conversation_models": kv.get("ai_conversation_models", {}) or {}, "effort": kv.get("ai_effort", "low"),
            "custom_ai_base_url": kv.get("custom_ai_base_url", "")}


@router.get("")
def state(p: Principal = Auth):
    return _state()


@router.get("/models/{pid}")
def models(pid: str, refresh: bool = False, p: Principal = Auth):
    prov = _provider(pid)
    manual = (kv.get("ai_manual_models", {}) or {}).get(pid, [])
    try:
        found = prov.list_models(refresh)
        return {"provider": pid, "models": found, "manual": manual, "discovered": True, "error": None}
    except pv.ProviderError as exc:
        return {"provider": pid, "models": [], "manual": manual, "discovered": False, "error": str(exc),
                "kind": exc.kind}


class Choice(BaseModel):
    provider: str
    model: str


def _check(c: Choice) -> tuple[str, str]:
    prov = _provider(c.provider)
    model = c.model.strip()
    if not model or len(model) > 200 or any(ch.isspace() for ch in model):
        raise HTTPException(400, "Enter a valid model id")
    ok, why = prov.configured()
    if not ok:
        raise HTTPException(409, f"{prov.name} is not ready: {why}")
    return prov.id, model


def _changed():
    bus.publish("ai.model", _state()["default"])


@router.get("/auto")
def auto_plan(p: Principal = Auth):
    """What Auto would use for each kind of task right now (configured providers and listed models only)."""
    from core.intelligence import router as rt
    return {task: {"label": rt.LABEL[task], "candidates": [f"{a}:{b}" for a, b in rt.candidates(task)]}
            for task in rt.PREFS}


@router.put("/default")
def set_default(c: Choice, p: Principal = Auth):
    if c.provider == "auto":
        kv.set("ai_provider", "auto")
        audit(p, "ai.default_model", {"provider": "auto"}, "ok", None, "ai", "safe")
        _changed()
        return _state()
    pid, model = _check(c)
    chosen = dict(kv.get("ai_models", {}) or {})
    chosen[pid] = model
    kv.set("ai_models", chosen)
    kv.set("ai_provider", pid)
    audit(p, "ai.default_model", {"provider": pid, "model": model}, "ok", None, "ai", "safe")
    _changed()
    return _state()


class ConvChoice(BaseModel):
    provider: str | None = None
    model: str | None = None


@router.put("/conversation/{cid}")
def set_conversation(cid: int, c: ConvChoice, p: Principal = Auth):
    """Switch the model for one conversation (its history is kept). Empty provider = follow the default again."""
    conv = dict(kv.get("ai_conversation_models", {}) or {})
    if not c.provider:
        conv.pop(str(cid), None)
    elif c.provider == "auto":
        conv[str(cid)] = "auto"
    else:
        pid, model = _check(Choice(provider=c.provider, model=c.model or ""))
        conv[str(cid)] = f"{pid}:{model}"
    kv.set("ai_conversation_models", conv)
    from core.intelligence.engine import active_model
    now_using = active_model(cid)
    audit(p, "ai.conversation_model", {"conversation": cid, "model": now_using}, "ok", None, "ai", "safe")
    bus.publish("ai.model", {"conversation_id": cid, "model": now_using})
    return {"conversation_id": cid, "model": now_using}


@router.get("/conversation/{cid}")
def get_conversation(cid: int, p: Principal = Auth):
    from core.intelligence.engine import active_model
    own = (kv.get("ai_conversation_models", {}) or {}).get(str(cid))
    return {"conversation_id": cid, "model": active_model(cid), "own_choice": bool(own)}


class AgentChoice(BaseModel):
    agent: str
    provider: str | None = None
    model: str | None = None


@router.put("/agent")
def set_agent(c: AgentChoice, p: Principal = Auth):
    if c.agent not in registry.agents and c.agent != "background":
        raise HTTPException(404, f"Unknown agent '{c.agent}'")
    am = dict(kv.get("agent_models", {}) or {})
    if not c.provider:
        am.pop(c.agent, None)
    else:
        pid, model = _check(Choice(provider=c.provider, model=c.model or ""))
        am[c.agent] = f"{pid}:{model}"
    kv.set("agent_models", am)
    audit(p, "ai.agent_model", {"agent": c.agent, "model": am.get(c.agent, "default")}, "ok", None, "ai", "safe")
    return _state()


class Manual(BaseModel):
    provider: str
    model: str
    remove: bool = False


@router.post("/manual")
def manual(c: Manual, p: Principal = Auth):
    _provider(c.provider)
    model = c.model.strip()
    if not model or len(model) > 200 or any(ch.isspace() for ch in model):
        raise HTTPException(400, "Enter a valid model id")
    mm = dict(kv.get("ai_manual_models", {}) or {})
    ids = [x for x in mm.get(c.provider, []) if x != model]
    if not c.remove:
        ids.append(model)
    mm[c.provider] = ids
    kv.set("ai_manual_models", mm)
    return _state()


class Options(BaseModel):
    effort: str | None = None
    custom_ai_base_url: str | None = None


@router.put("/options")
def options(o: Options, p: Principal = Auth):
    if o.effort is not None:
        if o.effort not in ("low", "medium", "high"):
            raise HTTPException(400, "effort must be low, medium or high")
        kv.set("ai_effort", o.effort)
    if o.custom_ai_base_url is not None:
        if not p.is_local:
            raise HTTPException(403, "The custom AI server address can only be changed from the desktop app.")
        url = o.custom_ai_base_url.strip()
        if url and not url.startswith(("http://", "https://")):
            raise HTTPException(400, "The server address must start with http:// or https://")
        kv.set("custom_ai_base_url", url)
        pv.PROVIDERS["custom"]._models = None
    return _state()


class TestIn(BaseModel):
    provider: str
    model: str


@router.post("/test")
def test(c: TestIn, p: Principal = Auth):
    """A real one-line request to the chosen model: proves the key, the model and the connection."""
    prov = _provider(c.provider)
    t0 = time.time()
    try:
        prov.require()
        r = prov.round(c.model.strip(), [{"role": "user", "content": "Reply with the single word: ready"}], [],
                       max_tokens=400, purpose="model_test")
        return {"ok": True, "provider": prov.id, "model": c.model, "reply": r.content.strip()[:200],
                "seconds": round(time.time() - t0, 2)}
    except pv.ProviderError as exc:
        return {"ok": False, "provider": prov.id, "model": c.model, "error": str(exc), "kind": exc.kind,
                "seconds": round(time.time() - t0, 2)}


# ---------------------------------------------------------------- usage and cost (core/ai_usage.py)
@router.get("/usage")
def ai_usage_summary(days: int = 30, p: Principal = Auth):
    from core import ai_usage
    return ai_usage.summary(days)


class BudgetIn(BaseModel):
    monthly_usd: float | None = None


@router.put("/budget")
def ai_budget(body: BudgetIn, p: Principal = Auth):
    from core import ai_usage
    try:
        b = ai_usage.set_budget(body.monthly_usd)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(p, "ai.budget", {"monthly_usd": body.monthly_usd}, "ok", None, "interface", "safe")
    ai_usage.check_budget(force=True)
    return b


class PriceIn(BaseModel):
    model: str
    input: float | None = None
    cached: float | None = None
    output: float | None = None


@router.put("/prices")
def ai_price(body: PriceIn, p: Principal = Depends(local_only)):
    from core import ai_usage
    try:
        r = ai_usage.set_price(body.model, body.input, body.cached, body.output)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(p, "ai.price", {"model": body.model}, "ok", None, "interface", "safe")
    return r


class HardLimitIn(BaseModel):
    hard_limit_usd: float | None = None


@router.put("/hard-limit")
def ai_hard_limit(body: HardLimitIn, p: Principal = Depends(local_only)):
    """A monthly limit that paid AI calls never exceed. Desktop only: a phone can't raise the spending ceiling."""
    from core import ai_usage
    try:
        b = ai_usage.set_hard_limit(body.hard_limit_usd)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(p, "ai.hard_limit", {"hard_limit_usd": body.hard_limit_usd}, "ok", None, "interface", "moderate")
    return b


# ---------------------------------------------------------------- Serious Mode (core/serious_mode.py)
@router.get("/serious")
def serious_status(p: Principal = Auth):
    from core import serious_builds, serious_mode
    return {**serious_mode.status(), "missions": serious_builds.listing(10)}


class SeriousIn(BaseModel):
    on: bool


@router.post("/serious")
def serious_set(body: SeriousIn, p: Principal = Auth):
    from core import serious_mode
    via = p.client if p.client in ("desktop", "remote") else "system"
    r = serious_mode.activate(p.username, via) if body.on else serious_mode.deactivate(p.username, via)
    return {"on": r["on"], "message": r["message"]}


class SeriousSettingsIn(BaseModel):
    review: bool | None = None
    collaboration: bool | None = None
    max_tool_rounds: int | None = None
    max_output_tokens: int | None = None
    mission_budget_usd: float | None = None
    mission_hours: int | None = None
    max_iterations: int | None = None
    image_quality: str | None = None


@router.put("/serious/settings")
def serious_settings(body: SeriousSettingsIn, p: Principal = Auth):
    from core import serious_mode
    changes = body.model_dump(exclude_none=True)
    if not p.is_local and "mission_budget_usd" in changes and changes["mission_budget_usd"] > serious_mode.settings()["mission_budget_usd"]:
        raise HTTPException(403, "Raising the mission budget is done on the desktop.")
    try:
        r = serious_mode.set_settings(**changes)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(p, "serious_mode.settings", changes, "ok", None, "interface", "safe")
    return r


@router.get("/serious/missions/{mid}")
def serious_mission(mid: int, p: Principal = Auth):
    from core import serious_builds
    m = serious_builds.get(mid)
    if not m:
        raise HTTPException(404, "No such mission")
    return m


@router.post("/serious/missions/{mid}/stop")
def serious_mission_stop(mid: int, p: Principal = Auth):
    from core import serious_builds
    try:
        return serious_builds.stop(mid)
    except serious_builds.MissionError as exc:
        raise HTTPException(404, str(exc))


@router.get("/serious/state")
def serious_state(p: Principal = Auth):
    """Light state for the top-bar indicator."""
    from core import serious_builds, serious_mode
    return {**serious_mode.state(), "mission": serious_builds.running()}
