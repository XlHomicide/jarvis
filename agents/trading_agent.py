"""TRADING AGENT – paper trading (virtual money) and read-only/preview access to a connected broker.

There is deliberately NO tool that places a real order: real orders need a preview token plus an explicit
confirmation on the desktop (POST /api/trading/real/order), never the AI.
"""
from __future__ import annotations

from core import trading
from core.orchestration.registry import registry

T = "trading"
STR = {"type": "string"}


def _p(required=(), **props):
    return {"type": "object", "properties": props, "required": list(required)}


@registry.tool(T, "paper_portfolio", "The VIRTUAL paper-trading portfolio: cash, positions, P&L, allocation, risk. Not real money.")
def paper_portfolio(a):
    return trading.paper_portfolio()


@registry.tool(T, "paper_trade", "Place a VIRTUAL market order in the paper account at a real market quote. No real money moves.",
               _p(["symbol", "side", "qty"], symbol=STR, side={"type": "string", "enum": ["buy", "sell"]},
                  qty={"type": "number"}, kind={"type": "string", "enum": ["stock", "crypto"]}), risk="moderate")
def paper_trade(a):
    from core import trading_game
    before = trading_game.profile()
    res = trading.paper_order(a["symbol"], a["side"], a["qty"], a.get("kind"))
    res["game"] = trading_game.diff(before, trading_game.profile())       # XP, level-ups, achievements and challenges this trade earned
    return res


@registry.tool(T, "broker_status", "Which brokers are connected/verified. Real trading is disabled until one is.")
def broker_status(a):
    return trading.broker_status()


@registry.tool(T, "real_account_overview", "Balance, positions and orders from the connected REAL broker account (read-only).",
               _p(broker=STR))
def real_account_overview(a):
    return trading.real_overview(a.get("broker") or "alpaca")


@registry.tool(T, "real_order_preview", "Preview (do NOT place) a real broker order: shows asset, quantity, estimated cost, fees "
               "and account. Placing it needs the owner's explicit confirmation in the Trading Centre.",
               _p(["symbol", "side", "qty"], symbol=STR, side={"type": "string", "enum": ["buy", "sell"]}, qty={"type": "number"},
                  type={"type": "string", "enum": ["market", "limit"]}, limit_price={"type": "number"}, broker=STR))
def real_order_preview(a):
    r = trading.real_preview(a.get("broker") or "alpaca", a)
    r.pop("confirm_token", None)          # the AI never receives the token that would let it place the order
    return r
