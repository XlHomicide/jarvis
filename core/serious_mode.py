"""Serious Mode – JARVIS's second operating configuration (the first is Normal Mode: efficient everyday help).

One central switch every part of JARVIS reads:

* model choice – the router sends every request to the strongest available model for its kind of task (never Auto's
  quick/cheap tier), background work and specialist agents too, and the development engine uses its strongest code /
  reasoning models (core/intelligence/router.py, providers.py, evolution/development.py);
* reasoning effort – the highest level each provider/model actually accepts (``effort``); where an API does not allow
  raising it, ``capabilities()`` says so instead of pretending;
* longer sessions – more tool rounds per request, larger output budgets;
* independent review – important replies are checked by a different model and corrected if it finds real problems
  (``review_reply``); multi-model specialist collaboration lives in core/serious_team.py, overnight builds in
  core/serious_builds.py;
* spending – every call is recorded and priced (core/ai_usage.py); a hard monthly limit, if the owner set one, is never
  exceeded; each build mission has its own budget.

Turning Serious Mode off ("Normal Mode") restores the normal selection for conversations at once. A build mission that
is running keeps the Serious configuration until it finishes (``forced``), as the owner asked."""
from __future__ import annotations

import contextvars
import time
from contextlib import contextmanager

from core.events import bus

CONFIRM = "Serious Mode activated. Maximum intelligence and quality configuration enabled."
OFF_TEXT = "Normal Mode restored. Efficient everyday model selection and resource settings are back."
DEFAULTS = {"review": True, "collaboration": True, "max_tool_rounds": 40, "max_output_tokens": 32000,
            "mission_budget_usd": 10.0, "mission_hours": 10, "max_iterations": 12, "image_quality": "high"}
NORMAL_TOOL_ROUNDS = 8
# Claude models that accept effort "max" (Anthropic model docs, checked 2026-12-06); older ones top out at "high"
CLAUDE_MAX_EFFORT = ("claude-opus-5", "claude-sonnet-5", "claude-haiku-5", "claude-fable-5", "claude-mythos-5")
_forced: contextvars.ContextVar[bool] = contextvars.ContextVar("serious_forced", default=False)


def _kv():
    from backend.services import kv
    return kv


# ------------------------------------------------------------------ state
def state() -> dict:
    s = _kv().get("serious_mode", {}) or {}
    return {"on": bool(s.get("on")), "since": s.get("since"), "by": s.get("by"), "via": s.get("via")}


def active() -> bool:
    """True when Serious Mode is on, or inside a build mission that runs in the Serious configuration."""
    return _forced.get() or state()["on"]


@contextmanager
def forced():
    """Run a block (a build mission's thread) in the Serious configuration even if the owner returns to Normal Mode."""
    tok = _forced.set(True)
    try:
        yield
    finally:
        _forced.reset(tok)


def settings() -> dict:
    return {**DEFAULTS, **(_kv().get("serious_settings", {}) or {})}


def set_settings(**changes) -> dict:
    cur = _kv().get("serious_settings", {}) or {}
    for k, v in changes.items():
        if v is None or k not in DEFAULTS:
            continue
        if k in ("review", "collaboration"):
            v = bool(v)
        elif k == "image_quality":
            if v not in ("low", "medium", "high"):
                raise ValueError("image_quality must be low, medium or high")
        else:
            v = float(v) if k == "mission_budget_usd" else int(v)
            lo, hi = {"max_tool_rounds": (8, 80), "max_output_tokens": (4000, 64000), "mission_budget_usd": (0.5, 500),
                      "mission_hours": (1, 24), "max_iterations": (1, 40)}[k]
            if not lo <= v <= hi:
                raise ValueError(f"{k} must be between {lo} and {hi}")
        cur[k] = v
    _kv().set("serious_settings", cur)
    return settings()


def activate(by: str = "owner", via: str = "desktop") -> dict:
    was = state()["on"]
    _kv().set("serious_mode", {"on": True, "since": state()["since"] if was else time.time(), "by": by, "via": via})
    st = status()
    bus.publish("serious.mode", {"on": True, "via": via})
    if not was:
        from security.policy import audit
        from security.auth import Principal
        audit(Principal(username=by, client=via if via in ("desktop", "remote") else "system"), "serious_mode.on", {"via": via},
              "ok", None, "interface", "safe")
    return {**st, "changed": not was, "message": confirmation(st)}


def deactivate(by: str = "owner", via: str = "desktop") -> dict:
    was = state()["on"]
    _kv().set("serious_mode", {"on": False, "since": None, "by": by, "via": via})
    bus.publish("serious.mode", {"on": False, "via": via})
    if was:
        from security.policy import audit
        from security.auth import Principal
        audit(Principal(username=by, client=via if via in ("desktop", "remote") else "system"), "serious_mode.off", {"via": via},
              "ok", None, "interface", "safe")
    from core import serious_builds
    running = serious_builds.running()
    msg = OFF_TEXT + (f" Build mission #{running['id']} keeps running in the Serious configuration until it finishes."
                      if running else "")
    return {**status(), "changed": was, "message": msg}


def confirmation(st: dict | None = None) -> str:
    """The required spoken confirmation, followed by an honest note when the strongest configuration is not fully
    available (never claim more than the infrastructure provides)."""
    st = st or status()
    gaps = st["capabilities"]["limits"]
    if not st["capabilities"]["any_cloud"]:
        return CONFIRM + " But no cloud AI provider is configured, so I can't actually reach a strong model."
    return CONFIRM + (f" Limits: {gaps[0]}" + (f" (+{len(gaps) - 1} more in Serious Mode settings)." if len(gaps) > 1 else "")
                      if gaps else "")


# ------------------------------------------------------------------ configuration read by the rest of JARVIS
def effort(pid: str, model: str) -> str:
    """Reasoning effort to send to a provider for a model."""
    if not active():
        return _kv().get("ai_effort", "low")
    if pid == "anthropic":
        return "max" if model.startswith(CLAUDE_MAX_EFFORT) else "high"
    return "high"


def tool_rounds() -> int:
    return settings()["max_tool_rounds"] if active() else NORMAL_TOOL_ROUNDS


def output_tokens(default: int | None) -> int | None:
    if not active():
        return default
    return max(default or 0, settings()["max_output_tokens"])


def serious_task(task: str) -> str:
    """Serious Mode never uses the quick or long-context tiers (whose models are weaker): everyday and research
    requests go to the strongest reasoning model, code to the strongest code model."""
    return "code" if task == "code" else "reasoning"


# ------------------------------------------------------------------ transparency
def capabilities() -> dict:
    """What the strongest configuration can really use right now – measured from configured providers and the
    models they list, not assumed."""
    from core.intelligence import providers, router
    provs = {}
    for pid in ("openai", "anthropic", "gemini", "ollama", "custom"):
        ok, why = providers.get(pid).configured()
        provs[pid] = {"configured": ok, "status": why}
    tasks = {}
    for t in ("code", "reasoning", "research"):
        c = router.candidates(serious_task(t))
        tasks[t] = {"label": router.LABEL[t], "model": f"{c[0][0]}:{c[0][1]}" if c else None,
                    "effort": effort_preview(c[0]) if c else None,
                    "fallbacks": [f"{p}:{m}" for p, m in c[1:4]],
                    "best_possible": f"{router.PREFS[serious_task(t)][0][0]}:{router.PREFS[serious_task(t)][0][1][0]}"}
    limits = []
    best_missing = [t for t, v in tasks.items() if v["model"] and not v["model"].startswith(v["best_possible"].split(":")[0] + ":")]
    unconfigured = [providers.get(p).name for p in ("anthropic", "gemini") if not provs[p]["configured"]]
    if unconfigured:
        limits.append(f"{' and '.join(unconfigured)} not configured (no API key), so their models can't be used or act as "
                      "independent reviewers from another provider")
    if best_missing:
        limits.append("the strongest model in JARVIS's table isn't available for " + ", ".join(best_missing) + " – using the best one you have")
    if provs["openai"]["configured"]:
        limits.append("OpenAI tool-using chat runs at the model's default reasoning effort: the Chat Completions API rejects "
                      "tools together with reasoning_effort for GPT-5.4 and later; replies without tools and reviews use 'high'")
    reviewers = {p for t in tasks.values() for p in [t["model"]] + t["fallbacks"] if p}
    if not reviewers:
        limits.insert(0, "no cloud AI model is usable right now (add an API key in Settings → API keys)")
    elif len({r.split(":")[0] for r in reviewers}) < 2:
        limits.append("independent reviews come from a different model of the same provider, not a different provider")
    media = {"image": "OpenAI gpt-image-1 (quality high)" if provs["openai"]["configured"] else None,
             "speech": "Kokoro bm_george (local, the only voice)", "transcription": "Whisper (local), cloud fallback",
             "video_generation": None, "music_generation": None}
    limits.append("no video- or music-generation model is configured – those tasks can't be done")
    return {"providers": provs, "tasks": tasks, "media": media, "limits": limits,
            "any_cloud": any(provs[p]["configured"] for p in ("openai", "anthropic", "gemini", "custom"))}


def effort_preview(choice: tuple[str, str]) -> str:
    pid, model = choice
    return "max" if pid == "anthropic" and model.startswith(CLAUDE_MAX_EFFORT) else "high"


def status() -> dict:
    from core import ai_usage, serious_builds
    st = state()
    try:
        caps = capabilities()
    except Exception as exc:          # a provider listing failed: report it rather than hide the status
        caps = {"providers": {}, "tasks": {}, "media": {}, "limits": [f"capability check failed: {exc}"], "any_cloud": False}
    s = ai_usage.summary(1)
    return {**st, "settings": settings(), "capabilities": caps,
            "spend": {"month_usd": s["month"]["cost"], "projection_usd": s["month"]["projection"],
                      "budget_usd": s["budget"]["monthly_usd"], "hard_limit_usd": s["budget"].get("hard_limit_usd")},
            "mission": serious_builds.running()}


def describe() -> str:
    """Short spoken/text status."""
    st = status()
    t = st["capabilities"]["tasks"]
    head = "Serious Mode is ON" if st["on"] else "Serious Mode is OFF – Normal Mode is active"
    models = "; ".join(f"{v['label']}: {v['model']} (effort {v['effort']})" for v in t.values() if v.get("model")) or "no model available"
    spend = f"This month's estimated AI spend is ${st['spend']['month_usd']:.2f}"
    if st["spend"]["hard_limit_usd"]:
        spend += f" of a ${st['spend']['hard_limit_usd']:.2f} hard limit"
    m = st["mission"]
    return (f"{head}. {'Models in use' if st['on'] else 'In Serious Mode I would use'} – {models}. {spend}."
            + (f" Build mission #{m['id']} is {m['status']} ({m['phase']})." if m else ""))


# ------------------------------------------------------------------ independent review of important replies
REVIEW_SYSTEM = ("You are an independent senior reviewer checking another AI's answer to the owner of JARVIS before it is "
                 "final. Check: factual accuracy, correctness of any code or commands, whether it fully answers the question, "
                 "security or safety problems, and claims that are not supported. The answer may report results of actions "
                 "you cannot see – do not call those wrong unless they are internally inconsistent. Ignore style and length. "
                 'Reply with one JSON object: {"verdict": "ok" | "issues", "issues": [short, specific problems]}.')
REVISE_SYSTEM = ("You are JARVIS. An independent reviewer found problems in your previous answer. Write the corrected, complete "
                 "final answer. Fix every valid issue; if an issue is wrong, keep your original point and say briefly why. "
                 "Do not mention the review process except one short line at the end listing what you corrected.")


def should_review(reply: str, route: str | None, actions: list) -> bool:
    if not active() or not settings()["review"] or len(reply or "") < 200:
        return False
    if any(a.get("pending_approval") for a in actions):
        return False
    return bool(route) and route.startswith("Serious Mode")


def review_reply(question: str, reply: str, author: str) -> dict:
    """A different model checks the reply; if it finds real issues, the author model writes the corrected answer.
    Returns {"verdict", "reviewer", "issues", "revised"} – never raises (an unavailable reviewer is reported)."""
    import json as _json
    from core.intelligence import providers
    from evolution.development import _parse_json, reviewer_for
    a = providers.parse(author)
    if not a:
        return {"verdict": "unavailable", "reviewer": None, "issues": [], "revised": None}
    rev = reviewer_for(a)
    if not rev:
        return {"verdict": "unavailable", "reviewer": None, "issues": [], "revised": None,
                "note": "no second model is configured to review"}
    try:
        r = providers.get(rev[0]).round(rev[1], [{"role": "system", "content": REVIEW_SYSTEM},
                                                 {"role": "user", "content": f"Question:\n{question[:8000]}\n\nAnswer:\n{reply[:20000]}"}],
                                        [], max_tokens=3000, purpose="serious-review")
        out = _parse_json(r.content)
    except Exception as exc:
        return {"verdict": "unavailable", "reviewer": f"{rev[0]}:{rev[1]}", "issues": [], "revised": None,
                "note": providers.redact(str(exc))[:200]}
    issues = [str(i)[:400] for i in (out.get("issues") or [])][:8]
    if out.get("verdict") != "issues" or not issues:
        return {"verdict": "ok", "reviewer": f"{rev[0]}:{rev[1]}", "issues": [], "revised": None}
    try:
        r2 = providers.get(a[0]).round(a[1], [{"role": "system", "content": REVISE_SYSTEM},
                                              {"role": "user", "content": f"Question:\n{question[:8000]}\n\nYour answer:\n{reply[:20000]}\n\n"
                                                                          f"Reviewer's issues:\n{_json.dumps(issues, indent=1)}"}],
                                       [], max_tokens=8000, purpose="serious-revise")
        revised = (r2.content or "").strip() or None
    except Exception as exc:
        return {"verdict": "issues", "reviewer": f"{rev[0]}:{rev[1]}", "issues": issues, "revised": None,
                "note": f"revision failed: {providers.redact(str(exc))[:200]}"}
    return {"verdict": "issues", "reviewer": f"{rev[0]}:{rev[1]}", "issues": issues, "revised": revised}
