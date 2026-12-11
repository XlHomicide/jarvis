"""Market intelligence for the Trading City. Everything is computed from REAL provider data (Yahoo Finance, CoinGecko, the configured RSS
feeds, alternative.me for the crypto Fear & Greed index, the local paper-trading database). A section that cannot be fetched is listed in
``unavailable`` with the reason; stale values carry ``stale_seconds``. No price, indicator or headline is ever invented.
Signals are technical-indicator observations, not financial advice."""
from __future__ import annotations

import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

from backend.integrations import info
from backend.services import kv
from core import config, trading
from database.db import db

UNIVERSE = {
    "stocks": [("AAPL", "Apple"), ("MSFT", "Microsoft"), ("NVDA", "NVIDIA"), ("TSLA", "Tesla"), ("AMZN", "Amazon"), ("SPY", "S&P 500 ETF")],
    "crypto": [("BTC", "Bitcoin"), ("ETH", "Ethereum"), ("SOL", "Solana"), ("XRP", "XRP"), ("DOGE", "Dogecoin"), ("ADA", "Cardano")],
    "forex": [("EURUSD=X", "EUR/USD"), ("GBPUSD=X", "GBP/USD"), ("USDJPY=X", "USD/JPY"), ("AUDUSD=X", "AUD/USD"), ("USDCAD=X", "USD/CAD"), ("USDCHF=X", "USD/CHF")],
    "commodities": [("GC=F", "Gold"), ("SI=F", "Silver"), ("CL=F", "Crude Oil (WTI)"), ("NG=F", "Natural Gas"), ("HG=F", "Copper"), ("ZW=F", "Wheat")],
}
SIGNAL_SYMBOLS = ["AAPL", "NVDA", "SPY", "BTC", "ETH", "SOL", "EURUSD=X", "GC=F", "CL=F"]
SNAP_TTL, SIGNAL_TTL = 90, 900
_lock = threading.Lock()
_snap: tuple[float, dict] | None = None
_sig: tuple[float, list] | None = None


def asset_class(symbol: str) -> str:
    s = symbol.upper()
    if s.endswith("=X"):
        return "forex"
    if s.endswith("=F"):
        return "commodities"
    if s in info.CRYPTO_IDS:
        return "crypto"
    return "stocks"


# ------------------------------------------------------------------ indicators (pure functions, unit-tested)
def sma(vals: list[float], n: int) -> list[float | None]:
    out: list[float | None] = []
    for i in range(len(vals)):
        out.append(sum(vals[i - n + 1:i + 1]) / n if i >= n - 1 else None)
    return out


def rsi(vals: list[float], n: int = 14) -> list[float | None]:
    """Wilder's RSI."""
    if len(vals) <= n:
        return [None] * len(vals)
    gains = [max(vals[i] - vals[i - 1], 0) for i in range(1, len(vals))]
    losses = [max(vals[i - 1] - vals[i], 0) for i in range(1, len(vals))]
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    out: list[float | None] = [None] * n
    out.append(100.0 if al == 0 else 100 - 100 / (1 + ag / al))
    for i in range(n, len(gains)):
        ag, al = (ag * (n - 1) + gains[i]) / n, (al * (n - 1) + losses[i]) / n
        out.append(100.0 if al == 0 else 100 - 100 / (1 + ag / al))
    return out


def volatility(vals: list[float]) -> float | None:
    """Annualised standard deviation of daily returns, in percent (252 trading days)."""
    r = [math.log(vals[i] / vals[i - 1]) for i in range(1, len(vals)) if vals[i - 1] > 0 and vals[i] > 0]
    if len(r) < 5:
        return None
    m = sum(r) / len(r)
    return round(math.sqrt(sum((x - m) ** 2 for x in r) / (len(r) - 1)) * math.sqrt(252) * 100, 2)


def max_drawdown(vals: list[float]) -> float | None:
    if len(vals) < 2:
        return None
    peak, dd = vals[0], 0.0
    for v in vals:
        peak = max(peak, v)
        dd = min(dd, (v / peak - 1) * 100 if peak else 0)
    return round(dd, 2)


def analysis(symbol: str, kind: str | None = None, days: int = 120) -> dict:
    """Real daily closes plus SMA20/50, RSI14, volatility, range and trend. Raises TradingError if there is no real history."""
    h = trading.history(symbol, kind, days)
    pts = h["points"]
    closes = [p["close"] for p in pts]
    if len(closes) < 20:
        raise trading.TradingError(f"Only {len(closes)} real data points for {symbol}; not enough to analyse.")
    s20, s50, r = sma(closes, 20), sma(closes, 50), rsi(closes, 14)
    last = closes[-1]
    trend = "no trend data"
    if s50[-1] is not None:
        trend = "uptrend" if last > s50[-1] and (s20[-1] or 0) > s50[-1] else "downtrend" if last < s50[-1] and (s20[-1] or 1e18) < s50[-1] else "sideways"
    ret = lambda n: round((last / closes[-n - 1] - 1) * 100, 2) if len(closes) > n else None
    return {"symbol": h["symbol"], "source": h["source"], "points": len(closes), "t": [p["t"] for p in pts], "close": closes, "sma20": s20, "sma50": s50, "rsi": r,
            "last": last, "rsi14": round(r[-1], 1) if r[-1] is not None else None, "volatility_pct": volatility(closes), "trend": trend,
            "high_30d": max(closes[-30:]), "low_30d": min(closes[-30:]), "return_1m_pct": ret(21), "return_3m_pct": ret(63),
            "stale": h.get("stale_seconds")}


def _signals_for(symbol: str) -> list[dict]:
    a = analysis(symbol, None, 120)
    out, c, s20, s50, r = [], a["close"], a["sma20"], a["sma50"], a["rsi"]
    base = {"symbol": symbol, "class": asset_class(symbol), "as_of": a["t"][-1]}
    if r[-1] is not None and r[-1] < 30:
        out.append({**base, "type": "RSI oversold", "direction": "bullish", "detail": f"RSI(14) is {r[-1]:.0f} – below 30 can mean the selloff is stretched."})
    if r[-1] is not None and r[-1] > 70:
        out.append({**base, "type": "RSI overbought", "direction": "bearish", "detail": f"RSI(14) is {r[-1]:.0f} – above 70 can mean the rally is stretched."})
    for i in range(len(c) - 1, max(len(c) - 4, 51), -1):                      # a cross within the last 3 sessions
        if None in (s20[i], s50[i], s20[i - 1], s50[i - 1]):
            continue
        if s20[i - 1] <= s50[i - 1] and s20[i] > s50[i]:
            out.append({**base, "type": "Golden cross", "direction": "bullish", "detail": "20-day average crossed above the 50-day average in the last 3 sessions."}); break
        if s20[i - 1] >= s50[i - 1] and s20[i] < s50[i]:
            out.append({**base, "type": "Death cross", "direction": "bearish", "detail": "20-day average crossed below the 50-day average in the last 3 sessions."}); break
    if len(c) > 21 and c[-1] > max(c[-21:-1]):
        out.append({**base, "type": "20-day breakout", "direction": "bullish", "detail": "Latest close is above the highest close of the previous 20 sessions."})
    if len(c) > 21 and c[-1] < min(c[-21:-1]):
        out.append({**base, "type": "20-day breakdown", "direction": "bearish", "detail": "Latest close is below the lowest close of the previous 20 sessions."})
    return out


def signals(fresh: bool = False) -> tuple[list[dict], list[dict]]:
    """(signals, problems). Cached 10 minutes. Symbols whose history cannot be fetched are reported, never skipped silently."""
    global _sig
    if not fresh and _sig and time.time() - _sig[0] < SIGNAL_TTL:
        return _sig[1]["signals"], _sig[1]["problems"]
    sigs, problems = [], []
    for s in SIGNAL_SYMBOLS:
        try:
            sigs += _signals_for(s)
        except Exception as exc:
            problems.append({"symbol": s, "reason": str(exc)[:160]})
    _sig = (time.time(), {"signals": sigs, "problems": problems})
    return sigs, problems


# ------------------------------------------------------------------ quotes per asset class
def _yahoo_entry(sym: str, name: str) -> dict:
    try:
        q = info.stock_price(sym)
        return {"symbol": sym, "name": name, "price": q["price"], "change_pct": q.get("change_pct"), "volume": q.get("volume"), "currency": q.get("currency"),
                "source": q["source"], "stale_seconds": q.get("stale_seconds")}
    except Exception as exc:
        return {"symbol": sym, "name": name, "price": None, "error": f"{type(exc).__name__}: {str(exc)[:120]}"}


BINANCE = {"BTC": "BTCUSDT", "ETH": "ETHUSDT", "SOL": "SOLUSDT", "XRP": "XRPUSDT", "DOGE": "DOGEUSDT", "ADA": "ADAUSDT"}
FOREX_PAIRS = {"EURUSD=X": ("EUR", "USD"), "GBPUSD=X": ("GBP", "USD"), "AUDUSD=X": ("AUD", "USD"), "USDJPY=X": ("USD", "JPY"), "USDCAD=X": ("USD", "CAD"), "USDCHF=X": ("USD", "CHF")}
METALS = {"GC=F": "XAU", "SI=F": "XAG", "HG=F": "HG"}


def _err(sym, name, exc) -> dict:
    return {"symbol": sym, "name": name, "price": None, "error": f"{type(exc).__name__}: {str(exc)[:140]}"}


def _binance(uni) -> dict[str, dict]:
    """Binance public 24 h tickers (no key). Used only when CoinGecko cannot answer."""
    import json as _json
    r = httpx.get("https://api.binance.com/api/v3/ticker/24hr", params={"symbols": _json.dumps([BINANCE[s] for s, _ in uni], separators=(",", ":"))}, timeout=10)
    r.raise_for_status()
    by = {d["symbol"]: d for d in r.json()}
    out = {}
    for s, n in uni:
        d = by.get(BINANCE[s])
        if d:
            out[s] = {"symbol": s, "name": n, "price": float(d["lastPrice"]), "change_pct": round(float(d["priceChangePercent"]), 2), "volume": float(d["quoteVolume"]),
                      "currency": "USD", "source": "binance.com (USDT pairs)", "stale_seconds": None}
    return out


def _frankfurter(uni) -> dict[str, dict]:
    """ECB reference rates via frankfurter.dev (no key). Published once per business day, so these are DELAYED and are labelled so."""
    start = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 12 * 86400))
    bases: dict[str, list[str]] = {}
    for sym, _ in uni:
        b, q = FOREX_PAIRS[sym]
        bases.setdefault(b, []).append(q)
    out = {}
    for base, quotes_ in bases.items():
        r = httpx.get(f"https://api.frankfurter.dev/v1/{start}..", params={"base": base, "symbols": ",".join(quotes_)}, timeout=10)
        r.raise_for_status()
        days = sorted(r.json()["rates"].items())
        for sym, name in uni:
            b, q = FOREX_PAIRS[sym]
            if b != base or len(days) < 2:
                continue
            last, prev = days[-1][1][q], days[-2][1][q]
            out[sym] = {"symbol": sym, "name": name, "price": last, "change_pct": round((last / prev - 1) * 100, 3), "volume": None, "currency": q,
                        "source": "frankfurter.dev (ECB reference rate)", "stale_seconds": None, "delayed": True,
                        "note": f"ECB daily reference rate for {days[-1][0]} – updated once per business day, not live"}
    return out


def _metals(uni) -> dict[str, dict]:
    """gold-api.com spot prices for gold, silver and copper (no key). No daily change is available from this source."""
    out = {}
    for sym, name in uni:
        code = METALS.get(sym)
        if not code:
            continue
        r = httpx.get(f"https://api.gold-api.com/price/{code}", timeout=8)
        r.raise_for_status()
        d = r.json()
        out[sym] = {"symbol": sym, "name": name, "price": float(d["price"]), "change_pct": None, "volume": None, "currency": d.get("currency", "USD"),
                    "source": "gold-api.com (spot)", "stale_seconds": None, "note": "spot price; this source gives no daily change"}
    return out


def quotes(cls: str) -> list[dict]:
    """Quotes for one asset class: the primary provider first, then keyless secondary sources (each labelled with its own source and any delay)."""
    uni = UNIVERSE[cls]
    if cls == "crypto":
        try:
            got = info.crypto_prices([s for s, _ in uni])
            return [({"symbol": s, "name": n, "price": got[s]["price"], "change_pct": got[s]["change_pct"], "volume": got[s].get("volume"), "currency": "USD",
                      "source": got[s]["source"], "stale_seconds": got[s].get("stale_seconds")} if s in got else {"symbol": s, "name": n, "price": None, "error": "not returned by CoinGecko"})
                    for s, n in uni]
        except Exception as exc:
            try:
                alt = _binance(uni)
                return [alt.get(s) or _err(s, n, exc) for s, n in uni]
            except Exception as exc2:
                return [_err(s, n, RuntimeError(f"CoinGecko: {str(exc)[:70]}; Binance: {str(exc2)[:70]}")) for s, n in uni]
    with ThreadPoolExecutor(max_workers=3) as ex:
        res = list(ex.map(lambda sn: _yahoo_entry(*sn), uni))
    failed = [i for i, q in enumerate(res) if q.get("price") is None]
    if not failed:
        return res
    try:
        if cls == "stocks" and config.get("finnhub_api_key"):
            for i in failed:
                try:
                    fq = info.finnhub_quote(uni[i][0])
                    res[i] = {"symbol": uni[i][0], "name": uni[i][1], "price": fq["price"], "change_pct": fq["change_pct"], "volume": None, "currency": "USD", "source": fq["source"], "stale_seconds": None}
                except Exception as exc:
                    res[i]["error"] = f"{res[i].get('error', '')}; Finnhub: {str(exc)[:60]}"
        elif cls == "forex":
            alt = _frankfurter(uni)
            res = [alt.get(s) or res[i] for i, (s, _) in enumerate(uni)]
        elif cls == "commodities":
            alt = _metals(uni)
            res = [alt.get(s) or res[i] for i, (s, _) in enumerate(uni)]
    except Exception as exc:
        for i in failed:
            if res[i].get("price") is None:
                res[i]["error"] = f"{res[i].get('error', '')}; fallback source: {type(exc).__name__}: {str(exc)[:60]}"
    return res


def sentiment(by_class: dict[str, list[dict]]) -> dict:
    """Breadth of the tracked assets today (share moving up) – a transparent measure, plus the crypto Fear & Greed index if reachable."""
    ch = [q["change_pct"] for qs in by_class.values() for q in qs if q.get("price") is not None and q.get("change_pct") is not None]
    out: dict = {"tracked": len(ch)}
    if ch:
        up = sum(1 for x in ch if x > 0)
        score = round(100 * (2 * up / len(ch) - 1))
        out.update(breadth_up=up, breadth_pct=round(100 * up / len(ch)), avg_change_pct=round(sum(ch) / len(ch), 2), score=score,
                   label="bullish" if score >= 25 else "bearish" if score <= -25 else "mixed", method="share of tracked assets up today (−100…+100)")
    else:
        out.update(score=None, label="unavailable", reason="no real quotes could be fetched")
    try:
        r = httpx.get("https://api.alternative.me/fng/", params={"limit": 1}, timeout=8)
        r.raise_for_status()
        d = r.json()["data"][0]
        out["fear_greed"] = {"value": int(d["value"]), "label": d["value_classification"], "source": "alternative.me (crypto market only)"}
    except Exception as exc:
        out["fear_greed"] = {"value": None, "reason": f"unavailable: {type(exc).__name__}"}
    return out


def news(limit: int = 8) -> tuple[list[dict], str | None]:
    try:
        items = info.headlines(limit=limit)
    except Exception as exc:
        return [], f"{type(exc).__name__}: {exc}"
    good = [i for i in items if not str(i.get("title", "")).startswith("(feed error")]
    errs = [i["title"] for i in items if str(i.get("title", "")).startswith("(feed error")]
    return good[:limit], (errs[0] if errs and not good else None)


# ------------------------------------------------------------------ portfolio + risk (paper account; broker data stays in its own tab)
def risk(pf: dict | None = None) -> dict:
    pf = pf or trading.paper_portfolio(refresh=False)
    eq = [e["equity"] for e in trading.paper_equity_curve()] or [pf["equity"]]
    w = [p["allocation_pct"] / 100 for p in pf["positions"]]
    by_cls: dict[str, float] = {}
    for p in pf["positions"]:
        by_cls[asset_class(p["symbol"])] = by_cls.get(asset_class(p["symbol"]), 0) + p["allocation_pct"]
    max_pos = float(kv.get("risk_max_position_pct", 30))
    rets = [eq[i] / eq[i - 1] - 1 for i in range(1, len(eq)) if eq[i - 1]]
    m = {"equity": pf["equity"], "cash_pct": round(100 - pf["risk"]["invested_pct"], 1), "invested_pct": round(pf["risk"]["invested_pct"], 1),
         "largest_position": pf["risk"]["largest_position"], "largest_position_pct": round(pf["risk"]["largest_position_pct"], 1),
         "concentration_hhi": round(sum(x * x for x in w) * 10000) if w else 0, "exposure_by_class": {k: round(v, 1) for k, v in by_cls.items()},
         "max_drawdown_pct": max_drawdown(eq), "equity_points": len(eq), "stale_prices": pf["any_stale_prices"],
         "equity_volatility_pct": round(math.sqrt(sum((r - sum(rets) / len(rets)) ** 2 for r in rets) / max(len(rets) - 1, 1)) * 100, 2) if len(rets) > 2 else None}
    warn = []
    if pf["risk"]["largest_position_pct"] > max_pos:
        warn.append(f"{pf['risk']['largest_position']} is {pf['risk']['largest_position_pct']:.0f}% of the portfolio (your limit is {max_pos:.0f}%).")
    if pf["positions"] and m["cash_pct"] < 10:
        warn.append(f"Only {m['cash_pct']:.0f}% of the portfolio is cash.")
    if m["max_drawdown_pct"] is not None and m["max_drawdown_pct"] < -10:
        warn.append(f"The paper account has fallen {abs(m['max_drawdown_pct']):.1f}% from its peak.")
    if pf["any_stale_prices"]:
        warn.append("Some positions could not be priced right now; values use cost.")
    level = "high" if len(warn) >= 2 or (m["max_drawdown_pct"] or 0) < -20 else "elevated" if warn else "normal"
    return {**m, "limit_position_pct": max_pos, "warnings": warn, "level": level}


# ------------------------------------------------------------------ the city snapshot
def snapshot(fresh: bool = False) -> dict:
    """Everything the 3D city shows, from real sources, with unavailable/stale sections labelled. Cached 45 s."""
    global _snap
    with _lock:
        if not fresh and _snap and time.time() - _snap[0] < SNAP_TTL:
            return _snap[1]
        unavailable: list[dict] = []
        by_class: dict[str, list[dict]] = {}
        with ThreadPoolExecutor(max_workers=4) as ex:
            futs = {c: ex.submit(quotes, c) for c in UNIVERSE}
            for c, f in futs.items():
                by_class[c] = f.result()
        for c, qs in by_class.items():
            bad = [q for q in qs if q.get("price") is None]
            if len(bad) == len(qs):
                unavailable.append({"section": c, "reason": (bad[0].get("error") or "no data")[:140]})
            elif bad:
                unavailable.append({"section": f"{c} (partial)", "reason": f"{len(bad)} of {len(qs)} symbols unavailable"})
            late = [q for q in qs if q.get("delayed")]
            if late:
                unavailable.append({"section": f"{c} (delayed)", "reason": late[0]["note"]})
            stale = [q for q in qs if q.get("stale_seconds")]
            if stale:
                unavailable.append({"section": f"{c} (delayed)", "reason": f"{len(stale)} quote(s) are {max(q['stale_seconds'] for q in stale)} s old – provider unavailable, showing last real values"})
        until = info.yahoo_blocked_until()
        if until:
            unavailable.append({"section": "Yahoo Finance (stocks, commodities, live forex)", "reason": f"rate-limited; JARVIS is not asking again until {time.strftime('%H:%M', time.localtime(until))}. Add a free Finnhub key for stocks."})
        pf = trading.paper_portfolio(refresh=False)
        sent = sentiment(by_class)
        headlines, nerr = news()
        if nerr:
            unavailable.append({"section": "news", "reason": nerr[:140]})
        if sent["fear_greed"].get("value") is None:
            unavailable.append({"section": "fear & greed", "reason": sent["fear_greed"]["reason"]})
        movers = sorted([{**q, "class": c} for c, qs in by_class.items() for q in qs if q.get("change_pct") is not None and q.get("price") is not None],
                        key=lambda q: abs(q["change_pct"]), reverse=True)[:6]
        vol = {c: sum(q["volume"] for q in qs if q.get("volume")) or None for c, qs in by_class.items()}
        data = {"ts": time.time(), "classes": by_class, "movers": movers, "volume": vol, "sentiment": sent, "news": headlines,
                "portfolio": {"equity": pf["equity"], "cash": pf["cash"], "pnl": pf["total_pnl"], "return_pct": pf["total_return_pct"], "positions": len(pf["positions"]),
                              "realised": pf["realised_pnl"], "unrealised": pf["unrealised_pnl"], "virtual": True},
                "risk": risk(pf), "unavailable": unavailable}
        data["brief"] = brief(data)
        _snap = (time.time(), data)
        return data


def brief(snap: dict | None = None) -> str:
    """Plain-English market update built only from the snapshot's real numbers (no AI involved)."""
    s = snap or snapshot()
    parts = []
    if s["movers"]:
        parts.append("Biggest moves: " + ", ".join(f"{m['name']} {m['change_pct']:+.1f}%" for m in s["movers"][:3]) + ".")
    se = s["sentiment"]
    if se.get("score") is not None:
        parts.append(f"Breadth is {se['label']} – {se['breadth_up']} of {se['tracked']} tracked assets are up.")
    fg = se.get("fear_greed", {})
    if fg.get("value") is not None:
        parts.append(f"Crypto Fear & Greed: {fg['value']} ({fg['label']}).")
    p = s["portfolio"]
    parts.append(f"Your paper portfolio is {p['equity']:,.0f} ({p['return_pct']:+.2f}% overall, {p['positions']} position(s)).")
    if s["risk"]["warnings"]:
        parts.append("Risk: " + s["risk"]["warnings"][0])
    if s["unavailable"]:
        parts.append(f"Note: {len(s['unavailable'])} data section(s) are unavailable or delayed.")
    return " ".join(parts) or "No market data is available right now."


def ask(question: str) -> dict:
    """The avatar: answers from the real snapshot. If an AI provider is configured it explains in natural language using ONLY that data;
    otherwise it replies from the data directly and says no AI model was used."""
    q = (question or "").strip()[:500]
    if not q:
        raise trading.TradingError("Ask a question.")
    s = snapshot()
    sigs, _ = signals()
    ctx = {"movers": [(m["name"], m["change_pct"], m["class"]) for m in s["movers"]], "sentiment": {k: v for k, v in s["sentiment"].items() if k != "method"},
           "portfolio": s["portfolio"], "risk_warnings": s["risk"]["warnings"], "signals": [(x["symbol"], x["type"], x["direction"]) for x in sigs][:8],
           "unavailable": [u["section"] for u in s["unavailable"]]}
    try:
        from core.intelligence import engine, providers
        pid, m = providers.agent_selection("market")
        providers.get(pid).require()
        if not m:
            raise providers.ProviderError("no model", "model")
        text = engine.complete(f"QUESTION: {q}\n\nREAL DATA (JSON):\n{ctx}", "market_avatar", system=(
            "You are JARVIS, speaking as a trading-city guide. Answer ONLY from the real data provided. If the data does not contain the answer, say so. "
            "Never invent prices, news or numbers. Signals are technical observations, not financial advice – say so when you mention one. Be concise (under 120 words)."), max_tokens=500)
        return {"answer": text, "source": "ai", "model": f"{pid}:{m}", "data_ts": s["ts"]}
    except Exception as exc:
        kind = getattr(exc, "kind", None)
        note = "No AI model is configured (Settings → AI Providers), so this is a direct summary of the data." if kind in ("not_configured", "model") else f"The AI model could not answer ({str(exc)[:80]}), so this is a direct summary of the data."
        extra = (" Signals: " + "; ".join(f"{x['symbol']} {x['type']} ({x['direction']})" for x in sigs[:4]) + ". Signals are technical observations, not financial advice.") if sigs else ""
        return {"answer": brief(s) + extra, "source": "data", "note": note, "data_ts": s["ts"]}
