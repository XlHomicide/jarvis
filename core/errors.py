"""Turns a raw error string into a structured, honest explanation: what it looks like, why it likely happened, what
to do about it, and whether a retry is safe – used by the Agents page's error viewer for failed operations, jobs
and downloads. Never invents a cause it cannot see evidence for: unmatched errors are returned verbatim with
``likely_cause=None`` rather than a made-up explanation.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class ErrorExplanation:
    raw: str
    likely_cause: str | None
    suggestion: str | None
    retry_safe: bool | None   # None = unknown / depends on what changed


# (pattern, cause, suggestion, retry_safe)
RULES: list[tuple[str, str, str, bool | None]] = [
    (r"permission denied|EACCES", "The account JARVIS runs as does not have permission for this path or device.",
     "Check file/folder ownership and permissions (ls -l), or run the step yourself with the right permissions.", False),
    (r"no such file or directory|ENOENT", "A file, folder or program the step needed does not exist at that path.",
     "Check the path is correct and the file/program is actually installed.", False),
    (r"command not found|not on the read-only allowlist", "The program is not installed, or is not on PATH.",
     "Install the missing package, or give the full path to the program.", False),
    (r"no module named ['\"]?([\w\.]+)", "A required Python package is not installed in this environment.",
     "Install the missing package (pip install <name>) in the same Python/venv JARVIS uses for this.", True),
    (r"modulenotfounderror", "A required Python package is not installed in this environment.",
     "Install the missing package in the same Python/venv JARVIS uses for this.", True),
    (r"no space left on device|ENOSPC", "The disk is full.",
     "Free up disk space, then retry.", True),
    (r"connection refused|econnrefused", "Nothing is listening on the address/port that was contacted (service down or wrong port).",
     "Check the service is running and the host/port is correct.", True),
    (r"name or service not known|getaddrinfo failed|nodename nor servname|dns", "The hostname could not be resolved.",
     "Check the URL/hostname and your network/DNS connection.", True),
    (r"timed? ?out|timeout", "The operation took longer than its time limit, usually a slow or unreachable network/service.",
     "Check connectivity to the target and retry; increase the timeout if this is expected to be slow.", True),
    (r"ssl|certificate verify failed|tls", "A secure connection could not be established (certificate problem).",
     "Check the server's certificate and your system clock/CA certificates.", False),
    (r"checksum mismatch|sha256 mismatch", "The downloaded/transferred file does not match the expected checksum – "
     "it was corrupted in transit or the source has changed.", "Retry the download; if it mismatches again, verify the expected checksum is still correct.", True),
    (r"not installed|no local installation|not operational", "The required software/module is not installed or not currently working.",
     "Install or fix it first (see Modules), then retry.", True),
    (r"missing: |missing required argument|missing system packages?", "A setting, credential or system package this needs is not configured yet.",
     "Provide the missing value/package (see the message for exactly what) and retry.", True),
    (r"already (running|open|decided|exists)", "The action was already done – this is not really a failure.",
     "No action needed; check the current state first next time.", False),
    (r"rejected|refused by the owner|was already \w+", "The owner (or the safety policy) declined this specific action.",
     "If this was unexpected, review why it was refused before trying again.", False),
    (r"not authenticated|401|invalid credentials|bad password", "Authentication failed.",
     "Check the username/password or API key being used.", False),
    (r"403|forbidden|only possible from the desktop|desktop app\.$", "This action is restricted to the local desktop and was attempted from elsewhere (or lacks the required privilege).",
     "Perform this action from the desktop app on the JARVIS computer.", False),
    (r"rate.?limit|429|too many requests", "The remote service is throttling requests.",
     "Wait a bit before retrying; consider reducing request frequency.", True),
    (r"disk.*(busy|wait)|wait_for_io", "The disk was too busy to safely start a heavy step.",
     "Wait for other disk activity to finish, then retry.", True),
    (r"only \d+ mi?b ram available|stopped to protect the system", "There was not enough free memory to safely run this.",
     "Close memory-heavy applications (or add swap) and retry.", True),
]


def explain(raw: str | None) -> ErrorExplanation:
    text = (raw or "").strip()
    if not text:
        return ErrorExplanation("", None, None, None)
    low = text.lower()
    for pattern, cause, suggestion, retry_safe in RULES:
        if re.search(pattern, low):
            return ErrorExplanation(text, cause, suggestion, retry_safe)
    return ErrorExplanation(text, None, None, None)


def explain_dict(raw: str | None) -> dict:
    e = explain(raw)
    return {"raw": e.raw, "likely_cause": e.likely_cause, "suggestion": e.suggestion, "retry_safe": e.retry_safe}
