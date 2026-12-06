"""AI Model Manager – usage and cost.

Every cloud AI call already records its tokens in ``api_usage`` (engine.record_usage; image generation in core/media.py).
This module turns them into money: per provider, model, feature and day, month to date with a projection, and an optional
monthly budget that warns (notification + phone push) at 80 % and 100 %. It never blocks a call, because a silent stop
would break the assistant mid-task; the owner decides what to change.

Prices are list prices per million tokens in US dollars, checked 2026-12-06 (Claude: Anthropic's model documentation;
OpenAI: published price lists). They are *estimates*: the provider's invoice is the truth. The owner can override any
model's price, and models with no known price are shown as "price unknown", never as free. Local models (Ollama) cost $0.
"""
from __future__ import annotations

import calendar
import contextvars
import re
import threading
import time
from datetime import datetime

from database.db import db

PRICES_CHECKED = "2026-12-06"
# model id (prefix match, longest first) -> (input, cached input, output) USD per 1M tokens
DEFAULT_PRICES: dict[str, tuple[float, float, float]] = {
    # OpenAI
    "gpt-5.5": (5.00, 0.50, 30.00),
    "gpt-5.4": (2.50, 0.25, 15.00),
    "gpt-5-mini": (0.25, 0.025, 2.00),
    "gpt-5-nano": (0.05, 0.005, 0.40),
    "gpt-5": (1.25, 0.125, 10.00),
    "gpt-4.1-mini": (0.40, 0.10, 1.60),
    "gpt-4.1-nano": (0.10, 0.025, 0.40),
    "gpt-4.1": (2.00, 0.50, 8.00),
    "gpt-4o-mini": (0.15, 0.075, 0.60),
    "gpt-4o": (2.50, 1.25, 10.00),
    "gpt-image-1": (5.00, 1.25, 40.00),        # text input / image output tokens
    # Anthropic (cache reads per Anthropic's docs)
    "claude-fable-5-2": (8.00, 0.20, 40.00),
    "claude-fable-5-1": (10.00, 0.25, 50.00),
    "claude-opus-5-5": (4.00, 0.20, 20.00),
    "claude-opus-5": (5.00, 0.50, 25.00),
    "claude-sonnet-5-5": (2.00, 0.10, 10.00),
    "claude-sonnet-5": (2.00, 0.20, 10.00),
    "claude-haiku-5-5": (0.10, 0.01, 0.50),    # prompts ≤100K tokens (longer prompts cost 5×)
}
FREE_PROVIDERS = {"ollama"}
WARN_AT = 0.8
_budget_check = [0.0]
_lock = threading.Lock()


def _kv():
    from backend.services import kv
    return kv


def overrides() -> dict:
    return _kv().get("ai_price_overrides", {}) or {}


def set_price(model: str, inp: float | None, cached: float | None = None, out: float | None = None) -> dict:
    """Override one model's price (USD per 1M tokens). inp=None removes the override."""
    model = model.strip()
    if not re.fullmatch(r"[\w.:/-]{1,80}", model):
        raise ValueError("Model id may contain letters, digits and . : / - _")
    o = overrides()
    if inp is None:
        o.pop(model, None)
    else:
        vals = [float(inp), float(cached if cached is not None else inp), float(out if out is not None else 0)]
        if any(v < 0 or v > 1000 for v in vals):
            raise ValueError("Prices must be between 0 and 1000 dollars per million tokens")
        o[model] = vals
    _kv().set("ai_price_overrides", o)
    return {"model": model, "price": o.get(model)}


def price_for(provider: str, model: str | None) -> tuple[tuple[float, float, float] | None, str]:
    """(price, source) – source is 'local', 'yours', 'list' or 'unknown'."""
    if provider in FREE_PROVIDERS:
        return (0.0, 0.0, 0.0), "local"
    m = (model or "").lower()
    o = overrides()
    if model in o:
        return tuple(o[model]), "yours"
    for k in DEFAULT_PRICES:     # exact id, or a dated / "-latest" snapshot of it – never a different model (gpt-5 ≠ gpt-5.5)
        if m == k or re.fullmatch(re.escape(k) + r"-(\d{4}-\d{2}-\d{2}|\d{8}|latest)", m):
            return DEFAULT_PRICES[k], "list"
    return None, "unknown"


def cost(provider: str, model: str | None, prompt: int, completion: int, cached: int = 0) -> float | None:
    p, _ = price_for(provider, model)
    if p is None:
        return None
    cached = min(cached or 0, prompt or 0)
    return ((prompt - cached) * p[0] + cached * p[1] + completion * p[2]) / 1_000_000


def _rows(since: float) -> list[dict]:
    return db.query("SELECT provider, model, purpose, prompt_tokens AS p, completion_tokens AS c, COALESCE(cached_tokens,0) AS k, "
                    "created_at FROM api_usage WHERE created_at > ?", (since,))


def _feature(purpose: str | None) -> str:
    p = (purpose or "other").lower()
    for key, name in (("mission:", "Serious builds"), ("serious-", "Serious reviews"), ("team:", "Specialist team"),
                      ("chat", "Chat & voice"), ("agent:", "Agents"), ("factory", "Self-development"), ("dev-", "Developer Studio"),
                      ("repair", "Self-repair"), ("self-analysis", "Self-development"), ("briefing", "Briefings"),
                      ("media", "Media Studio"), ("image", "Image generation"), ("research", "Research"),
                      ("model_test", "Model tests"), ("ext:", "Extensions"), ("automation", "Automations"), ("background", "Background")):
        if p.startswith(key) or key in p:
            return name
    return purpose or "Other"


def summary(days: int = 30) -> dict:
    days = max(1, min(int(days), 366))
    t = time.time()
    since = t - days * 86400
    now = datetime.now()
    month_start = datetime(now.year, now.month, 1).timestamp()
    rows = _rows(min(since, month_start))
    by_model: dict[tuple, dict] = {}
    by_feature: dict[str, dict] = {}
    by_provider: dict[str, dict] = {}
    daily: dict[str, dict] = {}
    tot = {"calls": 0, "prompt": 0, "completion": 0, "cached": 0, "cost": 0.0, "unpriced_calls": 0}
    month = {"cost": 0.0, "calls": 0, "unpriced_calls": 0}
    for r in rows:
        c = cost(r["provider"], r["model"], r["p"] or 0, r["c"] or 0, r["k"] or 0)
        if r["created_at"] >= month_start:
            month["calls"] += 1
            if c is None:
                month["unpriced_calls"] += 1
            else:
                month["cost"] += c
        if r["created_at"] < since:
            continue
        tot["calls"] += 1
        tot["prompt"] += r["p"] or 0
        tot["completion"] += r["c"] or 0
        tot["cached"] += r["k"] or 0
        if c is None:
            tot["unpriced_calls"] += 1
        else:
            tot["cost"] += c
        for bucket, key, extra in ((by_model, (r["provider"], r["model"]), {"provider": r["provider"], "model": r["model"]}),
                                   (by_feature, _feature(r["purpose"]), {"feature": _feature(r["purpose"])}),
                                   (by_provider, r["provider"], {"provider": r["provider"]})):
            b = bucket.setdefault(key, {**extra, "calls": 0, "prompt": 0, "completion": 0, "cached": 0, "cost": 0.0, "unpriced_calls": 0})
            b["calls"] += 1
            b["prompt"] += r["p"] or 0
            b["completion"] += r["c"] or 0
            b["cached"] += r["k"] or 0
            if c is None:
                b["unpriced_calls"] += 1
            else:
                b["cost"] += c
        day = datetime.fromtimestamp(r["created_at"]).strftime("%Y-%m-%d")
        d = daily.setdefault(day, {"day": day, "calls": 0, "cost": 0.0, "tokens": 0})
        d["calls"] += 1
        d["tokens"] += (r["p"] or 0) + (r["c"] or 0)
        d["cost"] += c or 0.0
    for m in by_model.values():
        p, src = price_for(m["provider"], m["model"])
        m["price"], m["price_source"] = (list(p) if p else None), src
    dim = calendar.monthrange(now.year, now.month)[1]
    elapsed_days = max((t - month_start) / 86400, 1 / 24)
    projection = month["cost"] / elapsed_days * dim if elapsed_days >= 1 else None   # under a day: too little to project
    b = budget()
    rnd = lambda d: {k: (round(v, 4) if isinstance(v, float) else v) for k, v in d.items()}   # noqa: E731
    return {"days": days, "totals": rnd(tot), "month": {**rnd(month), "projection": round(projection, 2) if projection is not None else None,
                                                         "name": now.strftime("%B %Y"), "days_in_month": dim},
            "budget": b, "budget_used": round(month["cost"] / b["monthly_usd"], 3) if b["monthly_usd"] else None,
            "by_provider": sorted(map(rnd, by_provider.values()), key=lambda x: -x["cost"]),
            "by_model": sorted(map(rnd, by_model.values()), key=lambda x: (-x["cost"], -x["calls"])),
            "by_feature": sorted(map(rnd, by_feature.values()), key=lambda x: (-x["cost"], -x["calls"])),
            "daily": [rnd(daily[k]) for k in sorted(daily)],
            "prices": {"checked": PRICES_CHECKED, "overrides": overrides(),
                       "note": "Estimates from list prices; your provider's invoice is the final figure."}}


def budget() -> dict:
    b = _kv().get("ai_budget", {}) or {}
    return {"monthly_usd": b.get("monthly_usd") or None, "hard_limit_usd": b.get("hard_limit_usd") or None,
            "warned": b.get("warned", {})}


def set_hard_limit(usd: float | None) -> dict:
    """A monthly limit that is never exceeded: paid AI calls are refused (with a clear message) before they could
    cross it. Local models keep working. None removes it."""
    if usd is not None and not (0 < float(usd) <= 100000):
        raise ValueError("Hard limit must be between $0 and $100,000 a month (or empty for none)")
    b = _kv().get("ai_budget", {}) or {}
    b["hard_limit_usd"] = float(usd) if usd else None
    _kv().set("ai_budget", b)
    _month_cache[:] = [0.0, 0.0]
    return budget()


class BudgetExceeded(Exception):
    pass


# a build mission sets a scope: a callable returning (spent so far, mission budget) checked before each of its calls
scope: contextvars.ContextVar = contextvars.ContextVar("ai_budget_scope", default=None)
# a build mission tags its usage rows ("mission:7|team:planner") so its own spend can be measured
usage_tag: contextvars.ContextVar = contextvars.ContextVar("ai_usage_tag", default=None)


_month_cache = [0.0, 0.0]          # [computed at, month-to-date cost]


def month_spent(fresh: bool = False) -> float:
    if fresh or time.time() - _month_cache[0] > 20:
        now = datetime.now()
        start = datetime(now.year, now.month, 1).timestamp()
        total = 0.0
        for r in _rows(start):
            total += cost(r["provider"], r["model"], r["p"] or 0, r["c"] or 0, r["k"] or 0) or 0.0
        _month_cache[:] = [time.time(), total]
    return _month_cache[1]


def estimate(provider: str, model: str | None, prompt_chars: int, max_out: int | None) -> float:
    """Worst-case cost of one call before it is made (≈3 characters per token, the full output budget used).
    An unknown price counts as the most expensive listed model – never as free."""
    p, _ = price_for(provider, model)
    if p is None:
        p = max(DEFAULT_PRICES.values(), key=lambda x: x[2])
    return (prompt_chars / 3 * p[0] + (max_out or 4000) * p[2]) / 1_000_000


def guard(provider: str, model: str | None, prompt_chars: int, max_out: int | None, extra_limit: tuple[float, float] | None = None) -> None:
    """Raise BudgetExceeded if this call could take spending past the owner's hard monthly limit, or past
    ``extra_limit`` = (already spent, limit) of a build mission. Local providers are free and never blocked."""
    if provider in FREE_PROVIDERS:
        return
    est = estimate(provider, model, prompt_chars, max_out)
    hard = budget()["hard_limit_usd"]
    if hard:
        spent = month_spent()
        if spent + est > hard:
            raise BudgetExceeded(f"This call could take this month's AI spending (≈${spent:.2f}) past your hard limit of "
                                 f"${hard:.2f}. I haven't made it. Raise the limit in AI Model Manager, or use a local model.")
    if extra_limit is None and scope.get() is not None:
        extra_limit = scope.get()()
    if extra_limit and extra_limit[0] + est > extra_limit[1]:
        raise BudgetExceeded(f"The mission budget of ${extra_limit[1]:.2f} would be exceeded (≈${extra_limit[0]:.2f} spent).")


def set_budget(monthly_usd: float | None) -> dict:
    if monthly_usd is not None and not (0 < float(monthly_usd) <= 100000):
        raise ValueError("Budget must be between $0 and $100,000 a month (or empty for none)")
    b = _kv().get("ai_budget", {}) or {}
    b["monthly_usd"] = float(monthly_usd) if monthly_usd else None
    _kv().set("ai_budget", b)
    _budget_check[0] = 0.0
    return budget()


def check_budget(force: bool = False) -> str | None:
    """Warn once per month at 80 % and once at 100 %. Cheap: runs at most every 5 minutes (called after AI calls)."""
    with _lock:
        if not force and time.time() - _budget_check[0] < 300:
            return None
        _budget_check[0] = time.time()
    b = _kv().get("ai_budget", {}) or {}
    limit = b.get("monthly_usd")
    if not limit:
        return None
    s = summary(1)
    spent = s["month"]["cost"]
    key = datetime.now().strftime("%Y-%m")
    warned = b.get("warned", {})
    level = "100" if spent >= limit else "80" if spent >= WARN_AT * limit else None
    if not level or warned.get(key) in (level, "100"):
        return None
    warned = {key: level}                                   # only the current month is remembered
    b["warned"] = warned
    _kv().set("ai_budget", b)
    from backend.services.notifications import notify
    msg = (f"AI spending this month is about ${spent:.2f} of your ${limit:.2f} budget"
           + (f" (projected ${s['month']['projection']:.2f})." if s["month"]["projection"] is not None else "."))
    notify("AI budget reached" if level == "100" else "AI budget 80% used", msg + " Nothing was stopped – change models or the "
           "budget in AI Model Manager.", level="warning" if level == "80" else "error", category="ai_budget")
    return level
