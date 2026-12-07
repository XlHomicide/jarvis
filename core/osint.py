"""OSINT Research Centre – lawful research of publicly available information, under JARVIS's approval and audit controls.

This wraps open-source OSINT tools that are **already installed on the system** (Sherlock, theHarvester, Amass, fierce,
dnsenum, whois, dig). Nothing is cloned or downloaded here; each tool is run as a subprocess with an argument LIST (never
a shell string), strict input sanitisation, a timeout and a bounded output, and every run is recorded to ``osint_runs``.

Scope of use (enforced by framing, catalogue and approval policy — see agents/osint_agent.py):
  * Only passive collection of information that is already public (profile pages, DNS, certificate transparency, public
    search sources). No authentication, no active exploitation, no private data.
  * No features for credential theft, account access, covert surveillance, stalking, doxxing or harassment. Username
    research is offered strictly for lawful investigations and is clearly labelled as such.

Findings are organised into investigation **cases** with evidence records, source URLs, collection timestamps, a
confidence rating and a verified/unverified flag, so a verified fact is never confused with an unverified lead. Reports
are compiled from the recorded runs and findings and can be exported as Markdown."""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from typing import Callable

from database.db import db, now

# ----------------------------------------------------------------------------- limits & validation
RUN_CAP = 20000                       # max characters of tool output we keep
_USER_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_DOMAIN_RE = re.compile(r"^(?=.{1,253}$)(?!-)[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63})+$")
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]{1,64}@(?=.{1,253}$)[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63})+$")
_IP_RE = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}$")
_URL_RE = re.compile(r"https?://[^\s'\"<>]+")
CONFIDENCE = ("high", "medium", "low")


class OsintError(Exception):
    """A bad request or a refused OSINT operation."""


# ----------------------------------------------------------------------------- catalogue
@dataclass(frozen=True)
class Tool:
    key: str
    name: str
    binary: str
    category: str
    subject_kind: str                 # username | domain | email | ip
    desc: str
    build: Callable[[str, dict], list[str]]
    timeout: int = 150
    repo: str = ""


def _sherlock(subject: str, extra: dict) -> list[str]:
    return ["sherlock", "--no-color", "--print-found", "--timeout", "8", subject]


def _harvester(subject: str, extra: dict) -> list[str]:
    sources = extra.get("sources") or "bing,duckduckgo,crtsh,otx,rapiddns"
    return ["theHarvester", "-d", subject, "-b", sources, "-l", "200"]


def _amass(subject: str, extra: dict) -> list[str]:
    return ["amass", "enum", "-passive", "-timeout", "2", "-d", subject]


def _fierce(subject: str, extra: dict) -> list[str]:
    return ["fierce", "--domain", subject]


def _dnsenum(subject: str, extra: dict) -> list[str]:
    return ["dnsenum", "--noreverse", "-o", "/dev/null", subject]


def _whois(subject: str, extra: dict) -> list[str]:
    return ["whois", subject]


def _dig(subject: str, extra: dict) -> list[str]:
    return ["dig", "+nocmd", "+noall", "+answer", subject, "ANY"]


CATALOG: dict[str, Tool] = {
    "sherlock": Tool("sherlock", "Sherlock", "sherlock", "Username Intelligence", "username",
                     "Search for a username across many public sites and report the profile pages that exist.",
                     _sherlock, timeout=200, repo="https://github.com/sherlock-project/sherlock"),
    "theharvester": Tool("theharvester", "theHarvester", "theHarvester", "Domain Intelligence", "domain",
                         "Collect public emails, subdomains and hosts for a domain from open search sources and "
                         "certificate transparency.", _harvester, timeout=200,
                         repo="https://github.com/laramies/theHarvester"),
    "amass": Tool("amass", "Amass (passive)", "amass", "Domain Intelligence", "domain",
                 "Passive subdomain discovery for a domain using open data sources (no active probing).",
                 _amass, timeout=160, repo="https://github.com/owasp-amass/amass"),
    "fierce": Tool("fierce", "fierce", "fierce", "Domain Intelligence", "domain",
                  "DNS reconnaissance: name servers, zone transfer attempts and host enumeration for a domain.",
                  _fierce, timeout=130, repo="https://github.com/mschwager/fierce"),
    "dnsenum": Tool("dnsenum", "dnsenum", "dnsenum", "Domain Intelligence", "domain",
                   "DNS enumeration: records, name servers and public subdomain guessing for a domain.",
                   _dnsenum, timeout=130, repo="https://github.com/fwaeytens/dnsenum"),
    "whois": Tool("whois", "WHOIS", "whois", "Infrastructure Intelligence", "domain",
                 "Public WHOIS registration record for a domain or IP (registrar, dates, name servers).",
                 _whois, timeout=40),
    "dig": Tool("dig", "dig (DNS)", "dig", "Infrastructure Intelligence", "domain",
               "Public DNS records for a domain (A/MX/NS/TXT via an ANY query).", _dig, timeout=25),
}

CATEGORIES = ["Username Intelligence", "Domain Intelligence", "Infrastructure Intelligence"]


# ----------------------------------------------------------------------------- sanitisation
def sanitise(kind: str, value: str) -> str:
    """Validate a subject for a tool's subject_kind. Rejects anything that is not a clean username/domain/email/IP so
    no shell metacharacter or option-injection can ever reach the argument list."""
    v = (value or "").strip()
    if not v:
        raise OsintError("A subject is required.")
    if v.startswith("-"):
        raise OsintError("Subject may not start with '-'.")
    if kind == "username":
        if not _USER_RE.match(v):
            raise OsintError("Username may contain only letters, digits, '.', '_' and '-' (max 64 chars).")
        return v
    if kind == "email":
        if not _EMAIL_RE.match(v):
            raise OsintError("That is not a valid email address.")
        return v.lower()
    if kind == "ip":
        if not _IP_RE.match(v) or any(int(o) > 255 for o in v.split(".")):
            raise OsintError("That is not a valid IPv4 address.")
        return v
    # domain
    v = v.lower().rstrip(".")
    if v.startswith(("http://", "https://")):
        v = re.sub(r"^https?://", "", v).split("/")[0]
    if _IP_RE.match(v):
        return v
    if not _DOMAIN_RE.match(v):
        raise OsintError("That is not a valid domain name.")
    return v


# ----------------------------------------------------------------------------- availability
def available(key: str) -> bool:
    t = CATALOG.get(key)
    return bool(t and shutil.which(t.binary))


def discover() -> dict:
    """The OSINT tools JARVIS can run, grouped by category, each marked available or not (binary present on the box)."""
    out: dict[str, list] = {c: [] for c in CATEGORIES}
    for t in CATALOG.values():
        out[t.category].append({"key": t.key, "name": t.name, "subject_kind": t.subject_kind,
                                "available": available(t.key), "description": t.desc, "repo": t.repo})
    return {"categories": out, "available_count": sum(available(k) for k in CATALOG), "total": len(CATALOG)}


# ----------------------------------------------------------------------------- running a tool
def _run_proc(argv: list[str], timeout: int) -> tuple[int, str]:
    """Run a tool with an argument list (never a shell string), in a throwaway working directory so any files it writes
    are discarded, with a timeout. Returns (returncode, combined-output truncated to RUN_CAP)."""
    with tempfile.TemporaryDirectory(prefix="jarvis-osint-") as cwd:
        try:
            p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired as exc:
            partial = (exc.stdout or "") + (exc.stderr or "")
            return 124, (partial if isinstance(partial, str) else partial.decode("utf-8", "replace"))[:RUN_CAP] + \
                "\n[timed out]"
        except FileNotFoundError:
            raise OsintError(f"{argv[0]} is not installed on this system.")
    out = (p.stdout or "") + (("\n" + p.stderr) if p.stderr else "")
    return p.returncode, out[:RUN_CAP]


def _leads(output: str) -> list[str]:
    """Extract candidate source URLs from tool output – these are unverified leads, not confirmed facts."""
    seen, leads = set(), []
    for m in _URL_RE.findall(output):
        u = m.rstrip(".,);]")
        if u not in seen:
            seen.add(u)
            leads.append(u)
    return leads[:200]


def run(key: str, subject: str, principal, case_id: int | None = None, extra: dict | None = None) -> dict:
    t = CATALOG.get(key)
    if not t:
        raise OsintError(f"Unknown OSINT tool {key!r}.")
    if not available(key):
        raise OsintError(f"{t.name} is not installed on this system.")
    subj = sanitise(t.subject_kind, subject)
    if case_id is not None and not db.one("SELECT id FROM osint_cases WHERE id=?", (case_id,)):
        raise OsintError(f"No such investigation case #{case_id}.")
    argv = t.build(subj, extra or {})
    started = time.time()
    rc, output = _run_proc(argv, t.timeout)
    ms = int((time.time() - started) * 1000)
    leads = _leads(output)
    status = "ok" if rc == 0 else ("timeout" if rc == 124 else "error")
    run_id = db.insert("osint_runs", case_id=case_id, tool=key, category=t.category, subject=subj, status=status,
                       lead_count=len(leads), output=output, error=None if rc in (0, 124) else output[-500:],
                       requested_by=getattr(principal, "username", "system"),
                       source=getattr(principal, "client", "system"), ms=ms, created_at=now())
    if case_id is not None:
        db.update("osint_cases", case_id, updated_at=now())
    return {"run_id": run_id, "tool": key, "name": t.name, "subject": subj, "status": status,
            "leads": leads, "lead_count": len(leads), "output": output, "ms": ms,
            "note": "Source URLs are UNVERIFIED leads. Confirm each one before treating it as fact."}


def runs(limit: int = 25, case_id: int | None = None) -> list[dict]:
    if case_id is not None:
        return db.query("SELECT id, case_id, tool, category, subject, status, lead_count, ms, created_at "
                        "FROM osint_runs WHERE case_id=? ORDER BY id DESC LIMIT ?", (case_id, limit))
    return db.query("SELECT id, case_id, tool, category, subject, status, lead_count, ms, created_at "
                    "FROM osint_runs ORDER BY id DESC LIMIT ?", (limit,))


def run_detail(rid: int) -> dict | None:
    return db.one("SELECT * FROM osint_runs WHERE id=?", (rid,))


# ----------------------------------------------------------------------------- investigation cases
def create_case(subject: str, goal: str, principal) -> dict:
    subject = (subject or "").strip()[:200]
    if not subject:
        raise OsintError("An investigation subject is required.")
    cid = db.insert("osint_cases", subject=subject, goal=(goal or "").strip()[:500] or "OSINT investigation",
                    status="open", requested_by=getattr(principal, "username", "system"),
                    created_at=now(), updated_at=now())
    return case(cid)


def list_cases(limit: int = 50) -> list[dict]:
    rows = db.query("SELECT * FROM osint_cases ORDER BY id DESC LIMIT ?", (limit,))
    for r in rows:
        r["run_count"] = (db.one("SELECT COUNT(*) c FROM osint_runs WHERE case_id=?", (r["id"],)) or {}).get("c", 0)
        r["finding_count"] = (db.one("SELECT COUNT(*) c FROM osint_findings WHERE case_id=?", (r["id"],)) or {}).get("c", 0)
    return rows


def case(cid: int) -> dict:
    c = db.one("SELECT * FROM osint_cases WHERE id=?", (cid,))
    if not c:
        raise OsintError(f"No such investigation case #{cid}.")
    c["runs"] = runs(100, case_id=cid)
    c["findings"] = db.query("SELECT * FROM osint_findings WHERE case_id=? ORDER BY id DESC", (cid,))
    return c


def add_finding(case_id: int, summary: str, principal, source_url: str = "", confidence: str = "low",
                verified: bool = False, tool: str = "") -> dict:
    if not db.one("SELECT id FROM osint_cases WHERE id=?", (case_id,)):
        raise OsintError(f"No such investigation case #{case_id}.")
    if not (summary or "").strip():
        raise OsintError("A finding needs a summary.")
    confidence = confidence if confidence in CONFIDENCE else "low"
    if source_url and not _URL_RE.match(source_url.strip()):
        raise OsintError("source_url must be an http(s) URL or empty.")
    db.insert("osint_findings", case_id=case_id, summary=summary.strip()[:2000],
              source_url=source_url.strip()[:500], confidence=confidence, verified=1 if verified else 0,
              tool=tool[:40], requested_by=getattr(principal, "username", "system"), created_at=now())
    db.update("osint_cases", case_id, updated_at=now())
    return case(case_id)


def set_status(case_id: int, status: str) -> dict:
    if status not in ("open", "closed"):
        raise OsintError("status must be 'open' or 'closed'.")
    if not db.one("SELECT id FROM osint_cases WHERE id=?", (case_id,)):
        raise OsintError(f"No such investigation case #{case_id}.")
    db.update("osint_cases", case_id, status=status, updated_at=now())
    return case(case_id)


def report(case_id: int) -> str:
    """Compile an exportable Markdown report: verified facts separated from unverified leads, with sources and times."""
    c = case(case_id)
    ts = lambda t: time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(t)) if t else "—"
    lines = [f"# OSINT investigation — {c['subject']}", "",
             f"*Goal:* {c['goal']}  ", f"*Status:* {c['status']}  ",
             f"*Opened:* {ts(c['created_at'])}  ·  *Updated:* {ts(c['updated_at'])}  ·  *Analyst:* {c['requested_by']}", "",
             "> Lawful research of publicly available information only. Source URLs are leads unless marked verified.", ""]
    verified = [f for f in c["findings"] if f["verified"]]
    leads = [f for f in c["findings"] if not f["verified"]]
    for title, items in (("Verified facts", verified), ("Unverified leads", leads)):
        lines += [f"## {title}", ""]
        if not items:
            lines += ["_None recorded._", ""]
        for f in items:
            src = f" — [source]({f['source_url']})" if f["source_url"] else ""
            lines.append(f"- **[{f['confidence']}]** {f['summary']}{src}  \n  _{ts(f['created_at'])}"
                         + (f" · via {f['tool']}" if f["tool"] else "") + "_")
        lines.append("")
    lines += ["## Collection log", ""]
    if not c["runs"]:
        lines += ["_No tools have been run for this case yet._", ""]
    for r in c["runs"]:
        lines.append(f"- `{r['tool']}` on `{r['subject']}` — {r['status']}, {r['lead_count']} lead(s), "
                     f"{r['ms']}ms · {ts(r['created_at'])}")
    lines.append("")
    return "\n".join(lines)


__all__ = ["CATALOG", "CATEGORIES", "CONFIDENCE", "OsintError", "sanitise", "available", "discover", "run", "runs",
           "run_detail", "create_case", "list_cases", "case", "add_finding", "set_status", "report", "db"]
