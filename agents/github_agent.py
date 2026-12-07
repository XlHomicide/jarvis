"""GitHub Repository Manager agent – discover, inspect and assess open-source repositories before integration.

Every tool here is read-only (GitHub REST API GETs): searching, reading README/structure/dependencies, maintenance
and security signals, and a structured integration scorecard. Nothing clones, downloads or executes repository code, so
all tools are safe. Actually integrating a repository remains a separate, deliberate, approval-gated action through the
module system – these tools only inform that decision."""
from __future__ import annotations

from core import github_repos as gh
from core.orchestration.registry import registry

GH = "repos"
S = {"type": "string"}


def _p(req, **props):
    return {"type": "object", "properties": props, "required": req}


@registry.tool(GH, "gh_search", "Search GitHub for repositories (sorted by stars). Returns name, description, stars, "
               "language, licence, last-push and whether archived. Read-only.", _p(["query"], query=S,
               limit={"type": "integer"}))
def gh_search(a):
    try:
        return {"query": a["query"], "results": gh.search(a["query"], a.get("limit", 10))}
    except gh.GithubError as exc:
        return {"error": str(exc)}


@registry.tool(GH, "gh_assess", "Assess a GitHub repository for integration: activity/maintenance, licence, "
               "dependencies, size, published security advisories, Kali/JARVIS compatibility and a recommendation "
               "(recommended/consider/caution). Read-only – clones nothing. Give 'owner/name' or a github.com URL.",
               _p(["repo"], repo=S))
def gh_assess(a):
    try:
        return gh.assess(a["repo"])
    except gh.GithubError as exc:
        return {"error": str(exc)}


@registry.tool(GH, "gh_readme", "Read a repository's README (truncated). Read-only.", _p(["repo"], repo=S))
def gh_readme(a):
    try:
        return {"repo": a["repo"], "readme": gh.readme(a["repo"])}
    except gh.GithubError as exc:
        return {"error": str(exc)}


@registry.tool(GH, "gh_structure", "List a repository's top-level files and detected dependency manifests. Read-only.",
               _p(["repo"], repo=S))
def gh_structure(a):
    try:
        return {"repo": a["repo"], **gh.structure(a["repo"]), "dependencies": gh.dependencies(a["repo"])}
    except gh.GithubError as exc:
        return {"error": str(exc)}


@registry.tool(GH, "gh_compare", "Compare two to six GitHub repositories as integration candidates and rank them by an "
               "assessment score. Read-only.", _p(["repos"], repos={"type": "array", "items": S}))
def gh_compare(a):
    try:
        return gh.compare(a["repos"])
    except gh.GithubError as exc:
        return {"error": str(exc)}


@registry.tool(GH, "gh_saved", "List previously saved repository assessments (most recent first).", _p([]))
def gh_saved(a):
    return {"assessments": gh.saved(), "rate_limit": gh.rate_limit()}
