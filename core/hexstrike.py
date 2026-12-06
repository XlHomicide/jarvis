"""HexStrike AI – authorized cybersecurity intelligence, integrated as a JARVIS Core capability.

This module is the control and **authorization** layer between JARVIS and the HexStrike AI server (0x4m4/hexstrike-ai,
MIT), an MCP/HTTP service that drives security tools (nmap, nuclei, gobuster, …). The server itself is run by
modules/hexstrike.py, bound to 127.0.0.1 only. Everything a JARVIS agent, a scheduled task or a remote client can do
with HexStrike passes through here, so the safety rules live in one place:

* TARGET SCOPE – nothing is scanned unless its target is in the owner's approved scope (``scope``). Loopback / this
  machine is always allowed; every other host, domain, CIDR or URL must be added explicitly (adding needs approval).
  Public-internet targets are therefore never scanned unless the owner authorised them. (Section 7 of the brief.)
* CLASSIFICATION – only a curated catalogue of tools is exposed (``CATALOG``); credential attacks, credential
  harvesting, persistence, destructive actions and HexStrike's arbitrary-command endpoint are deliberately NOT in it.
  Each tool is ``passive`` (safe, read-only/OSINT) or ``active`` (touches the target: needs an in-scope target and the
  normal approval policy). Exploitation is disabled by default – no exploit/destructive tool is in the catalogue.
* NO ARBITRARY COMMANDS – JARVIS never calls HexStrike's /api/process/execute-async or payload/exploit generators, and
  never passes free-text through to a shell. Targets are sanitised (no shell metacharacters) and extra flags come only
  from each tool's fixed allow-list, so HexStrike's own string-interpolation can't be used for injection.
* AUDIT & LIMITS – every run is recorded (hexstrike_runs) and audited; each call has a timeout. The server is
  loopback-only and never exposed (Tailscale-only remote access is unchanged).

Analysis, explanation, remediation and reports are produced by the normal AI router (stronger models + independent
review under Serious Mode)."""
from __future__ import annotations

import ipaddress
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlparse

from database.db import db, now

MODULE_ID = "hexstrike"
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1", "ip6-localhost"}
CALL_TIMEOUT = 900                     # a single tool run may take a while; capped so nothing hangs forever
# a target token: host / ip / domain – letters, digits, dot, colon (ipv6), hyphen only. No shell metacharacters, spaces.
_HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._:-]{0,253}[A-Za-z0-9])?$")
_PORT_RE = re.compile(r"^[0-9,\-]{1,40}$")


class HexStrikeError(Exception):
    pass


class ScopeError(HexStrikeError):
    pass


# --------------------------------------------------------------------------- tool catalogue
@dataclass(frozen=True)
class Tool:
    key: str
    name: str
    endpoint: str              # HexStrike server route, e.g. "/api/tools/nmap"
    field: str                 # request field carrying the target ("target" | "url" | "domain" | "file" | "")
    category: str
    classification: str        # "passive" | "active"
    target_kind: str           # "host" | "url" | "domain" | "file" | "none"
    desc: str
    requires_heavy: bool = False     # needs HexStrike's heavy deps (angr/pwntools/…) – reported, not assumed
    flags: tuple[str, ...] = ()      # the ONLY extra flags JARVIS will forward (nothing else is passed to a shell)


# Curated, safe subset. Credential attacks (hydra/john/hashcat/medusa/patator/responder/netexec/evil-winrm),
# persistence, destructive actions, exploit/payload generation and the raw-command endpoint are intentionally absent.
CATALOG: dict[str, Tool] = {t.key: t for t in [
    # --- Network Security
    Tool("nmap", "Nmap", "/api/tools/nmap", "target", "Network Security", "active", "host",
         "Port and service discovery.", flags=("-sV", "-sC", "-Pn", "-T3", "--top-ports")),
    Tool("masscan", "Masscan", "/api/tools/masscan", "target", "Network Security", "active", "host",
         "Fast port sweep (in-scope only)."),
    Tool("rustscan", "RustScan", "/api/tools/rustscan", "target", "Network Security", "active", "host",
         "Fast port scan."),
    # --- Web Application Security
    Tool("nuclei", "Nuclei", "/api/tools/nuclei", "target", "Web Application Security", "active", "url",
         "Template-based vulnerability scan."),
    Tool("nikto", "Nikto", "/api/tools/nikto", "target", "Web Application Security", "active", "url",
         "Web server misconfiguration scan."),
    Tool("gobuster", "Gobuster", "/api/tools/gobuster", "url", "Web Application Security", "active", "url",
         "Content/directory discovery."),
    Tool("ffuf", "ffuf", "/api/tools/ffuf", "url", "Web Application Security", "active", "url",
         "Web fuzzing."),
    Tool("sqlmap", "sqlmap", "/api/tools/sqlmap", "url", "Web Application Security", "active", "url",
         "SQL-injection testing (intrusive – in-scope only)."),
    Tool("wpscan", "WPScan", "/api/tools/wpscan", "url", "Web Application Security", "active", "url",
         "WordPress security scan."),
    Tool("wafw00f", "wafw00f", "/api/tools/wafw00f", "target", "Web Application Security", "passive", "url",
         "Identify a web application firewall."),
    Tool("whatweb", "WhatWeb", "/api/tools/whatweb", "target", "Web Application Security", "passive", "url",
         "Fingerprint web technologies."),
    Tool("katana", "Katana", "/api/tools/katana", "url", "Web Application Security", "active", "url",
         "Crawl a web application."),
    Tool("hakrawler", "hakrawler", "/api/tools/hakrawler", "url", "Web Application Security", "passive", "url",
         "Collect URLs/endpoints from a site."),
    # --- Vulnerability Intelligence (passive OSINT)
    Tool("cve_lookup", "CVE lookup", "/api/vuln-intel/cve-monitor", "", "Vulnerability Intelligence", "passive", "none",
         "Look up public CVE information."),
    # --- Bug Bounty Research / recon
    Tool("subfinder", "Subfinder", "/api/tools/subfinder", "domain", "Bug Bounty Research", "passive", "domain",
         "Passive subdomain discovery."),
    Tool("amass", "Amass", "/api/tools/amass", "domain", "Bug Bounty Research", "passive", "domain",
         "Attack-surface / subdomain mapping."),
    Tool("fierce", "fierce", "/api/tools/fierce", "domain", "Bug Bounty Research", "active", "domain",
         "DNS reconnaissance."),
    Tool("dnsenum", "dnsenum", "/api/tools/dnsenum", "domain", "Bug Bounty Research", "active", "domain",
         "DNS enumeration."),
    Tool("httpx", "httpx", "/api/tools/httpx", "url", "Bug Bounty Research", "active", "url",
         "Probe live HTTP services."),
    Tool("theharvester", "theHarvester", "/api/tools/theharvester", "domain", "Bug Bounty Research", "passive", "domain",
         "OSINT: emails, hosts, subdomains."),
    # --- Binary Analysis / Reverse Engineering (local files the owner owns; no network/scope)
    Tool("exiftool", "ExifTool", "/api/tools/exiftool", "file", "Binary Analysis", "passive", "file",
         "Read file metadata."),
    Tool("binwalk", "binwalk", "/api/tools/binwalk", "file", "Binary Analysis", "passive", "file",
         "Scan a file for embedded data."),
    Tool("radare2", "radare2", "/api/tools/radare2", "file", "Reverse Engineering", "passive", "file",
         "Static binary analysis.", requires_heavy=False),
    Tool("checksec", "checksec", "/api/tools/checksec", "file", "Binary Analysis", "passive", "file",
         "Binary hardening flags."),
    # --- CTF / Forensics Research (local files)
    Tool("foremost", "foremost", "/api/tools/foremost", "file", "CTF Research", "passive", "file",
         "File carving / recovery."),
    Tool("steghide", "steghide", "/api/tools/steghide", "file", "CTF Research", "passive", "file",
         "Detect/extract steganography."),
    Tool("volatility3", "Volatility 3", "/api/tools/volatility3", "memory_file", "CTF Research", "passive", "file",
         "Memory-image forensics.", requires_heavy=True),
    # --- Cloud / Container Security (need their own configuration; listed, not auto-run)
    Tool("trivy", "Trivy", "/api/tools/trivy", "target", "Container Security", "active", "none",
         "Scan an image/filesystem for known vulnerabilities."),
    Tool("prowler", "Prowler", "/api/tools/prowler", "", "Cloud Security", "active", "none",
         "Cloud security posture (needs cloud credentials)."),
    Tool("kube_bench", "kube-bench", "/api/tools/kube-bench", "", "Container Security", "passive", "none",
         "Kubernetes CIS benchmark (local cluster)."),
]}

CATEGORIES = ["Network Security", "Web Application Security", "Vulnerability Intelligence", "Binary Analysis",
              "Reverse Engineering", "Cloud Security", "Container Security", "CTF Research", "Security Auditing",
              "Bug Bounty Research"]

# Things JARVIS will never do through HexStrike, named so the intent is explicit and testable.
FORBIDDEN_ENDPOINTS = ("/api/process/execute-async", "/api/process/execute", "/api/command", "/api/python/execute",
                       "/api/ai/generate_payload", "/api/ai/test_payload", "/api/ai/advanced-payload-generation",
                       "/api/vuln-intel/exploit-generate", "/api/vuln-intel/zero-day-research",
                       "/api/vuln-intel/attack-chains")


# --------------------------------------------------------------------------- scope
def scope() -> list[str]:
    from backend.services import kv
    return list(kv.get("hexstrike_scope", []) or [])


def _host_of(target: str) -> str:
    t = (target or "").strip()
    if "://" in t:
        t = urlparse(t).hostname or ""
    elif t.startswith("//"):
        t = urlparse("http:" + t).hostname or ""
    else:
        t = t.split("/")[0].split(":")[0] if not _is_ipv6(t) else t
    return t.strip().rstrip(".").lower()


def _is_ipv6(t: str) -> bool:
    try:
        return isinstance(ipaddress.ip_address(t), ipaddress.IPv6Address)
    except ValueError:
        return False


def is_loopback(host: str) -> bool:
    if host in LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def in_scope(target: str) -> tuple[bool, str]:
    """A target is in scope if it is this machine (loopback) or matches an approved scope entry (exact host, parent
    domain, or CIDR). Everything else – all public and unlisted targets – is out of scope."""
    host = _host_of(target)
    if not host:
        return False, "no target host could be read"
    if is_loopback(host):
        return True, "this machine (loopback)"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    for entry in scope():
        e = entry.strip().lower().rstrip(".")
        if not e:
            continue
        if "/" in e and ip is not None:
            try:
                if ip in ipaddress.ip_network(e, strict=False):
                    return True, f"in approved range {entry}"
            except ValueError:
                pass
        if host == e or host.endswith("." + e):
            return True, f"matches approved scope {entry}"
        if ip is not None and e == host:
            return True, f"matches approved scope {entry}"
    return False, f"{host} is not in your approved scope – add it first (needs approval)"


def _valid_scope_entry(entry: str) -> str:
    e = (entry or "").strip().lower().rstrip(".")
    if not e or len(e) > 255:
        raise ScopeError("Empty or over-long scope entry")
    if "/" in e:
        try:
            ipaddress.ip_network(e, strict=False)
            return e
        except ValueError:
            raise ScopeError(f"'{entry}' is not a valid CIDR range")
    if is_loopback(e):
        raise ScopeError("Loopback is always in scope – no need to add it")
    if not _HOST_RE.match(e):
        raise ScopeError("A scope entry must be a hostname, domain, IP or CIDR (no spaces or special characters)")
    return e


def add_target(entry: str) -> list[str]:
    from backend.services import kv
    e = _valid_scope_entry(entry)
    cur = scope()
    if e not in cur:
        cur.append(e)
        kv.set("hexstrike_scope", cur)
    return cur


def remove_target(entry: str) -> list[str]:
    from backend.services import kv
    cur = [x for x in scope() if x != (entry or "").strip().lower().rstrip(".")]
    kv.set("hexstrike_scope", cur)
    return cur


# --------------------------------------------------------------------------- target validation
def sanitise_target(tool: Tool, target: str) -> str:
    """Return a safe target string for the tool, or raise. Rejects anything that could break out of an argument."""
    t = (target or "").strip()
    if tool.target_kind == "none":
        return ""
    if not t:
        raise HexStrikeError(f"{tool.name} needs a target")
    if any(c in t for c in " \t\n\r;|&`$<>()\"'\\!*?{}[]"):
        raise HexStrikeError("Target contains characters that are not allowed")
    if tool.target_kind == "file":
        from pathlib import Path
        p = Path(t).expanduser()
        if not p.is_absolute():
            raise HexStrikeError("Give the full path to the file")
        rp = p.resolve()
        if Path.home().resolve() not in rp.parents:
            raise HexStrikeError("Only files inside your home folder can be analysed")
        if not rp.is_file():
            raise HexStrikeError(f"No such file: {t}")
        return str(rp)
    if tool.target_kind == "url":
        if "://" not in t:
            t = "http://" + t
        u = urlparse(t)
        if u.scheme not in ("http", "https") or not u.hostname or not _HOST_RE.match(u.hostname):
            raise HexStrikeError("Give a valid http(s) URL")
        return t
    # host / domain
    host = t.split(":")[0] if not _is_ipv6(t) else t
    if not _HOST_RE.match(host):
        raise HexStrikeError("Give a valid host, IP or domain")
    return t


def classify_run(tool: Tool, target: str, principal) -> tuple[str, str]:
    """Approval risk for running a tool: passive = safe, active = moderate. Active needs an in-scope target, which is
    checked before the run; the risk here drives the approval policy (moderate runs free on the desktop, need approval
    from a remote device)."""
    if tool.classification == "passive":
        if tool.target_kind in ("host", "url", "domain"):
            return "safe", f"Passive {tool.category} lookup ({tool.name})."
        return "safe", f"{tool.name}: read-only {tool.category.lower()}."
    return "moderate", f"{tool.name} actively probes the target ({tool.category}); in-scope targets only."


# --------------------------------------------------------------------------- client
def _module():
    from modules.manager import manager
    return manager.get(MODULE_ID)


def base_url() -> str:
    port = int(_module().cfg("port", 8888) or 8888)
    return f"http://127.0.0.1:{port}"


def operational() -> tuple[bool, str]:
    from modules.manager import manager
    m = manager.get(MODULE_ID)
    if not m.enabled:
        return False, "The HexStrike module is disabled – enable and install it in JARVIS → Modules."
    h = manager.health(MODULE_ID)
    if not h.get("operational"):
        return False, f"HexStrike is not running ({h.get('status')}): {h.get('error') or h.get('connected_detail') or ''}"
    return True, "operational"


def health() -> dict:
    import httpx
    for path in ("/health", "/api/process/health-check"):
        try:
            r = httpx.get(base_url() + path, timeout=8)
            if r.status_code == 200:
                data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
                return {"ok": True, "endpoint": path, "detail": data}
        except Exception:
            continue
    raise HexStrikeError("HexStrike server did not answer on 127.0.0.1")


def _post(endpoint: str, payload: dict, timeout: int = CALL_TIMEOUT) -> dict:
    import httpx
    if endpoint in FORBIDDEN_ENDPOINTS or not endpoint.startswith("/api/"):
        raise HexStrikeError("Refused: that HexStrike endpoint is not permitted")
    try:
        r = httpx.post(base_url() + endpoint, json=payload, timeout=timeout)
    except httpx.HTTPError as exc:
        raise HexStrikeError(f"HexStrike request failed: {type(exc).__name__}")
    if r.status_code == 404:
        raise HexStrikeError("This tool's endpoint is not available in your HexStrike version")
    if r.status_code >= 500:
        raise HexStrikeError(f"HexStrike server error ({r.status_code})")
    try:
        return r.json()
    except ValueError:
        return {"raw": r.text[:4000]}


def discover() -> dict:
    """What JARVIS can use right now: catalogue grouped by category, with whether the server is reachable."""
    ok, why = operational()
    cats: dict[str, list[dict]] = {}
    for t in CATALOG.values():
        cats.setdefault(t.category, []).append(
            {"key": t.key, "name": t.name, "classification": t.classification, "target_kind": t.target_kind,
             "requires_heavy": t.requires_heavy, "desc": t.desc})
    return {"operational": ok, "detail": why, "categories": cats, "tool_count": len(CATALOG),
            "forbidden": list(FORBIDDEN_ENDPOINTS)}


# --------------------------------------------------------------------------- run a tool
def run_tool(tool_key: str, target: str = "", options: dict | None = None, principal=None,
             assessment_id: int | None = None) -> dict:
    tool = CATALOG.get(tool_key)
    if not tool:
        raise HexStrikeError(f"Unknown or not-permitted tool '{tool_key}'. See the catalogue (cyber_tools).")
    ok, why = operational()
    if not ok:
        raise HexStrikeError(why)
    safe_target = sanitise_target(tool, target)
    if tool.classification == "active" and tool.target_kind in ("host", "url", "domain"):
        ins, reason = in_scope(safe_target)
        if not ins:
            raise ScopeError(f"Out of scope: {reason}. Active scanning is only allowed against approved targets.")
    payload: dict = {}
    if tool.field and safe_target:
        payload[tool.field] = safe_target
    extra = _safe_flags(tool, (options or {}).get("flags"))
    if extra:
        payload["additional_args"] = extra
    t0 = time.time()
    status, summary, excerpt, err = "ok", "", "", None
    try:
        result = _post(tool.endpoint, payload)
        out = _result_text(result)
        excerpt = out[:8000]
        summary = (out.strip().splitlines() or [""])[0][:200]
    except HexStrikeError as exc:
        status, err, result = "error", str(exc), {"error": str(exc)}
    ms = int((time.time() - t0) * 1000)
    rid = db.insert("hexstrike_runs", tool=tool.key, category=tool.category, classification=tool.classification,
                    target=safe_target, status=status, summary=summary, output=excerpt, error=err,
                    requested_by=getattr(principal, "username", "owner"), source=getattr(principal, "client", "system"),
                    assessment_id=assessment_id, ms=ms, created_at=now())
    from core.events import bus
    bus.publish("hexstrike.run", {"id": rid, "tool": tool.key, "status": status, "target": safe_target})
    return {"run_id": rid, "tool": tool.key, "name": tool.name, "category": tool.category,
            "classification": tool.classification, "target": safe_target, "status": status, "ms": ms,
            "summary": summary, "output": excerpt, "error": err}


def _safe_flags(tool: Tool, flags) -> str:
    """Only flags from the tool's own allow-list are forwarded; everything else is dropped (no shell injection)."""
    if not flags or not tool.flags:
        return ""
    if isinstance(flags, str):
        flags = flags.split()
    out = []
    for raw in flags:
        f = str(raw).strip()
        if not f or not re.fullmatch(r"[A-Za-z0-9=,._-]+", f):   # a flag token only; never spaces or shell characters
            continue
        base, _, value = f.partition("=")
        if base not in tool.flags:
            continue
        if value and not _PORT_RE.match(value):                  # a value (e.g. --top-ports=100) must be numeric/range
            out.append(base)
        else:
            out.append(f)
    return " ".join(out)


def _result_text(result: dict) -> str:
    if not isinstance(result, dict):
        return str(result)[:8000]
    for k in ("output", "stdout", "result", "raw", "data"):
        v = result.get(k)
        if isinstance(v, str) and v.strip():
            return v
        if isinstance(v, dict):
            import json
            return json.dumps(v, indent=1)[:8000]
    import json
    return json.dumps(result, default=str)[:8000]


# --------------------------------------------------------------------------- planning & assessment
def plan_assessment(goal: str, target: str) -> dict:
    """Pick suitable catalogue tools for a target. Deterministic by target type; passive first."""
    kind = _target_kind(target)
    picks = [t for t in CATALOG.values() if t.target_kind == kind or (kind == "url" and t.target_kind in ("url", "host"))]
    picks.sort(key=lambda t: (t.classification != "passive", t.category, t.name))
    steps = [{"tool": t.key, "name": t.name, "classification": t.classification, "category": t.category,
              "needs_approval_from_remote": t.classification == "active"} for t in picks]
    ins, reason = in_scope(target) if kind != "file" else (True, "local file")
    return {"goal": goal, "target": target, "target_kind": kind, "in_scope": ins, "scope_note": reason,
            "passive_steps": [s for s in steps if s["classification"] == "passive"],
            "active_steps": [s for s in steps if s["classification"] == "active"],
            "note": "Passive steps can run now; active steps need an in-scope target (and approval from a remote device)."}


def _target_kind(target: str) -> str:
    t = (target or "").strip()
    if t.startswith(("http://", "https://")):
        return "url"
    if "/" in t and " " not in t and t.startswith(("/", "~")):
        return "file"
    host = _host_of(t)
    try:
        ipaddress.ip_address(host)
        return "host"
    except ValueError:
        return "domain" if "." in host else "host"


def runs(limit: int = 50, assessment_id: int | None = None) -> list[dict]:
    if assessment_id is not None:
        return db.query("SELECT id, tool, category, classification, target, status, summary, ms, created_at "
                        "FROM hexstrike_runs WHERE assessment_id=? ORDER BY id", (assessment_id,))
    return db.query("SELECT id, tool, category, classification, target, status, summary, ms, created_at "
                    "FROM hexstrike_runs ORDER BY id DESC LIMIT ?", (min(limit, 300),))


def run_detail(rid: int) -> dict | None:
    return db.one("SELECT * FROM hexstrike_runs WHERE id=?", (rid,))


# --------------------------------------------------------------------------- autonomous passive assessment
def start_assessment(goal: str, target: str, principal) -> dict:
    """Create an assessment record and run every PASSIVE catalogue step for the target now. Active steps are returned
    as a plan for the owner to approve – they are never launched automatically."""
    ok, why = operational()
    if not ok:
        raise HexStrikeError(why)
    plan = plan_assessment(goal, target)
    aid = db.insert("hexstrike_assessments", goal=goal[:500], target=target[:300], status="running",
                    requested_by=getattr(principal, "username", "owner"), source=getattr(principal, "client", "system"),
                    created_at=now(), updated_at=now())
    done = []
    for step in plan["passive_steps"]:
        try:
            done.append(run_tool(step["tool"], target, principal=principal, assessment_id=aid))
        except HexStrikeError as exc:
            done.append({"tool": step["tool"], "status": "error", "error": str(exc)})
    db.update("hexstrike_assessments", aid, status="passive_done", updated_at=now())
    return {"assessment_id": aid, "target": target, "passive_results": done,
            "active_plan": plan["active_steps"], "in_scope": plan["in_scope"], "scope_note": plan["scope_note"],
            "note": "Passive reconnaissance is done. Active scans need your approval and an in-scope target."}


def analyse(run_ids: list[int] | None = None, assessment_id: int | None = None, purpose: str = "security findings") -> str:
    """Have the AI router (stronger models + independent review under Serious Mode) interpret tool output into findings,
    severity and remediation. Analysis only – it never runs tools."""
    from core.intelligence import engine
    rows = []
    if assessment_id is not None:
        rows = db.query("SELECT tool, target, status, output FROM hexstrike_runs WHERE assessment_id=? ORDER BY id", (assessment_id,))
    elif run_ids:
        qs = ",".join("?" * len(run_ids))
        rows = db.query(f"SELECT tool, target, status, output FROM hexstrike_runs WHERE id IN ({qs}) ORDER BY id", tuple(run_ids))
    if not rows:
        raise HexStrikeError("No tool output to analyse")
    blocks = "\n\n".join(f"## {r['tool']} on {r['target']} ({r['status']})\n{(r['output'] or '')[:6000]}" for r in rows)
    system = ("You are a senior penetration tester writing up findings for the owner of the systems tested (all testing "
              "was authorised and in scope). From the tool output, list concrete findings with severity "
              "(critical/high/medium/low/info), the evidence, and specific remediation. Do not invent findings the "
              "output does not support. End with an overall risk summary.")
    return engine.complete(f"Tool output:\n{blocks}", purpose="security_analysis", system=system, max_tokens=2000)
