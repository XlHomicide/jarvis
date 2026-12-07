"""Research & Data Intelligence Centre – organise research into projects with sourced findings, plus data/text tools.

Web research itself already exists (the Research agent: web_research / read_webpage). This module adds the organising
layer the brief asks for – research projects (workspaces) whose findings carry a source URL and a verified/unverified
flag, and an exportable Markdown report with references – together with a few dependency-free data-intelligence
helpers: a CSV summary (pure-Python statistics), light text analysis (top terms + simple entity extraction) and PDF
text extraction via the installed `pdftotext`. All file operations are read-only and confined to the home directory."""
from __future__ import annotations

import csv
import io
import os
import re
import subprocess
from collections import Counter
from pathlib import Path

from database.db import db, now

_URL_RE = re.compile(r"https?://[^\s'\"<>]+")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_YEAR_RE = re.compile(r"\b(?:1[89]\d{2}|20\d{2})\b")
_ENTITY_RE = re.compile(r"\b(?:[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,3})\b")
_STOP = {"The", "This", "That", "These", "Those", "They", "Their", "There", "Then", "From", "With", "When", "What",
         "Which", "While", "Would", "Could", "Should", "And", "But", "For", "Our", "You", "Your", "His", "Her"}
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'-]{2,}")
TEXT_STOP = {"the", "and", "for", "are", "was", "were", "with", "that", "this", "from", "have", "has", "had", "not",
             "but", "you", "all", "can", "will", "would", "their", "there", "they", "them", "its", "his", "her",
             "our", "out", "who", "what", "which", "when", "how", "why", "into", "than", "then", "also", "been"}


class ResearchError(Exception):
    """A bad request or a refused research operation."""


def _safe_file(path: str) -> Path:
    if not (path or "").strip():
        raise ResearchError("A file path is required.")
    p = Path(os.path.expanduser(path.strip())).resolve()
    home = Path.home().resolve()
    if home not in p.parents and p != home:
        raise ResearchError("For safety, file analysis is limited to files inside your home directory.")
    if not p.is_file():
        raise ResearchError(f"Not a file: {p}")
    return p


# ----------------------------------------------------------------------------- research projects
def create_project(title: str, question: str, principal) -> dict:
    title = (title or "").strip()[:200]
    if not title:
        raise ResearchError("A research title is required.")
    pid = db.insert("research_projects", title=title, question=(question or "").strip()[:1000], status="open",
                    requested_by=getattr(principal, "username", "system"), created_at=now(), updated_at=now())
    return project(pid)


def list_projects(limit: int = 50) -> list[dict]:
    rows = db.query("SELECT * FROM research_projects ORDER BY id DESC LIMIT ?", (limit,))
    for r in rows:
        r["source_count"] = (db.one("SELECT COUNT(*) c FROM research_sources WHERE project_id=?",
                                    (r["id"],)) or {}).get("c", 0)
    return rows


def project(pid: int) -> dict:
    p = db.one("SELECT * FROM research_projects WHERE id=?", (pid,))
    if not p:
        raise ResearchError(f"No such research project #{pid}.")
    p["sources"] = db.query("SELECT * FROM research_sources WHERE project_id=? ORDER BY id DESC", (pid,))
    return p


def add_source(pid: int, summary: str, principal, url: str = "", title: str = "", verified: bool = False) -> dict:
    if not db.one("SELECT id FROM research_projects WHERE id=?", (pid,)):
        raise ResearchError(f"No such research project #{pid}.")
    if not (summary or "").strip():
        raise ResearchError("A finding/source needs a summary.")
    if url and not _URL_RE.match(url.strip()):
        raise ResearchError("url must be an http(s) link or empty.")
    db.insert("research_sources", project_id=pid, title=(title or "").strip()[:300], url=url.strip()[:500],
              summary=summary.strip()[:3000], verified=1 if verified else 0,
              requested_by=getattr(principal, "username", "system"), created_at=now())
    db.update("research_projects", pid, updated_at=now())
    return project(pid)


def report(pid: int) -> str:
    import time
    p = project(pid)
    ts = lambda t: time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(t)) if t else "—"
    lines = [f"# Research report — {p['title']}", "", f"*Question:* {p['question']}  ",
             f"*Status:* {p['status']}  ·  *Opened:* {ts(p['created_at'])}  ·  *By:* {p['requested_by']}", "",
             "> Findings marked verified are corroborated; others are provisional. Sources are listed with each finding.", ""]
    verified = [s for s in p["sources"] if s["verified"]]
    other = [s for s in p["sources"] if not s["verified"]]
    for heading, items in (("Verified findings", verified), ("Provisional findings", other)):
        lines += [f"## {heading}", ""]
        if not items:
            lines += ["_None recorded._", ""]
        for s in items:
            src = f" — [{s['title'] or 'source'}]({s['url']})" if s["url"] else (f" — {s['title']}" if s["title"] else "")
            lines.append(f"- {s['summary']}{src}  \n  _{ts(s['created_at'])}_")
        lines.append("")
    refs = [s for s in p["sources"] if s["url"]]
    lines += ["## References", ""]
    if not refs:
        lines += ["_No source URLs recorded._", ""]
    for i, s in enumerate(refs, 1):
        lines.append(f"{i}. {s['title'] or s['url']} — {s['url']}")
    return "\n".join(lines)


# ----------------------------------------------------------------------------- data intelligence (dependency-free)
def csv_summary(path: str, max_rows: int = 50000) -> dict:
    f = _safe_file(path)
    if f.suffix.lower() not in (".csv", ".tsv", ".txt"):
        raise ResearchError("Give a .csv or .tsv file.")
    delim = "\t" if f.suffix.lower() == ".tsv" else ","
    rows = 0
    cols: list[str] = []
    numeric: dict[str, list[float]] = {}
    nonempty: Counter = Counter()
    sample: list[dict] = []
    with f.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.reader(fh, delimiter=delim)
        try:
            cols = next(reader)
        except StopIteration:
            raise ResearchError("The file is empty.")
        cols = [c.strip() or f"col{i}" for i, c in enumerate(cols)]
        numeric = {c: [] for c in cols}
        for row in reader:
            rows += 1
            if rows > max_rows:
                break
            if len(sample) < 5:
                sample.append(dict(zip(cols, row)))
            for c, v in zip(cols, row):
                v = (v or "").strip()
                if v:
                    nonempty[c] += 1
                    try:
                        numeric[c].append(float(v.replace(",", "")))
                    except ValueError:
                        numeric[c] = []            # not a numeric column
    col_stats = []
    for c in cols:
        vals = numeric.get(c) or []
        stat = {"column": c, "non_empty": nonempty[c], "is_numeric": bool(vals)}
        if vals:
            stat.update({"min": min(vals), "max": max(vals), "mean": round(sum(vals) / len(vals), 4), "count": len(vals)})
        col_stats.append(stat)
    return {"path": str(f), "rows": rows, "columns": cols, "column_count": len(cols),
            "truncated": rows >= max_rows, "stats": col_stats, "sample": sample}


def text_analyze(text: str, top: int = 25) -> dict:
    if not (text or "").strip():
        raise ResearchError("Provide some text to analyse.")
    words = [w.lower() for w in _WORD_RE.findall(text)]
    freq = Counter(w for w in words if w not in TEXT_STOP)
    entities = Counter(e for e in _ENTITY_RE.findall(text) if e not in _STOP and (len(e) > 3 or " " in e))
    return {
        "word_count": len(words), "unique_words": len(set(words)),
        "top_terms": [{"term": w, "count": c} for w, c in freq.most_common(max(1, min(int(top or 25), 100)))],
        "entities": [{"text": e, "count": c} for e, c in entities.most_common(20)],
        "urls": sorted(set(_URL_RE.findall(text)))[:50],
        "emails": sorted(set(_EMAIL_RE.findall(text)))[:50],
        "years": sorted(set(_YEAR_RE.findall(text)))[:50],
        "note": "Lightweight heuristic analysis (no ML entity model); treat entities as candidates.",
    }


def pdf_extract(path: str, max_chars: int = 40000) -> dict:
    import shutil
    f = _safe_file(path)
    if f.suffix.lower() != ".pdf":
        raise ResearchError("Give a .pdf file.")
    if not shutil.which("pdftotext"):
        raise ResearchError("pdftotext is not installed (install poppler-utils to enable PDF extraction).")
    try:
        r = subprocess.run(["pdftotext", "-layout", str(f), "-"], capture_output=True, text=True, timeout=120,
                           check=False)
    except subprocess.TimeoutExpired:
        raise ResearchError("PDF extraction timed out.")
    if r.returncode != 0:
        raise ResearchError("Could not extract text from that PDF.")
    txt = r.stdout or ""
    return {"path": str(f), "chars": len(txt), "truncated": len(txt) > max_chars,
            "text": txt[:max_chars] + ("\n…[truncated]" if len(txt) > max_chars else "")}


def status() -> dict:
    import shutil
    return {"projects": len(list_projects(1000)), "pdf_extraction": bool(shutil.which("pdftotext")),
            "web_research": "Research agent (web_research / read_webpage)"}


__all__ = ["ResearchError", "create_project", "list_projects", "project", "add_source", "report", "csv_summary",
           "text_analyze", "pdf_extract", "status", "db"]
