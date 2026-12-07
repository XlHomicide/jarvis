"""OSINT agent – lawful research of publicly available information, through JARVIS's approval and audit controls.

Status/catalogue/case tools are always available and safe. Tools that actually run a collector are refused when the
underlying binary is not installed, and carry a risk appropriate to what they touch: domain/infrastructure lookups
(WHOIS, DNS, passive subdomain discovery) are public records and are safe; a username search across public sites is
moderate (it runs on the desktop but needs approval from a remote device) and is offered strictly for lawful
investigations. No credential-attack, account-access, surveillance, stalking or doxxing capability is exposed."""
from __future__ import annotations

from core import osint
from core.orchestration.registry import registry

OS = "osint"
S = {"type": "string"}


def _p(req, **props):
    return {"type": "object", "properties": props, "required": req}


# ----------------------------------------------------------------- always available: status, catalogue
@registry.tool(OS, "osint_status", "OSINT Research Centre status: which collectors are installed, how many investigation "
               "cases exist and the most recent collection runs.", _p([]))
def osint_status(a):
    cases = osint.list_cases(6)
    return {"tools": osint.discover(), "open_cases": sum(1 for c in cases if c["status"] == "open"),
            "recent_cases": cases, "recent_runs": osint.runs(8)}


@registry.tool(OS, "osint_tools", "List the OSINT collectors JARVIS can run (username, domain and infrastructure "
               "intelligence), grouped by category, with whether each is installed. Public-information research only.", _p([]))
def osint_tools(a):
    return osint.discover()


# ----------------------------------------------------------------- collection
@registry.tool(OS, "osint_username", "Search for a username across many public sites (via Sherlock) and return the profile "
               "pages that appear to exist. For lawful investigations of publicly available information only. Results are "
               "unverified leads until confirmed.", _p(["username"], username=S, case_id={"type": "integer"}),
               risk=lambda a: ("moderate", f"Queries public sites for the username {a.get('username')!r} (lawful public research)."))
def osint_username(a, ctx):
    try:
        return osint.run("sherlock", a["username"], ctx.principal, case_id=a.get("case_id"))
    except osint.OsintError as exc:
        return {"error": str(exc)}


@registry.tool(OS, "osint_domain", "Collect public intelligence about a domain. tool: theharvester (emails/subdomains from "
               "open sources), amass (passive subdomains), fierce/dnsenum (DNS recon), whois, dig. All passive, public "
               "records only.", _p(["tool", "domain"],
               tool={"type": "string", "enum": ["theharvester", "amass", "fierce", "dnsenum", "whois", "dig"]},
               domain=S, case_id={"type": "integer"}),
               risk=lambda a: ("safe", f"Reads public records for {a.get('domain')!r}."))
def osint_domain(a, ctx):
    try:
        return osint.run(a["tool"], a["domain"], ctx.principal, case_id=a.get("case_id"))
    except osint.OsintError as exc:
        return {"error": str(exc)}


# ----------------------------------------------------------------- cases, evidence, reporting
@registry.tool(OS, "osint_cases", "List OSINT investigation cases with their run and finding counts.", _p([]))
def osint_cases(a):
    return {"cases": osint.list_cases()}


@registry.tool(OS, "osint_case", "Open an OSINT investigation case: its runs, evidence and findings.",
               _p(["case_id"], case_id={"type": "integer"}))
def osint_case(a):
    try:
        return osint.case(a["case_id"])
    except osint.OsintError as exc:
        return {"error": str(exc)}


@registry.tool(OS, "osint_case_create", "Start a new OSINT investigation case (workspace) for a subject – a username, "
               "person, domain or organisation you are lawfully researching.", _p(["subject"], subject=S, goal=S))
def osint_case_create(a, ctx):
    return osint.create_case(a["subject"], a.get("goal", ""), ctx.principal)


@registry.tool(OS, "osint_add_finding", "Record a finding/evidence item in a case, with a source URL, a confidence rating "
               "(high/medium/low) and whether it is verified. Keeps verified facts separate from unverified leads.",
               _p(["case_id", "summary"], case_id={"type": "integer"}, summary=S, source_url=S,
                  confidence={"type": "string", "enum": list(osint.CONFIDENCE)}, verified={"type": "boolean"}, tool=S))
def osint_add_finding(a, ctx):
    try:
        return osint.add_finding(a["case_id"], a["summary"], ctx.principal, source_url=a.get("source_url", ""),
                                 confidence=a.get("confidence", "low"), verified=bool(a.get("verified")),
                                 tool=a.get("tool", ""))
    except osint.OsintError as exc:
        return {"error": str(exc)}


@registry.tool(OS, "osint_case_report", "Compile an exportable Markdown report for an investigation case: verified facts, "
               "unverified leads, sources and the collection log.", _p(["case_id"], case_id={"type": "integer"}))
def osint_case_report(a):
    try:
        return {"report": osint.report(a["case_id"])}
    except osint.OsintError as exc:
        return {"error": str(exc)}
