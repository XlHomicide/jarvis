"""RESEARCH AGENT – web research via OpenAI's web search tool, page reading, summaries."""
from __future__ import annotations

import re
from html import unescape

import httpx

from core import config
from core.orchestration.registry import registry

R = "research"


@registry.tool(R, "web_research",
               "Search the web for current information and return a sourced summary (uses OpenAI web search).",
               {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]})
def web_research(a):
    from core.intelligence.engine import client, record_usage
    c = client()
    model = config.settings.openai_research_model
    resp = c.responses.create(model=model, tools=[{"type": "web_search"}],
                              input=f"Research this and give a concise factual answer with source URLs: {a['query']}")
    record_usage(getattr(resp, "usage", None), model, "research")
    sources = []
    for item in getattr(resp, "output", []) or []:
        for part in getattr(item, "content", []) or []:
            for ann in getattr(part, "annotations", []) or []:
                url = getattr(ann, "url", None)
                if url and url not in sources:
                    sources.append(url)
    return {"answer": resp.output_text, "sources": sources[:10]}


def _html_to_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript|svg|head).*?</\1>", " ", html)
    html = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</h\d>|</li>", "\n", html)
    text = unescape(re.sub(r"<[^>]+>", " ", html))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", text)).strip()


@registry.tool(R, "read_webpage", "Fetch a web page and return its readable text.",
               {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]})
def read_webpage(a):
    url = a["url"]
    if not url.startswith(("http://", "https://")):
        raise ValueError("URL must start with http(s)://")
    r = httpx.get(url, timeout=25, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0 JARVIS"})
    r.raise_for_status()
    text = _html_to_text(r.text) if "html" in r.headers.get("content-type", "") else r.text
    return {"url": str(r.url), "status": r.status_code, "text": text[:15000], "truncated": len(text) > 15000}


@registry.tool(R, "get_news", "Latest headlines from configured RSS feeds (or a given feed URL).",
               {"type": "object", "properties": {"feed_url": {"type": "string"}, "tech": {"type": "boolean"}}})
def get_news(a):
    from backend.integrations import info
    from backend.services import kv
    feeds = [a["feed_url"]] if a.get("feed_url") else kv.get("tech_feeds" if a.get("tech") else "news_feeds")
    return info.headlines(feeds, 8)


@registry.tool(R, "get_weather", "Current weather and 3-day forecast (default: configured location).",
               {"type": "object", "properties": {"place": {"type": "string"}}})
def get_weather(a):
    from backend.integrations import info
    return info.weather(a.get("place"))
