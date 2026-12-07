"""AI Development agent – surface and coordinate JARVIS's existing development capability, plus project analysis.

Two read-only tools: a whole-project analysis (languages, size, tests, git state) and an overview that aggregates the
development capability JARVIS already has (Developer agent + Studio, multi-agent orchestration, GitHub Repository
Manager, local models, build-mission history). Acting on a project – editing code, running tests, committing – stays
with the existing approval-gated Developer tools; this agent does not duplicate them."""
from __future__ import annotations

from core import aidev
from core.orchestration.registry import registry

AD = "aidev"
S = {"type": "string"}


def _p(req, **props):
    return {"type": "object", "properties": props, "required": req}


@registry.tool(AD, "aidev_overview", "AI Development Centre overview: the developer tools, orchestration/multi-agent "
               "tools, repository manager, local-model status and recent build missions JARVIS can draw on.", _p([]))
def aidev_overview(a):
    return aidev.capability_overview()


@registry.tool(AD, "aidev_analyze_project", "Analyse a project directory (in your home): languages, file and line "
               "counts, size, dependency manifests, whether it has tests, and git branch/revision/dirty state. "
               "Read-only.", _p(["path"], path=S))
def aidev_analyze_project(a):
    try:
        return aidev.analyze_project(a["path"])
    except aidev.DevError as exc:
        return {"error": str(exc)}
