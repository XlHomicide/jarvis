"""Digital Forensics agent – read-only examination of files, with evidence organisation and chain-of-custody.

Every tool reads the target and never modifies it, and only files inside the owner's home directory can be read, so
all tools are safe. Originals are preserved by construction (hashing, identification, metadata, strings and signature
scanning only read; the binwalk scan never extracts). Evidence items record a SHA-256 at collection time."""
from __future__ import annotations

from core import forensics
from core.orchestration.registry import registry

FO = "forensics"
S = {"type": "string"}


def _p(req, **props):
    return {"type": "object", "properties": props, "required": req}


def _wrap(fn, *keys):
    try:
        return fn()
    except forensics.ForensicsError as exc:
        return {"error": str(exc)}


@registry.tool(FO, "forensic_status", "Digital Forensics Centre status: which examination tools are installed and recent "
               "cases.", _p([]))
def forensic_status(a):
    return {"tools": forensics.tools_status(), "cases": forensics.list_cases(8)}


@registry.tool(FO, "forensic_hash", "Compute MD5/SHA-1/SHA-256 and size of a file (read-only). Files inside your home "
               "directory only.", _p(["path"], path=S))
def forensic_hash(a):
    return _wrap(lambda: forensics.hashes(a["path"]))


@registry.tool(FO, "forensic_identify", "Identify a file's true type and MIME (via `file`), regardless of extension. "
               "Read-only.", _p(["path"], path=S))
def forensic_identify(a):
    return _wrap(lambda: forensics.identify(a["path"]))


@registry.tool(FO, "forensic_metadata", "Extract a file's metadata (via exiftool when available): EXIF, document and "
               "media properties. Read-only.", _p(["path"], path=S))
def forensic_metadata(a):
    return _wrap(lambda: forensics.metadata(a["path"]))


@registry.tool(FO, "forensic_strings", "Extract printable strings from a file (bounded). Read-only.",
               _p(["path"], path=S, min_len={"type": "integer"}, limit={"type": "integer"}))
def forensic_strings(a):
    return _wrap(lambda: forensics.strings(a["path"], a.get("min_len", 4), a.get("limit", 4000)))


@registry.tool(FO, "forensic_scan", "Scan a file for embedded data/file signatures (via binwalk, read-only – no "
               "extraction, so the original is never altered).", _p(["path"], path=S))
def forensic_scan(a):
    return _wrap(lambda: forensics.scan(a["path"]))


@registry.tool(FO, "forensic_baseline", "Record a file-integrity baseline (SHA-256 of every file) for a directory in your "
               "home, to detect later changes. Read-only.", _p(["root"], root=S),
               risk=lambda a: ("moderate", f"Hashes every file under {a.get('root')!r} (read-only) and stores a baseline."))
def forensic_baseline(a):
    return _wrap(lambda: forensics.baseline(a["root"]))


@registry.tool(FO, "forensic_verify", "Verify a directory against its latest integrity baseline: report changed, added "
               "and removed files. Read-only.", _p(["root"], root=S))
def forensic_verify(a):
    return _wrap(lambda: forensics.verify(a["root"]))


# ---- cases, evidence, reporting
@registry.tool(FO, "forensic_cases", "List forensic cases with their evidence counts.", _p([]))
def forensic_cases(a):
    return {"cases": forensics.list_cases()}


@registry.tool(FO, "forensic_case", "Open a forensic case: its evidence items and chain of custody.",
               _p(["case_id"], case_id={"type": "integer"}))
def forensic_case(a):
    return _wrap(lambda: forensics.case(a["case_id"]))


@registry.tool(FO, "forensic_case_create", "Start a new forensic case (workspace) for an investigation.",
               _p(["name"], name=S, notes=S))
def forensic_case_create(a, ctx):
    return _wrap(lambda: forensics.create_case(a["name"], ctx.principal, a.get("notes", "")))


@registry.tool(FO, "forensic_add_evidence", "Add a file to a forensic case as evidence: records its path, size, type and "
               "SHA-256 at collection time (chain of custody). The file is read, never modified.",
               _p(["case_id", "path"], case_id={"type": "integer"}, path=S, note=S))
def forensic_add_evidence(a, ctx):
    return _wrap(lambda: forensics.add_evidence(a["case_id"], a["path"], ctx.principal, a.get("note", "")))


@registry.tool(FO, "forensic_report", "Compile an exportable Markdown forensic report for a case (notes + evidence chain "
               "of custody).", _p(["case_id"], case_id={"type": "integer"}))
def forensic_report(a):
    try:
        return {"report": forensics.report(a["case_id"])}
    except forensics.ForensicsError as exc:
        return {"error": str(exc)}
