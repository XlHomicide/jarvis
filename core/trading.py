"""Trading Centre – two completely separate worlds.

PAPER: a virtual account in the local database. Fills use genuine market quotes (Yahoo Finance / CoinGecko via
backend.integrations.info); if no real quote can be obtained the order is refused – a price is never invented.
Paper code never imports or calls a broker.

REAL: broker adapters (Alpaca implemented). Disabled until credentials are stored AND verified against the broker.
Placing an order needs a preview token (binding the exact asset/side/qty/type/account) and an explicit confirmation
from the desktop; the AI tools can only preview. Virtual and real balances are never combined.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets as pysecrets
import threading
import time
from typing import Any

import httpx

from backend.integrations import info
from backend.services import kv
from database.db import db, now
from security.secrets import secret_store

DEFAULT_START = 100_000.0
MAX_FILL_AGE_S = 120


class TradingError(RuntimeError):
    pass


# ====================================================================== market data
def quote(symbol: str, kind: str | None = None) -> dict:
    """Real quote in USD or raise TradingError – never a made-up number."""
    try:
        q = info.price(symbol, kind)
    except Exception as exc:
        raise TradingError(f"No real market quote for {symbol.upper()}: {type(exc).__name__}: {exc}") from exc
    px = q.get("price") if q.get("kind") == "stock" else q.get("price_usd")
    if not px or px <= 0:
        raise TradingError(f"Market data source returned no usable price for {symbol.upper()}.")
    return {"symbol": q["symbol"], "kind": q["kind"], "price": float(px), "source": q.get("source"), "ts": q.get("ts"),
            "stale_seconds": q.get("stale_seconds")}


def history(symbol: str, kind: str | None = None, days: int = 90) -> dict:
    """Real daily closes for a chart (Yahoo Finance for stocks, CoinGecko for crypto)."""
    symbol = symbol.upper()
    try:
        if kind == "crypto" or (kind is None and symbol in info.CRYPTO_IDS):
            cid = info.CRYPTO_IDS.get(symbol, symbol.lower())
            r = httpx.get(f"https://api.coingecko.com/api/v3/coins/{cid}/market_chart", headers=info.UA, timeout=20,
                          params={"vs_currency": "usd", "days": days, "interval": "daily"})
            r.raise_for_status()
            pts = [{"t": int(t / 1000), "close": c} for t, c in r.json()["prices"]]
            return {"symbol": symbol, "source": "coingecko.com", "points": pts}
        res = info.yahoo_chart(symbol, range_="1y" if days > 120 else "6mo", interval="1d")
        closes = res["indicators"]["quote"][0].get("close") or []
        pts = [{"t": t, "close": c} for t, c in zip(res.get("timestamp") or [], closes) if c is not None][-days:]
        if not pts:
            raise TradingError(f"No history for {symbol}")
        return {"symbol": symbol, "source": "finance.yahoo.com", "points": pts}
    except TradingError:
        raise
    except Exception as exc:
        raise TradingError(f"Could not load price history for {symbol}: {type(exc).__name__}: {exc}") from exc


# ====================================================================== PAPER TRADING
_schema_lock = threading.Lock()
_schema_done = False


def _schema() -> None:
    """Create tables and the single account row exactly once, even when several requests arrive together
    (the Trading page fires three at once on first load – a check-then-insert here raised a unique-key error)."""
    global _schema_done
    if _schema_done:
        return
    with _schema_lock:
        if _schema_done:
            return
        _create_schema()
        _schema_done = True


def _create_schema() -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS paper_account (
        id INTEGER PRIMARY KEY CHECK (id=1), cash REAL NOT NULL, starting_balance REAL NOT NULL, created_at REAL NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS paper_positions (
        symbol TEXT PRIMARY KEY, kind TEXT, qty REAL NOT NULL, avg_cost REAL NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS paper_orders (
        id INTEGER PRIMARY KEY, at REAL NOT NULL, symbol TEXT NOT NULL, kind TEXT, side TEXT NOT NULL, qty REAL NOT NULL,
        price REAL NOT NULL, fee REAL NOT NULL, realised REAL, source TEXT, status TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS paper_equity (at REAL NOT NULL, equity REAL NOT NULL, cash REAL NOT NULL)""")
    start = float(kv.get("paper_starting_balance", DEFAULT_START))
    db.execute("INSERT OR IGNORE INTO paper_account(id, cash, starting_balance, created_at) VALUES(1,?,?,?)", (start, start, now()))


def paper_account() -> dict:
    _schema()
    return db.one("SELECT * FROM paper_account WHERE id=1")


def paper_order(symbol: str, side: str, qty: float, kind: str | None = None) -> dict:
    """Market order against a real quote, filled in the virtual account only."""
    _schema()
    side = side.lower()
    if side not in ("buy", "sell"):
        raise TradingError("side must be 'buy' or 'sell'")
    qty = float(qty)
    if qty <= 0:
        raise TradingError("Quantity must be greater than zero.")
    q = quote(symbol, kind)
    if (q.get("stale_seconds") or 0) > MAX_FILL_AGE_S:
        raise TradingError(f"The latest real quote for {q['symbol']} is {q['stale_seconds']}s old (the market-data source is "
                           f"unavailable right now). Refusing to fill at an old price – try again shortly.")
    sym, px = q["symbol"], q["price"]
    fee = round(qty * px * float(kv.get("paper_fee_pct", 0.0)) / 100, 4)
    acct = paper_account()
    pos = db.one("SELECT * FROM paper_positions WHERE symbol=?", (sym,))
    realised = None
    if side == "buy":
        cost = qty * px + fee
        if cost > acct["cash"] + 1e-9:
            raise TradingError(f"Insufficient virtual cash: this order costs {cost:,.2f}, you have {acct['cash']:,.2f}.")
        if pos:
            nq = pos["qty"] + qty
            db.execute("UPDATE paper_positions SET qty=?, avg_cost=? WHERE symbol=?",
                       (nq, (pos["qty"] * pos["avg_cost"] + qty * px) / nq, sym))
        else:
            db.execute("INSERT INTO paper_positions(symbol, kind, qty, avg_cost) VALUES(?,?,?,?)", (sym, q["kind"], qty, px))
        db.execute("UPDATE paper_account SET cash=cash-? WHERE id=1", (cost,))
    else:
        if not pos or pos["qty"] + 1e-12 < qty:
            raise TradingError(f"Cannot sell {qty:g} {sym}: you hold {pos['qty'] if pos else 0:g} (no short selling).")
        realised = (px - pos["avg_cost"]) * qty - fee
        left = pos["qty"] - qty
        if left <= 1e-12:
            db.execute("DELETE FROM paper_positions WHERE symbol=?", (sym,))
        else:
            db.execute("UPDATE paper_positions SET qty=? WHERE symbol=?", (left, sym))
        db.execute("UPDATE paper_account SET cash=cash+? WHERE id=1", (qty * px - fee,))
    oid = db.insert("paper_orders", at=now(), symbol=sym, kind=q["kind"], side=side, qty=qty, price=px, fee=fee,
                    realised=realised, source=q["source"], status="filled")
    _snapshot({sym: px})
    return {"order_id": oid, "status": "filled", "symbol": sym, "side": side, "qty": qty, "price": px, "fee": fee,
            "realised_pnl": realised, "price_source": q["source"], "virtual": True}


def _snapshot(known: dict[str, float] | None = None) -> None:
    pf = paper_portfolio(refresh=False, known=known)
    db.insert("paper_equity", at=now(), equity=pf["equity"], cash=pf["cash"])


def paper_portfolio(refresh: bool = True, known: dict[str, float] | None = None) -> dict:
    """Positions valued at live quotes. A symbol whose quote cannot be fetched is flagged stale and valued at cost."""
    _schema()
    acct = paper_account()
    rows = []
    mv_total = 0.0
    for p in db.query("SELECT * FROM paper_positions ORDER BY symbol"):
        px, stale = None, False
        if known and p["symbol"] in known:
            px = known[p["symbol"]]
        elif refresh:
            try:
                px = quote(p["symbol"], p["kind"])["price"]
            except TradingError:
                px = None
        if px is None:
            px, stale = p["avg_cost"], True
        mv = px * p["qty"]
        mv_total += mv
        rows.append({"symbol": p["symbol"], "kind": p["kind"], "qty": p["qty"], "avg_cost": p["avg_cost"], "price": px,
                     "stale_price": stale, "market_value": mv, "unrealised_pnl": (px - p["avg_cost"]) * p["qty"],
                     "unrealised_pct": (px / p["avg_cost"] - 1) * 100 if p["avg_cost"] else None})
    equity = acct["cash"] + mv_total
    for r in rows:
        r["allocation_pct"] = r["market_value"] / equity * 100 if equity else 0
    realised = db.one("SELECT COALESCE(SUM(realised),0) AS r FROM paper_orders WHERE side='sell'")["r"]
    biggest = max(rows, key=lambda r: r["market_value"], default=None)
    return {"virtual": True, "cash": acct["cash"], "starting_balance": acct["starting_balance"], "equity": equity,
            "total_pnl": equity - acct["starting_balance"],
            "total_return_pct": (equity / acct["starting_balance"] - 1) * 100 if acct["starting_balance"] else 0,
            "realised_pnl": realised, "unrealised_pnl": sum(r["unrealised_pnl"] for r in rows), "positions": rows,
            "allocation": [{"name": "Cash", "pct": acct["cash"] / equity * 100 if equity else 100}] +
                          [{"name": r["symbol"], "pct": r["allocation_pct"]} for r in rows],
            "risk": {"largest_position": biggest["symbol"] if biggest else None,
                     "largest_position_pct": biggest["allocation_pct"] if biggest else 0,
                     "invested_pct": mv_total / equity * 100 if equity else 0, "position_count": len(rows)},
            "any_stale_prices": any(r["stale_price"] for r in rows)}


def paper_orders(limit: int = 100) -> list[dict]:
    _schema()
    return db.query("SELECT * FROM paper_orders ORDER BY id DESC LIMIT ?", (min(limit, 500),))


def paper_equity_curve() -> list[dict]:
    _schema()
    return db.query("SELECT at, equity FROM paper_equity ORDER BY at")


def paper_reset(starting_balance: float | None = None) -> dict:
    _schema()
    start = float(starting_balance) if starting_balance else float(kv.get("paper_starting_balance", DEFAULT_START))
    if start <= 0:
        raise TradingError("Starting balance must be positive.")
    kv.set("paper_starting_balance", start)
    for t in ("paper_positions", "paper_orders", "paper_equity"):
        db.execute(f"DELETE FROM {t}")
    db.execute("UPDATE paper_account SET cash=?, starting_balance=?, created_at=? WHERE id=1", (start, start, now()))
    return {"reset": True, "starting_balance": start}


# ====================================================================== REAL TRADING (broker adapters)
class Broker:
    id = ""
    name = ""
    fields: tuple[str, ...] = ()

    def account(self) -> dict: raise NotImplementedError
    def positions(self) -> list[dict]: raise NotImplementedError
    def orders(self) -> list[dict]: raise NotImplementedError
    def submit(self, order: dict) -> dict: raise NotImplementedError
    def cancel(self, order_id: str) -> dict: raise NotImplementedError
    def estimate(self, order: dict) -> dict: raise NotImplementedError


class Alpaca(Broker):
    """Alpaca Markets (US-regulated broker) REST API. ``environment`` = 'paper' uses Alpaca's own paper endpoint, which
    is still a *broker* account, kept strictly apart from JARVIS's virtual paper account."""
    id, name = "alpaca", "Alpaca"
    fields = ("key_id", "secret_key")

    def _env(self) -> str:
        return kv.get("broker.alpaca.environment", "paper")

    def _base(self) -> str:
        return "https://api.alpaca.markets" if self._env() == "live" else "https://paper-api.alpaca.markets"

    def _hdr(self) -> dict:
        k, s = secret_store.get("broker.alpaca.key_id"), secret_store.get("broker.alpaca.secret_key")
        if not (k and s):
            raise TradingError("Alpaca credentials are not stored.")
        return {"APCA-API-KEY-ID": k, "APCA-API-SECRET-KEY": s}

    def _call(self, method: str, path: str, **kw) -> Any:
        try:
            r = httpx.request(method, self._base() + path, headers=self._hdr(), timeout=20, **kw)
        except httpx.HTTPError as exc:
            raise TradingError(f"Cannot reach Alpaca: {type(exc).__name__}: {exc}") from exc
        if r.status_code in (401, 403):
            raise TradingError("Alpaca rejected the credentials (HTTP %d). Check the key, secret and environment." % r.status_code)
        if r.status_code >= 400:
            raise TradingError(f"Alpaca error HTTP {r.status_code}: {r.text[:300]}")
        return r.json() if r.text else {}

    def account(self) -> dict:
        a = self._call("GET", "/v2/account")
        return {"broker": self.id, "environment": self._env(), "account_number": a.get("account_number"),
                "status": a.get("status"), "currency": a.get("currency"), "cash": float(a.get("cash", 0)),
                "equity": float(a.get("equity", 0)), "buying_power": float(a.get("buying_power", 0)),
                "trading_blocked": a.get("trading_blocked")}

    def positions(self) -> list[dict]:
        return [{"symbol": p["symbol"], "qty": float(p["qty"]), "avg_cost": float(p["avg_entry_price"]),
                 "price": float(p["current_price"]), "market_value": float(p["market_value"]),
                 "unrealised_pnl": float(p["unrealized_pl"])} for p in self._call("GET", "/v2/positions")]

    def orders(self) -> list[dict]:
        return [{"id": o["id"], "symbol": o["symbol"], "side": o["side"], "qty": o.get("qty"), "type": o["type"],
                 "status": o["status"], "submitted_at": o.get("submitted_at"), "filled_avg_price": o.get("filled_avg_price")}
                for o in self._call("GET", "/v2/orders", params={"status": "all", "limit": 100})]

    def estimate(self, o: dict) -> dict:
        q = quote(o["symbol"])
        return {"estimated_price": q["price"], "price_source": q["source"], "estimated_cost": q["price"] * o["qty"],
                "fees": 0.0, "fee_note": "Alpaca charges no commission on US stocks; regulatory fees may apply on sells."}

    def submit(self, o: dict) -> dict:
        body = {"symbol": o["symbol"], "qty": str(o["qty"]), "side": o["side"], "type": o.get("type", "market"),
                "time_in_force": "day"}
        if body["type"] == "limit":
            body["limit_price"] = str(o["limit_price"])
        r = self._call("POST", "/v2/orders", json=body)
        return {"order_id": r["id"], "status": r["status"]}

    def cancel(self, order_id: str) -> dict:
        self._call("DELETE", f"/v2/orders/{order_id}")
        return {"cancelled": order_id}


BROKERS: dict[str, Broker] = {"alpaca": Alpaca()}


def broker(bid: str) -> Broker:
    if bid not in BROKERS:
        raise TradingError(f"Unsupported broker '{bid}'. Supported: {', '.join(BROKERS)}.")
    return BROKERS[bid]


def broker_save(bid: str, creds: dict, environment: str = "paper") -> dict:
    """Store credentials (encrypted) and verify them against the broker; trading stays disabled if verification fails."""
    b = broker(bid)
    for f in b.fields:
        if not creds.get(f):
            raise TradingError(f"Missing {f}.")
    if environment not in ("paper", "live"):
        raise TradingError("environment must be 'paper' or 'live'")
    for f in b.fields:
        secret_store.set(f"broker.{bid}.{f}", creds[f].strip())
    kv.set(f"broker.{bid}.environment", environment)
    kv.set(f"broker.{bid}.verified", False)
    acct = b.account()                      # raises TradingError if rejected
    kv.set(f"broker.{bid}.verified", True)
    return acct


def broker_status() -> list[dict]:
    out = []
    for bid, b in BROKERS.items():
        has = all(secret_store.get(f"broker.{bid}.{f}") for f in b.fields)
        out.append({"id": bid, "name": b.name, "credentials_stored": has, "verified": bool(kv.get(f"broker.{bid}.verified", False)),
                    "environment": kv.get(f"broker.{bid}.environment", "paper"),
                    "real_trading_enabled": has and bool(kv.get(f"broker.{bid}.verified", False))})
    return out


def broker_disconnect(bid: str) -> dict:
    b = broker(bid)
    for f in b.fields:
        secret_store.set(f"broker.{bid}.{f}", "")      # empty value deletes the secret
    kv.set(f"broker.{bid}.verified", False)
    return {"disconnected": bid}


def _require_enabled(bid: str) -> Broker:
    b = broker(bid)
    st = next(s for s in broker_status() if s["id"] == bid)
    if not st["real_trading_enabled"]:
        raise TradingError(f"Real trading is disabled: {b.name} is not connected and verified. Connect it in Trading → Real.")
    return b


def real_overview(bid: str) -> dict:
    b = _require_enabled(bid)
    return {"virtual": False, "account": b.account(), "positions": b.positions(), "orders": b.orders()}


# ---- confirmation: preview binds the exact order; submit needs that token back
_SECRET = pysecrets.token_bytes(32)      # per-process: a token cannot survive a restart
TOKEN_TTL = 120


def _token(bid: str, o: dict, exp: int) -> str:
    msg = f"{bid}|{o['symbol']}|{o['side']}|{o['qty']}|{o.get('type','market')}|{o.get('limit_price')}|{exp}".encode()
    return f"{exp}.{hmac.new(_SECRET, msg, hashlib.sha256).hexdigest()}"


def _norm_order(o: dict) -> dict:
    side = str(o.get("side", "")).lower()
    if side not in ("buy", "sell"):
        raise TradingError("side must be buy or sell")
    qty = float(o.get("qty", 0))
    if qty <= 0:
        raise TradingError("Quantity must be greater than zero.")
    typ = o.get("type", "market")
    if typ not in ("market", "limit"):
        raise TradingError("type must be market or limit")
    if typ == "limit" and not o.get("limit_price"):
        raise TradingError("A limit order needs a limit_price.")
    return {"symbol": str(o["symbol"]).upper(), "side": side, "qty": qty, "type": typ, "limit_price": o.get("limit_price")}


def real_preview(bid: str, order: dict) -> dict:
    b = _require_enabled(bid)
    o = _norm_order(order)
    acct = b.account()
    est = b.estimate(o)
    exp = int(time.time()) + TOKEN_TTL
    return {"real_money": acct["environment"] == "live", "broker": b.name, "account": acct["account_number"],
            "environment": acct["environment"], "order": o, **est, "confirm_token": _token(bid, o, exp),
            "expires_in_s": TOKEN_TTL,
            "warning": "Nothing has been sent. Confirm to place this exact order."}


def real_submit(bid: str, order: dict, confirm_token: str) -> dict:
    b = _require_enabled(bid)
    o = _norm_order(order)
    try:
        exp = int(confirm_token.split(".", 1)[0])
    except (ValueError, AttributeError):
        raise TradingError("Missing or malformed confirmation token – preview the order first.")
    if exp < time.time():
        raise TradingError("The confirmation has expired – preview the order again.")
    if not hmac.compare_digest(confirm_token, _token(bid, o, exp)):
        raise TradingError("The order differs from the one you previewed. Preview it again.")
    res = b.submit(o)
    db.execute("CREATE TABLE IF NOT EXISTS real_order_log (id INTEGER PRIMARY KEY, at REAL, broker TEXT, order_json TEXT, result TEXT)")
    import json as _j
    db.insert("real_order_log", at=now(), broker=bid, order_json=_j.dumps(o), result=_j.dumps(res))
    return {"submitted": True, "real_money": kv.get(f"broker.{bid}.environment") == "live", **res}
