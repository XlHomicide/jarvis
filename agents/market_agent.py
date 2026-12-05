"""MARKET RESEARCH AGENT – read-only market data, watchlists, alerts.

There is deliberately NO tool that can place orders or move money. Any request to
trade is refused by policy (see security/policy.py) and the system prompt.
"""
from __future__ import annotations

from backend.integrations import info
from core.orchestration.registry import registry

M = "market"


@registry.tool(M, "get_price", "Current price of a stock/ETF/index (e.g. AAPL, TSLA, ^SPX) or crypto (BTC, ETH).",
               {"type": "object", "properties": {"symbol": {"type": "string"},
                                                 "kind": {"type": "string", "enum": ["stock", "crypto"]}},
                "required": ["symbol"]})
def get_price(a):
    return info.price(a["symbol"], a.get("kind"))


@registry.tool(M, "watchlist", "Show the market watchlist with latest prices.")
def watchlist(a):
    return info.check_watchlist()


@registry.tool(M, "watch_symbol", "Add/update a watchlist symbol with optional price alerts.",
               {"type": "object", "properties": {"symbol": {"type": "string"},
                                                 "kind": {"type": "string", "enum": ["stock", "crypto"]},
                                                 "alert_above": {"type": "number"}, "alert_below": {"type": "number"}},
                "required": ["symbol"]})
def watch_symbol(a):
    return info.watch(a["symbol"], a.get("kind", "stock"), a.get("alert_above"), a.get("alert_below"))


@registry.tool(M, "unwatch_symbol", "Remove a symbol from the watchlist.",
               {"type": "object", "properties": {"symbol": {"type": "string"}}, "required": ["symbol"]})
def unwatch_symbol(a):
    return info.unwatch(a["symbol"])


@registry.tool(M, "execute_trade", "Placeholder that always refuses: JARVIS never executes financial transactions.",
               {"type": "object", "properties": {"details": {"type": "string"}}},
               risk=lambda a: ("forbidden", "JARVIS never executes financial transactions. Place trades yourself with your broker."))
def execute_trade(a):  # pragma: no cover - never reached (forbidden)
    raise PermissionError("Financial transactions are not permitted")
