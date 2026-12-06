"""Serious Mode specialist team: several AI models work on one problem in roles, challenge each other, and JARVIS
combines their work into one final result.

Roles and the kind of model each needs (strongest available per kind, core/intelligence/router.py):

  planner, architect, security, reviewer, synthesis → reasoning      programmer, debugger, qa → code      researcher → research

Critics (security, qa, reviewer) are given a *different* model from the author roles whenever one is available, so the
review is genuinely independent; with only one provider configured that means a different model of that provider,
which ``assignments`` reports honestly. Text only: the team proposes and reviews – it never acts on the computer
(actions still go through JARVIS's tools and approvals)."""
from __future__ import annotations

import time

ROLES: dict[str, tuple[str, str]] = {
    "planner": ("reasoning", "Project planner: break the goal into clear deliverables, milestones, risks and acceptance criteria."),
    "researcher": ("research", "Researcher: the technical facts, constraints, standards and options that matter, with what is uncertain."),
    "architect": ("reasoning", "Architect: the design – components, data, interfaces, technology choices with trade-offs."),
    "programmer": ("code", "Programmer: how to implement it – structure, key code, edge cases, how it is tested."),
    "debugger": ("code", "Debugger: likely failure modes, how to detect, reproduce and fix them."),
    "security": ("reasoning", "Security auditor: CHALLENGE the work so far – vulnerabilities, secrets, permissions, abuse, data loss."),
    "qa": ("code", "Quality assurance: CHALLENGE the work so far – missing tests, unclear requirements, regressions, usability."),
    "reviewer": ("reasoning", "Final reviewer: CHALLENGE everything above – contradictions, weak assumptions, gaps; state what must change."),
}
CRITICS = {"security", "qa", "reviewer"}
DEFAULT_TEAM = ["planner", "researcher", "architect", "security", "qa", "reviewer"]
CODE_TEAM = ["planner", "architect", "programmer", "debugger", "security", "qa", "reviewer"]


def assignments(roles: list[str]) -> dict[str, str]:
    """role -> 'provider:model'. Critics get a different model from the authors when one exists."""
    from core.intelligence import router
    out: dict[str, str] = {}
    authors: set[tuple[str, str]] = set()
    for role in roles:
        kind = ROLES[role][0]
        cands = router.candidates(kind) or router.candidates("reasoning")
        if not cands:
            continue
        pick = cands[0]
        if role in CRITICS:
            other = [c for c in cands + router.candidates("reasoning") + router.candidates("code") if c not in authors]
            other_provider = [c for c in other if c[0] not in {a[0] for a in authors}]
            pick = (other_provider or other or [pick])[0]
        else:
            authors.add(pick)
        out[role] = f"{pick[0]}:{pick[1]}"
    return out


def _ask(spec: str, system: str, prompt: str, purpose: str, max_tokens: int) -> str:
    from core.intelligence import providers
    pid, model = providers.parse(spec)
    return (providers.get(pid).round(model, [{"role": "system", "content": system}, {"role": "user", "content": prompt}], [],
                                     max_tokens=max_tokens, purpose=purpose).content or "").strip()


def collaborate(goal: str, context: str = "", roles: list[str] | None = None, max_tokens: int = 3500) -> dict:
    """Run the team in sequence (each sees the work so far), then a synthesis by the strongest reasoning model."""
    from core.intelligence import providers, router
    roles = [r for r in (roles or DEFAULT_TEAM) if r in ROLES]
    if not roles:
        raise ValueError(f"Choose roles from: {', '.join(ROLES)}")
    team = assignments(roles)
    if not team:
        raise providers.ProviderError("No AI provider is configured for the specialist team (Settings → API keys).", "not_configured")
    t0 = time.time()
    work: list[dict] = []
    for role in roles:
        spec = team.get(role)
        if not spec:
            continue
        so_far = "\n\n".join(f"## {w['role']} ({w['model']})\n{w['text']}" for w in work)[-30000:]
        system = (f"You are the {role} on a team of specialist AI models working for JARVIS. {ROLES[role][1]} Be concrete and "
                  "specific to this goal. Where you disagree with a teammate, say so and why. No filler.")
        prompt = f"Goal:\n{goal}\n" + (f"\nContext:\n{context[:12000]}\n" if context else "") + (f"\nWork so far:\n{so_far}" if so_far else "")
        try:
            text = _ask(spec, system, prompt, f"team:{role}", max_tokens)
        except providers.ProviderError as exc:
            if exc.kind == "budget":
                raise
            text = f"(unavailable: {exc})"
        work.append({"role": role, "model": spec, "text": text})
    syn = router.candidates("reasoning")
    syn_spec = f"{syn[0][0]}:{syn[0][1]}" if syn else work[0]["model"]
    transcript = "\n\n".join(f"## {w['role']} ({w['model']})\n{w['text']}" for w in work)[-60000:]
    final = _ask(syn_spec, "You are JARVIS. Combine your specialist team's work into ONE final result for the owner: the "
                 "agreed answer or plan, how each challenge was resolved (accepted or rejected, with reason), remaining risks "
                 "and open questions. Accuracy over agreement – if the critics were right, the result must change.",
                 f"Goal:\n{goal}\n\nTeam work:\n{transcript}", "team:synthesis", max(max_tokens, 6000))
    return {"goal": goal, "team": team, "synthesis_model": syn_spec, "contributions": work, "final": final,
            "seconds": round(time.time() - t0, 1)}
