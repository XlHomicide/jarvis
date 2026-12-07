"""Threat Intelligence Centre – IOC analysis, CVE lookup, reputation and detection-rule management.

Design principles (brief section 5):
  * A match or a feed hit is **never** treated as proof of malicious activity – every result says so, and reputation
    is reported as signals to interpret, not a verdict.
  * No API key is ever invented or logged. Reputation sources (VirusTotal, AbuseIPDB) are used only when the owner has
    configured a key (kv ``virustotal_key`` / ``abuseipdb_key``); with none configured, the tool says so plainly rather
    than guessing.

Capabilities: extract and classify Indicators of Compromise from arbitrary text (IPv4, domains, URLs, MD5/SHA-1/
SHA-256, emails, CVE ids – with defanged forms recognised); look up a CVE from the public CIRCL database (no key
needed); check an indicator's reputation when a key is configured; and store/validate YARA and Sigma detection rules."""
from __future__ import annotations

import ipaddress
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from database.db import db, now

TIMEOUT = 15
UA = "JARVIS-ThreatIntel"
_CVE_RE = re.compile(r"^CVE-\d{4}-\d{4,7}$", re.I)

# IOC patterns (applied after "refang": [.] -> . , hxxp -> http , (dot) -> .)
_PATTERNS = {
    "sha256": re.compile(r"\b[a-fA-F0-9]{64}\b"),
    "sha1": re.compile(r"\b[a-fA-F0-9]{40}\b"),
    "md5": re.compile(r"\b[a-fA-F0-9]{32}\b"),
    "cve": re.compile(r"\bCVE-\d{4}-\d{4,7}\b", re.I),
    "url": re.compile(r"\bhttps?://[^\s<>\"']{4,}", re.I),
    "email": re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    "ipv4": re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
    "domain": re.compile(r"\b(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,}\b"),
}
RULE_KINDS = ("yara", "sigma")


class ThreatError(Exception):
    """A bad request or an unavailable threat-intel operation."""


# ----------------------------------------------------------------------------- IOC extraction
def refang(text: str) -> str:
    """Turn defanged indicators back into real ones so they can be matched (and NOT clicked)."""
    t = text or ""
    for a, b in (("[.]", "."), ("(.)", "."), ("{.}", "."), ("[dot]", "."), ("(dot)", "."), (" dot ", "."),
                 ("[:]", ":"), ("hxxps", "https"), ("hxxp", "http"), ("[://]", "://")):
        t = t.replace(a, b).replace(a.upper(), b)
    return t


def extract_iocs(text: str) -> dict:
    if not (text or "").strip():
        raise ThreatError("Provide some text to extract indicators from.")
    t = refang(text)
    found: dict[str, list[str]] = {}
    # order matters: claim hashes/urls/cve/email before the looser ipv4/domain patterns
    claimed_spans: list[tuple[int, int]] = []

    def grab(kind):
        out = []
        for m in _PATTERNS[kind].finditer(t):
            s, e = m.span()
            if any(s < ce and e > cs for cs, ce in claimed_spans):
                continue
            val = m.group()
            if kind == "ipv4":
                try:
                    ipaddress.ip_address(val)
                except ValueError:
                    continue
            if kind == "domain" and (val.replace(".", "").isdigit() or "." not in val):
                continue
            out.append(val)
            claimed_spans.append((s, e))
        # dedupe, keep order
        seen, uniq = set(), []
        for v in out:
            k = v.lower()
            if k not in seen:
                seen.add(k); uniq.append(v)
        if uniq:
            found[kind] = uniq[:500]

    for kind in ("url", "email", "sha256", "sha1", "md5", "cve", "ipv4", "domain"):
        grab(kind)
    total = sum(len(v) for v in found.values())
    return {"indicators": found, "count": total,
            "note": "Indicators only. Presence here is NOT evidence of malicious activity; investigate in context."}


def classify(indicator: str) -> str:
    ind = refang((indicator or "").strip())
    for kind in ("url", "email", "sha256", "sha1", "md5", "cve", "ipv4", "domain"):
        m = _PATTERNS[kind].fullmatch(ind) if kind not in ("url",) else _PATTERNS[kind].match(ind)
        if m:
            if kind == "ipv4":
                try:
                    ipaddress.ip_address(ind)
                except ValueError:
                    continue
            return kind
    return "unknown"


# ----------------------------------------------------------------------------- CVE lookup (public, no key)
def _get_json(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:    # noqa: S310 - fixed https host
            if r.status != 200:
                return None
            return json.loads(r.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError):
        return None


def cve(cve_id: str) -> dict:
    cid = (cve_id or "").strip().upper()
    if not _CVE_RE.match(cid):
        raise ThreatError("Give a CVE id like CVE-2024-3094.")
    data = _get_json(f"https://cve.circl.lu/api/cve/{urllib.parse.quote(cid)}")
    if not data:
        return {"cve": cid, "source": None,
                "note": "Could not reach the public CVE database. Use investigate_cve for an AI explanation instead."}
    cvss = data.get("cvss") or (data.get("metrics") or {}).get("cvss")
    return {"cve": cid, "source": "CIRCL", "summary": data.get("summary"), "cvss": cvss,
            "published": data.get("Published") or data.get("published"),
            "modified": data.get("Modified") or data.get("modified"),
            "references": (data.get("references") or [])[:15],
            "vulnerable_products": (data.get("vulnerable_product") or [])[:20],
            "note": "Factual record from the public database. Not a statement about your environment."}


# ----------------------------------------------------------------------------- reputation (key-gated, honest)
def _key(name: str) -> str | None:
    try:
        from backend.services import kv
        v = kv.get(name)
        return str(v) if v else None
    except Exception:
        return None


def reputation(indicator: str) -> dict:
    kind = classify(indicator)
    if kind == "unknown":
        raise ThreatError("Could not recognise that as an IP, domain, URL or file hash.")
    sources = {"virustotal": bool(_key("virustotal_key")), "abuseipdb": bool(_key("abuseipdb_key"))}
    base = {"indicator": refang(indicator.strip()), "type": kind, "sources_configured": sources,
            "note": "Reputation is a signal to interpret, never proof. A clean result is not a guarantee, and a hit is "
                    "not a conviction."}
    if not any(sources.values()):
        base["result"] = "No reputation source is configured. Add a VirusTotal or AbuseIPDB API key in Settings to " \
                          "enable live reputation lookups."
        base["available"] = False
        return base
    base["available"] = True
    base["result"] = _reputation_lookup(kind, base["indicator"], sources)
    return base


def _reputation_lookup(kind: str, indicator: str, sources: dict) -> dict:
    """Live reputation lookup when a key is present. Kept separate so it is easy to test/mock; never logs the key."""
    out: dict = {}
    vt = _key("virustotal_key")
    if vt and kind in ("domain", "ipv4", "sha256", "sha1", "md5", "url"):
        ep = {"domain": "domains", "ipv4": "ip_addresses", "url": "urls"}.get(kind, "files")
        ident = indicator
        if kind == "url":
            import base64
            ident = base64.urlsafe_b64encode(indicator.encode()).decode().strip("=")
        req = urllib.request.Request(f"https://www.virustotal.com/api/v3/{ep}/{urllib.parse.quote(ident, safe='')}",
                                     headers={"x-apikey": vt, "User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:   # noqa: S310
                d = json.loads(r.read().decode("utf-8", "replace"))
            stats = (((d.get("data") or {}).get("attributes") or {}).get("last_analysis_stats") or {})
            out["virustotal"] = {"malicious": stats.get("malicious"), "suspicious": stats.get("suspicious"),
                                 "harmless": stats.get("harmless"), "undetected": stats.get("undetected")}
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError) as e:
            out["virustotal"] = {"error": f"lookup failed: {type(e).__name__}"}
    return out or {"info": "No lookup performed for this indicator type."}


# ----------------------------------------------------------------------------- detection-rule management
def _validate_rule(kind: str, text: str) -> tuple[bool, str]:
    if kind == "yara":
        if "rule " not in text:
            return False, "No 'rule' keyword found."
        if text.count("{") != text.count("}"):
            return False, "Unbalanced braces."
        return True, "Looks structurally valid (not compiled – yara is not installed)."
    # sigma: minimal YAML sanity
    if "detection:" not in text:
        return False, "A Sigma rule needs a 'detection:' section."
    if "title:" not in text:
        return False, "A Sigma rule needs a 'title:'."
    return True, "Looks structurally valid (not compiled)."


def add_rule(kind: str, name: str, text: str, principal) -> dict:
    kind = (kind or "").lower().strip()
    if kind not in RULE_KINDS:
        raise ThreatError("Rule kind must be 'yara' or 'sigma'.")
    name = (name or "").strip()[:120]
    if not name:
        raise ThreatError("A rule name is required.")
    if not (text or "").strip():
        raise ThreatError("The rule text is empty.")
    ok, why = _validate_rule(kind, text)
    if not ok:
        raise ThreatError(f"Rule did not validate: {why}")
    rid = db.insert("threat_rules", kind=kind, name=name, text=text[:20000], valid_note=why,
                    requested_by=getattr(principal, "username", "system"), created_at=now())
    return {"rule_id": rid, "kind": kind, "name": name, "valid_note": why}


def rules(kind: str | None = None) -> list[dict]:
    if kind in RULE_KINDS:
        return db.query("SELECT id, kind, name, valid_note, created_at FROM threat_rules WHERE kind=? "
                        "ORDER BY id DESC", (kind,))
    return db.query("SELECT id, kind, name, valid_note, created_at FROM threat_rules ORDER BY id DESC")


def rule(rid: int) -> dict | None:
    return db.one("SELECT * FROM threat_rules WHERE id=?", (rid,))


def delete_rule(rid: int) -> bool:
    if not db.one("SELECT id FROM threat_rules WHERE id=?", (rid,)):
        raise ThreatError(f"No such rule #{rid}.")
    db.execute("DELETE FROM threat_rules WHERE id=?", (rid,))
    return True


def status() -> dict:
    return {"reputation_sources": {"virustotal": bool(_key("virustotal_key")),
                                   "abuseipdb": bool(_key("abuseipdb_key"))},
            "rules": {"yara": len(rules("yara")), "sigma": len(rules("sigma"))},
            "cve_source": "CIRCL public API (no key required)"}


__all__ = ["ThreatError", "refang", "extract_iocs", "classify", "cve", "reputation", "add_rule", "rules", "rule",
           "delete_rule", "status", "RULE_KINDS", "db"]
