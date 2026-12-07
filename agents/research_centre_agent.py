"""Research & Data Intelligence tools – the organising layer over JARVIS's existing web research.

Registered under the existing "research" agent (which already owns web_research / read_webpage), these add research
projects with sourced, verified/unverified findings and exportable reports, plus dependency-free data-intelligence
helpers: CSV summary, light text analysis and PDF text extraction. File operations are read-only and confined to the
home directory, so all tools are safe."""
from __future__ import annotations

from core import research
from core.orchestration.registry import registry

RE = "research"
S = {"type": "string"}


def _p(req, **props):
    return {"type": "object", "properties": props, "required": req}


@registry.tool(RE, "research_status", "Research Centre status: number of research projects and whether PDF extraction is "
               "available.", _p([]))
def research_status(a):
    return research.status()


@registry.tool(RE, "research_projects", "List research projects with their source counts.", _p([]))
def research_projects(a):
    return {"projects": research.list_projects()}


@registry.tool(RE, "research_project", "Open a research project: its question and sourced findings.",
               _p(["project_id"], project_id={"type": "integer"}))
def research_project(a):
    try:
        return research.project(a["project_id"])
    except research.ResearchError as exc:
        return {"error": str(exc)}


@registry.tool(RE, "research_project_create", "Start a new research project (workspace) for a question or topic.",
               _p(["title"], title=S, question=S))
def research_project_create(a, ctx):
    try:
        return research.create_project(a["title"], a.get("question", ""), ctx.principal)
    except research.ResearchError as exc:
        return {"error": str(exc)}


@registry.tool(RE, "research_add_source", "Record a finding in a research project with its source URL/title and whether it "
               "is verified (corroborated) or provisional.", _p(["project_id", "summary"],
               project_id={"type": "integer"}, summary=S, url=S, title=S, verified={"type": "boolean"}))
def research_add_source(a, ctx):
    try:
        return research.add_source(a["project_id"], a["summary"], ctx.principal, url=a.get("url", ""),
                                   title=a.get("title", ""), verified=bool(a.get("verified")))
    except research.ResearchError as exc:
        return {"error": str(exc)}


@registry.tool(RE, "research_report", "Compile an exportable Markdown research report for a project: verified vs "
               "provisional findings, with a numbered reference list.", _p(["project_id"], project_id={"type": "integer"}))
def research_report(a):
    try:
        return {"report": research.report(a["project_id"])}
    except research.ResearchError as exc:
        return {"error": str(exc)}


@registry.tool(RE, "research_csv", "Summarise a CSV/TSV file in your home: columns, row count, per-column statistics "
               "(numeric min/max/mean) and a small sample. Read-only.", _p(["path"], path=S))
def research_csv(a):
    try:
        return research.csv_summary(a["path"])
    except research.ResearchError as exc:
        return {"error": str(exc)}


@registry.tool(RE, "research_text", "Analyse a block of text: top terms, candidate entities, URLs, emails and years. "
               "Lightweight heuristics, not an ML model.", _p(["text"], text=S))
def research_text(a):
    try:
        return research.text_analyze(a["text"])
    except research.ResearchError as exc:
        return {"error": str(exc)}


@registry.tool(RE, "research_pdf", "Extract text from a PDF file in your home (via pdftotext). Read-only.",
               _p(["path"], path=S))
def research_pdf(a):
    try:
        return research.pdf_extract(a["path"])
    except research.ResearchError as exc:
        return {"error": str(exc)}
