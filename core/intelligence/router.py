"""Automatic model choice ("Auto") – opt-in, always explained, never silent.

When the owner picks Auto (as the default or for one conversation), each request is sorted into a kind of task and
sent to the strongest suitable model among the providers that are actually configured:

  quick     – greetings, short questions, simple actions      → a fast model (low latency for voice)
  code      – programming, debugging, errors, scripts        → the strongest coding model
  reasoning – planning, design, analysis, comparisons        → the strongest reasoning model
  research  – long documents, summaries of large material     → a long-context model

The reason is shown with every reply ("Auto: coding task → OpenAI · gpt-5.5"). Within an ongoing task the model is
kept (no switching back and forth mid-task) unless the new request needs a stronger tier. If the chosen model fails,
Auto – and only Auto – moves to the next candidate and says so; a model the owner picked by hand never changes.
Only models the provider really lists for this key are used (discovery), so a routing table entry that this account
cannot use is skipped, not guessed.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

AUTO = "auto"
STICKY_S = 15 * 60          # an ongoing task keeps its model for this long between messages
TIER = {"quick": 0, "research": 1, "reasoning": 2, "code": 2}
LABEL = {"quick": "quick request", "code": "coding task", "reasoning": "planning / reasoning task",
         "research": "long-material / research task"}

# strongest first; ids must match what the provider lists (dated variants of an id also match)
PREFS: dict[str, list[tuple[str, list[str]]]] = {
    "code": [("anthropic", ["claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-opus-4-8", "claude-sonnet-4-5"]),
             ("openai", ["gpt-5.5", "gpt-5.4", "gpt-5.3-codex", "gpt-5.2", "gpt-5.1", "gpt-5", "gpt-4.1"]),
             ("gemini", ["gemini-2.5-pro"])],
    "reasoning": [("anthropic", ["claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-opus-4-8"]),
                  ("openai", ["gpt-5.5", "gpt-5.4", "gpt-5.2", "gpt-5.1", "gpt-5", "o3", "gpt-4.1"]),
                  ("gemini", ["gemini-2.5-pro"])],
    "research": [("gemini", ["gemini-2.5-pro"]),
                 ("anthropic", ["claude-sonnet-5-5", "claude-opus-5-5", "claude-sonnet-4-5"]),
                 ("openai", ["gpt-4.1", "gpt-5.4", "gpt-5"])],
    "quick": [("openai", ["gpt-4.1-mini", "gpt-5.4-mini", "gpt-4o-mini"]),
              ("gemini", ["gemini-2.5-flash"]),
              ("anthropic", ["claude-haiku-4-5", "claude-sonnet-5-5"])],
}

_CODE = re.compile(r"\b(code|coding|program|script|function|class|bug|debug|traceback|exception|stack ?trace|error|"
                   r"compile|refactor|python|javascript|typescript|bash|regex|sql|api|endpoint|git|commit|unit test|"
                   r"pytest|syntax|module|install(?:ing)? (?:a )?package|dependency|crash(?:es|ed|ing)?|fix(?:ing)? (?:the|my|this|it))\b")
_REASON = re.compile(r"\b(plan|planning|design|architect|strategy|compare|comparison|pros and cons|trade-?offs?|analy[sz]e|"
                     r"analysis|evaluate|decide|decision|why does|explain why|step[- ]by[- ]step|roadmap|prove|"
                     r"reason(?:ing)? about|figure out|work out|best way|database|db|table|records|rows|query|"
                     r"audit log|statistics|stats|vulnerabilit|exploit|cve|pentest|penetration test|"
                     r"security (?:assessment|audit|review|finding)|threat model|remediat)\b")
_RESEARCH = re.compile(r"\b(summari[sz]e|summary|research|read (?:this|the) (?:document|article|paper|pdf)|"
                       r"long (?:document|article)|literature|sources|in depth|in-depth|report on)\b")
_CODEISH = re.compile(r"```|Traceback \(most recent|^\s*(def|class|import|from|function|const|let)\s", re.M)


def classify(text: str) -> str:
    t = (text or "").lower()
    if _CODEISH.search(text or "") or _CODE.search(t):
        return "code"
    if len(t) > 6000 or _RESEARCH.search(t):
        return "research"
    if _REASON.search(t) or len(t) > 600:
        return "reasoning"
    return "quick"


@dataclass
class Route:
    pid: str
    model: str
    task: str
    reason: str
    candidates: list[tuple[str, str]] = field(default_factory=list)   # in order, including the chosen one
    switched: bool = False                                              # different from the previous reply's model


def _match(available: list[str], want: str) -> str | None:
    if want in available:
        return want
    dated = sorted(a for a in available if a.startswith(want + "-20"))
    return dated[-1] if dated else None


def candidates(task: str) -> list[tuple[str, str]]:
    """Usable (provider, model) pairs for a task, strongest first – configured providers and listed models only."""
    from core.intelligence import providers
    first: list[tuple[str, str]] = []
    second: list[tuple[str, str]] = []      # each provider's runner-up, tried after every provider's best
    for pid, wants in PREFS[task]:
        prov = providers.get(pid)
        if not prov.configured()[0]:
            continue
        try:
            avail = prov.list_models()
        except providers.ProviderError:
            continue
        found = [m for m in (_match(avail, w) for w in wants) if m]
        if found:
            first.append((pid, found[0]))
        if len(found) > 1:
            second.append((pid, found[1]))
    out = first + second
    if not out:      # nothing in the table is usable: the providers' own chosen models, as a last resort
        for pid in ("openai", "anthropic", "gemini", "ollama", "custom"):
            prov = providers.get(pid)
            if prov.configured()[0] and providers.model_for(pid):
                out.append((pid, providers.model_for(pid)))
    return out


def route(conversation_id: int | None, text: str) -> Route:
    from backend.services import kv
    from core.intelligence import providers
    from core import serious_mode
    serious = serious_mode.active()
    task = serious_mode.serious_task(classify(text)) if serious else classify(text)
    cands = candidates(task)
    if not cands:
        raise providers.ProviderError("Auto has no configured AI provider to choose from (Settings → API keys).", "not_configured")
    state = (kv.get("ai_auto_state", {}) or {}).get(str(conversation_id)) if conversation_id is not None else None
    prev = providers.parse(state.get("spec")) if state else None
    fresh = bool(state) and time.time() - state.get("at", 0) < STICKY_S
    pid, model = cands[0]
    reason = (f"Serious Mode: {LABEL[task]} → strongest available, effort {serious_mode.effort_preview((pid, model))}"
              if serious else f"Auto: {LABEL[task]} → strongest available")
    if prev and fresh and TIER[task] <= TIER.get(state.get("task", "quick"), 0) and prev != (pid, model):
        # ongoing task: keep its (equal or stronger) model rather than switching mid-task
        if providers.get(prev[0]).configured()[0]:
            pid, model = prev
            task = state.get("task", task)
            reason = f"{'Serious Mode' if serious else 'Auto'}: kept for the ongoing {LABEL[task]}"
            cands = [prev] + [c for c in cands if c != prev]
    switched = bool(prev) and prev != (pid, model)
    return Route(pid, model, task, reason, cands, switched)


def remember(conversation_id: int | None, r: Route, used: tuple[str, str]) -> None:
    if conversation_id is None:
        return
    from backend.services import kv
    st = kv.get("ai_auto_state", {}) or {}
    st[str(conversation_id)] = {"spec": f"{used[0]}:{used[1]}", "task": r.task, "at": time.time()}
    if len(st) > 300:                                     # keep the newest conversations only
        st = dict(sorted(st.items(), key=lambda kv_: kv_[1]["at"])[-200:])
    kv.set("ai_auto_state", st)


def is_auto(conversation_id: int | None) -> bool:
    from backend.services import kv
    from core import serious_mode
    if serious_mode.active():          # Serious Mode always picks the strongest model per task (and says which)
        return True
    if conversation_id is not None:
        own = (kv.get("ai_conversation_models", {}) or {}).get(str(conversation_id))
        if own:
            return own == AUTO
    return kv.get("ai_provider", "openai") == AUTO
