"""/api/trading – paper trading, charts and broker (real) trading. Real credentials and orders are desktop-only."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.api.app import local_only, principal
from core import market, trading, trading_game
from core.orchestration.registry import registry
from security.auth import Principal
from security.policy import audit

router = APIRouter(prefix="/api/trading")
Auth = Depends(principal)


def _err(exc: Exception):
    raise HTTPException(400, str(exc))


@router.get("/quote")
async def quote(symbol: str, kind: str | None = None, p: Principal = Auth):
    try:
        return await asyncio.to_thread(trading.quote, symbol, kind)
    except trading.TradingError as exc:
        raise HTTPException(502, str(exc))


@router.get("/history")
async def history(symbol: str, kind: str | None = None, days: int = 90, p: Principal = Auth):
    try:
        return await asyncio.to_thread(trading.history, symbol, kind, min(max(days, 5), 365))
    except trading.TradingError as exc:
        raise HTTPException(502, str(exc))


# ------------------------------------------------------------ paper
@router.get("/paper")
async def paper(refresh: bool = True, p: Principal = Auth):
    return await asyncio.to_thread(trading.paper_portfolio, refresh)


@router.get("/paper/orders")
def paper_orders(p: Principal = Auth):
    return trading.paper_orders()


@router.get("/paper/equity")
def paper_equity(p: Principal = Auth):
    return trading.paper_equity_curve()


class PaperOrderIn(BaseModel):
    symbol: str
    side: str
    qty: float
    kind: str | None = None


@router.post("/paper/order")
async def paper_order(body: PaperOrderIn, p: Principal = Auth):
    return await asyncio.to_thread(registry.execute, "paper_trade", body.model_dump(), p)


class ResetIn(BaseModel):
    starting_balance: float | None = None
    player: str | None = None


@router.post("/paper/reset")
def paper_reset(body: ResetIn, p: Principal = Depends(local_only)):
    try:
        archived = trading_game.archive_run()            # the finished run goes on the local leaderboard first
        if body.player:
            trading_game.set_player_name(body.player)
        r = trading.paper_reset(body.starting_balance)
        r["archived"] = archived
    except trading.TradingError as exc:
        _err(exc)
    audit(p, "trading.paper_reset", body.model_dump(), "ok", None, "trading", "moderate")
    return r


# ------------------------------------------------------------ game layer (paper only)
@router.get("/game")
async def game(p: Principal = Auth):
    return await asyncio.to_thread(trading_game.profile, True)


@router.get("/game/leaderboard")
def game_leaderboard(p: Principal = Auth):
    return trading_game.leaderboard()


@router.get("/tickers")
async def tickers(p: Principal = Auth):
    return await asyncio.to_thread(trading_game.tickers)


class PlayerIn(BaseModel):
    name: str


@router.put("/game/player")
def game_player(body: PlayerIn, p: Principal = Depends(local_only)):
    try:
        return {"player": trading_game.set_player_name(body.name)}
    except trading.TradingError as exc:
        _err(exc)


class WatchIn(BaseModel):
    symbol: str
    kind: str = "stock"


@router.get("/watchlist")
def watchlist_get(p: Principal = Auth):
    from backend.integrations import info
    return info.watchlist()


@router.post("/watchlist")
def watchlist_add(body: WatchIn, p: Principal = Auth):
    from backend.integrations import info
    if not body.symbol.strip().isascii() or len(body.symbol) > 12:
        raise HTTPException(400, "Invalid symbol")
    return info.watch(body.symbol.strip(), body.kind if body.kind in ("stock", "crypto") else "stock")


@router.delete("/watchlist/{symbol}")
def watchlist_del(symbol: str, p: Principal = Auth):
    from backend.integrations import info
    return {"removed": info.unwatch(symbol)}


# ------------------------------------------------------------ Trading City (market intelligence, all from real providers)
@router.get("/city")
async def city_snapshot(fresh: bool = False, p: Principal = Auth):
    return await asyncio.to_thread(market.snapshot, fresh)


@router.get("/analysis")
async def city_analysis(symbol: str, kind: str | None = None, p: Principal = Auth):
    try:
        return await asyncio.to_thread(market.analysis, symbol, kind)
    except trading.TradingError as exc:
        raise HTTPException(502, str(exc))


@router.get("/signals")
async def city_signals(fresh: bool = False, p: Principal = Auth):
    sigs, problems = await asyncio.to_thread(market.signals, fresh)
    return {"signals": sigs, "problems": problems, "disclaimer": "Technical-indicator observations computed from real price history. Not financial advice."}


class AskIn(BaseModel):
    question: str


@router.post("/avatar/ask")
async def avatar_ask(body: AskIn, p: Principal = Auth):
    try:
        return await asyncio.to_thread(market.ask, body.question)
    except trading.TradingError as exc:
        raise HTTPException(400, str(exc))


# ------------------------------------------------------------ real (broker)
@router.get("/brokers")
def brokers(p: Principal = Auth):
    return trading.broker_status()


class BrokerIn(BaseModel):
    broker: str = "alpaca"
    key_id: str
    secret_key: str
    environment: str = "paper"


@router.post("/brokers/connect")
async def broker_connect(body: BrokerIn, p: Principal = Depends(local_only)):
    try:
        acct = await asyncio.to_thread(trading.broker_save, body.broker, {"key_id": body.key_id, "secret_key": body.secret_key}, body.environment)
    except trading.TradingError as exc:
        audit(p, "trading.broker_connect", {"broker": body.broker}, "error", str(exc), "trading", "dangerous")
        raise HTTPException(400, str(exc))
    audit(p, "trading.broker_connect", {"broker": body.broker, "environment": body.environment}, "ok", None, "trading", "dangerous")
    return {"connected": True, "account": acct}


@router.post("/brokers/{bid}/disconnect")
def broker_disconnect(bid: str, p: Principal = Depends(local_only)):
    try:
        r = trading.broker_disconnect(bid)
    except trading.TradingError as exc:
        _err(exc)
    audit(p, "trading.broker_disconnect", {"broker": bid}, "ok", None, "trading", "dangerous")
    return r


@router.get("/real/{bid}")
async def real(bid: str, p: Principal = Auth):
    try:
        return await asyncio.to_thread(trading.real_overview, bid)
    except trading.TradingError as exc:
        raise HTTPException(409, str(exc))


class RealOrderIn(BaseModel):
    symbol: str
    side: str
    qty: float
    type: str = "market"
    limit_price: float | None = None


@router.post("/real/{bid}/preview")
async def real_preview(bid: str, body: RealOrderIn, p: Principal = Depends(local_only)):
    try:
        return await asyncio.to_thread(trading.real_preview, bid, body.model_dump())
    except trading.TradingError as exc:
        raise HTTPException(409, str(exc))


class RealConfirmIn(RealOrderIn):
    confirm_token: str
    confirmed: bool = False


@router.post("/real/{bid}/order")
async def real_order(bid: str, body: RealConfirmIn, p: Principal = Depends(local_only)):
    """Places a REAL order. Needs the preview's token and confirmed=true, from the desktop only."""
    if not body.confirmed:
        raise HTTPException(400, "Explicit confirmation required (confirmed=true after showing the preview).")
    order = body.model_dump(exclude={"confirm_token", "confirmed"})
    try:
        r = await asyncio.to_thread(trading.real_submit, bid, order, body.confirm_token)
    except trading.TradingError as exc:
        audit(p, "trading.real_order", order, "error", str(exc), "trading", "dangerous")
        raise HTTPException(409, str(exc))
    audit(p, "trading.real_order", order, "ok", r, "trading", "dangerous")
    return r
