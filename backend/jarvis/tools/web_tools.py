"""Approved web access for the research agent (read-only, size-limited, SSRF-protected)."""

from __future__ import annotations

import html
import ipaddress
import re
import socket
from urllib.parse import urlparse

from jarvis.ai.tools import RiskAssessment, ToolContext, ToolResult, tool
from jarvis.security.command_policy import Risk


def _host_is_private(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return True
    return False


def _fetch_risk(ctx: ToolContext, args: dict) -> RiskAssessment:
    url = args.get("url", "")
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        return RiskAssessment(Risk.BLOCKED, ["only http(s) URLs are allowed"])
    sec = ctx.app.settings.current.security
    host = p.hostname.lower()
    if any(host == d or host.endswith("." + d) for d in sec.web_fetch_deny_domains):
        return RiskAssessment(Risk.BLOCKED, [f"{host} is on the deny list"])
    if sec.web_fetch_allow_domains and not any(host == d or host.endswith("." + d) for d in sec.web_fetch_allow_domains):
        return RiskAssessment(Risk.BLOCKED, [f"{host} is not on the allow list"])
    if host in ("localhost",) or _host_is_private(host):
        return RiskAssessment(Risk.BLOCKED, ["refusing to fetch local/private network addresses"])
    return RiskAssessment(Risk.LOW, [], f"fetch {url}")


def html_to_text(raw: str) -> tuple[str, str]:
    title_m = re.search(r"<title[^>]*>(.*?)</title>", raw, re.S | re.I)
    title = html.unescape(title_m.group(1).strip()) if title_m else ""
    raw = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header)[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h[1-6]>|</tr>", "\n", raw)
    raw = re.sub(r"(?i)<li[^>]*>", "• ", raw)
    raw = re.sub(r"(?s)<pre[^>]*>(.*?)</pre>", lambda m: "\n```\n" + m.group(1) + "\n```\n", raw)
    text = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return title, text.strip()


@tool("fetch_url", "Fetch a public web page / documentation URL and return its readable text.", "web", Risk.LOW,
      risk_fn=_fetch_risk, timeout=45)
async def fetch_url(ctx: ToolContext, url: str, max_chars: int = 12000) -> ToolResult:
    from jarvis.core.http import httpx

    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True, headers={"User-Agent": "JARVIS-research/3.0"}) as client:
            async with client.stream("GET", url) as r:
                final_host = r.url.host or ""
                if final_host and (final_host == "localhost" or _host_is_private(final_host)):
                    return ToolResult.fail("redirected to a private address; refused")
                chunks, size = [], 0
                async for chunk in r.aiter_bytes():
                    chunks.append(chunk)
                    size += len(chunk)
                    if size > 3_000_000:
                        break
                body = b"".join(chunks)
                ctype = r.headers.get("content-type", "")
                status = r.status_code
    except httpx.HTTPError as exc:
        return ToolResult.fail(f"fetch failed: {exc}")
    text = body.decode("utf-8", errors="replace")
    title = ""
    if "html" in ctype or text.lstrip().startswith("<"):
        title, text = html_to_text(text)
    limit = max(1000, min(max_chars, 40000))
    return ToolResult(status < 400, f"HTTP {status}: {title or url}",
                      {"url": url, "status": status, "title": title, "content_type": ctype,
                       "text": text[:limit], "truncated": len(text) > limit},
                      error="" if status < 400 else f"HTTP {status}")


@tool("read_manual", "Read a local man page or `--help` output for a command (offline documentation).", "web", timeout=30)
async def read_manual(ctx: ToolContext, command: str) -> ToolResult:
    from jarvis.services.terminal import run_exec

    if not re.fullmatch(r"[A-Za-z0-9_.+\-]{1,60}", command):
        return ToolResult.fail("invalid command name")
    rc, out, err = await run_exec(["man", "-P", "cat", command], timeout=20, env={"MANWIDTH": "100", "PATH": "/usr/bin:/bin"})
    if rc != 0 or not out.strip():
        rc, out, err = await run_exec([command, "--help"], timeout=10)
    text = re.sub(r".\x08", "", out or err)
    return ToolResult(bool(text.strip()), f"documentation for {command}", text[:15000], error="" if text.strip() else "no documentation found")
