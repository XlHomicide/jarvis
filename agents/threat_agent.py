"""Threat Intelligence agent – IOC analysis, CVE lookup, reputation and detection-rule management.

All tools are read-only analysis: extracting indicators from text, looking up a CVE in a public database, checking an
indicator's reputation (only when the owner has configured an API key), and storing/validating YARA and Sigma rules.
Nothing here acts on a target. Every result makes clear that a match is a signal to investigate, not proof of malice."""
from __future__ import annotations

from core import threatintel as ti
from core.orchestration.registry import registry

TI = "threat"
S = {"type": "string"}


def _p(req, **props):
    return {"type": "object", "properties": props, "required": req}


@registry.tool(TI, "ti_status", "Threat Intelligence Centre status: which reputation sources are configured, stored "
               "detection rules and the CVE source.", _p([]))
def ti_status(a):
    return ti.status()


@registry.tool(TI, "ti_extract_iocs", "Extract and classify Indicators of Compromise (IPs, domains, URLs, MD5/SHA-1/"
               "SHA-256 hashes, emails, CVE ids) from text. Recognises defanged forms. A match is NOT proof of malice.",
               _p(["text"], text=S))
def ti_extract_iocs(a):
    try:
        return ti.extract_iocs(a["text"])
    except ti.ThreatError as exc:
        return {"error": str(exc)}


@registry.tool(TI, "ti_cve", "Look up a CVE in the public CIRCL database (summary, CVSS, references, affected products). "
               "No API key required. Factual record, not a statement about your environment.", _p(["cve"], cve=S))
def ti_cve(a):
    try:
        return ti.cve(a["cve"])
    except ti.ThreatError as exc:
        return {"error": str(exc)}


@registry.tool(TI, "ti_reputation", "Check an IP/domain/URL/file-hash reputation. Uses VirusTotal/AbuseIPDB only when a "
               "key is configured; otherwise says so. Reputation is a signal, never a verdict.", _p(["indicator"], indicator=S))
def ti_reputation(a):
    try:
        return ti.reputation(a["indicator"])
    except ti.ThreatError as exc:
        return {"error": str(exc)}


@registry.tool(TI, "ti_add_rule", "Store a YARA or Sigma detection rule (structurally validated). kind: 'yara' or 'sigma'.",
               _p(["kind", "name", "text"], kind={"type": "string", "enum": list(ti.RULE_KINDS)}, name=S, text=S))
def ti_add_rule(a, ctx):
    try:
        return ti.add_rule(a["kind"], a["name"], a["text"], ctx.principal)
    except ti.ThreatError as exc:
        return {"error": str(exc)}


@registry.tool(TI, "ti_rules", "List stored detection rules (optionally filter by kind: yara/sigma).", _p([], kind=S))
def ti_rules(a):
    return {"rules": ti.rules(a.get("kind"))}


@registry.tool(TI, "ti_rule", "Show a stored detection rule's full text.", _p(["rule_id"], rule_id={"type": "integer"}))
def ti_rule(a):
    r = ti.rule(a["rule_id"])
    return r or {"error": "No such rule."}


@registry.tool(TI, "ti_delete_rule", "Delete a stored detection rule.", _p(["rule_id"], rule_id={"type": "integer"}))
def ti_delete_rule(a):
    try:
        return {"deleted": ti.delete_rule(a["rule_id"])}
    except ti.ThreatError as exc:
        return {"error": str(exc)}
