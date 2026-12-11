"""Trading City market intelligence: indicator maths, real-data labelling, signals, risk, avatar."""
import math
import time

import pytest
from fastapi.testclient import TestClient

from backend.api.app import app
from backend.integrations import info
from core import market, trading
from core.config import settings

H = {"Authorization": f"Bearer {settings.desktop_token}"}


# ------------------------------------------------------------------ indicator maths against known values
def test_sma():
    assert market.sma([1, 2, 3, 4, 5], 3) == [None, None, 2.0, 3.0, 4.0]


def test_rsi_known_series():
    # Wilder's classic textbook series (Cutler/Wilder example): first RSI(14) ≈ 70.46
    closes = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28]
    r = market.rsi(closes, 14)
    assert r[13] is None and r[14] == pytest.approx(70.46, abs=0.1)
    assert market.rsi([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16], 14)[-1] == 100.0          # only gains
    assert market.rsi([16 - i for i in range(16)], 14)[-1] == pytest.approx(0.0)                         # only losses


def test_volatility_and_drawdown():
    flat = [100.0] * 30
    assert market.volatility(flat) == 0.0
    v = market.volatility([100, 101, 99, 102, 98, 103, 97, 104])
    assert v and v > 20
    assert market.max_drawdown([100, 120, 90, 110]) == -25.0
    assert market.max_drawdown([100, 101, 102]) == 0.0
    assert market.volatility([1, 2]) is None


def _hist(closes):
    return {"symbol": "TST", "source": "test", "points": [{"t": 1_700_000_000 + i * 86400, "close": c} for i, c in enumerate(closes)]}


def test_analysis_and_signals_from_real_history(monkeypatch):
    up = [100 + i * 0.5 for i in range(80)]
    monkeypatch.setattr(trading, "history", lambda s, k=None, d=90: _hist(up))
    a = market.analysis("TST")
    assert a["trend"] == "uptrend" and a["rsi14"] == 100.0 and a["high_30d"] == max(up[-30:]) and len(a["close"]) == 80 and a["sma50"][-1] is not None
    sigs = market._signals_for("TST")
    kinds = {s["type"] for s in sigs}
    assert "RSI overbought" in kinds and "20-day breakout" in kinds and all(s["direction"] in ("bullish", "bearish") for s in sigs)
    down = [200 - i * 0.7 for i in range(80)]
    monkeypatch.setattr(trading, "history", lambda s, k=None, d=90: _hist(down))
    assert {"RSI oversold", "20-day breakdown"} <= {s["type"] for s in market._signals_for("TST")}


def test_golden_cross_detected(monkeypatch):
    closes = [100.0] * 65 + [110.0, 120.0]                                      # flat then a jump: the 20-day average crosses the 50-day within the last 3 sessions
    monkeypatch.setattr(trading, "history", lambda s, k=None, d=90: _hist(closes))
    assert any(s["type"] == "Golden cross" for s in market._signals_for("TST"))
    old = [100.0] * 60 + [100 + i * 3 for i in range(1, 8)]                       # the cross was 7 sessions ago: no longer reported as fresh
    monkeypatch.setattr(trading, "history", lambda s, k=None, d=90: _hist(old))
    assert not any(s["type"] == "Golden cross" for s in market._signals_for("TST"))


def test_too_little_history_is_an_error_not_a_guess(monkeypatch):
    monkeypatch.setattr(trading, "history", lambda s, k=None, d=90: _hist([1, 2, 3]))
    with pytest.raises(trading.TradingError, match="not enough"):
        market.analysis("TST")


def test_signal_problems_are_reported_not_skipped(monkeypatch):
    market._sig = None
    def boom(s, k=None, d=90):
        raise trading.TradingError("Yahoo 429")
    monkeypatch.setattr(trading, "history", boom)
    sigs, problems = market.signals(fresh=True)
    assert sigs == [] and len(problems) == len(market.SIGNAL_SYMBOLS) and "429" in problems[0]["reason"]
    market._sig = None


# ------------------------------------------------------------------ snapshot: real data, labelled gaps
def _q(sym, name, price, ch, stale=None):
    return {"symbol": sym, "name": name, "price": price, "change_pct": ch, "volume": 1000, "currency": "USD", "source": "test", "stale_seconds": stale}


@pytest.fixture
def snap(monkeypatch):
    def quotes(cls):
        if cls == "forex":
            return [{"symbol": "EURUSD=X", "name": "EUR/USD", "price": None, "error": "HTTPStatusError: 429"} for _ in range(2)]
        if cls == "commodities":
            return [_q("GC=F", "Gold", 2000, 1.2, stale=300), _q("CL=F", "Oil", 80, -2.0)]
        return [_q("AAA", "A", 10, 3.0), _q("BBB", "B", 20, -1.0)]
    monkeypatch.setattr(market, "quotes", quotes)
    monkeypatch.setattr(market, "news", lambda limit=8: ([{"title": "Real headline", "source": "x", "link": "l"}], None))
    monkeypatch.setattr(market.httpx, "get", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    market._snap = None
    trading.paper_reset(10_000)
    return market.snapshot(fresh=True)


def test_snapshot_labels_unavailable_and_delayed_data(snap):
    secs = {u["section"]: u["reason"] for u in snap["unavailable"]}
    assert "forex" in secs and "429" in secs["forex"]                                  # whole class down -> says why
    assert any("delayed" in k and "300" in v for k, v in secs.items())                 # stale quotes are flagged with their age
    assert "fear & greed" in secs and snap["sentiment"]["fear_greed"]["value"] is None
    forex = snap["classes"]["forex"]
    assert all(q["price"] is None for q in forex)                                      # no invented price


def test_snapshot_sentiment_movers_and_portfolio_are_computed_from_the_data(snap):
    se = snap["sentiment"]
    assert se["tracked"] == 6 and se["breadth_up"] == 3 and se["score"] == 0 and se["label"] == "mixed"     # forex has no prices; 3 of 6 are up
    assert se["score"] == round(100 * (2 * se["breadth_up"] / se["tracked"] - 1)) and se["label"] in ("bullish", "bearish", "mixed")
    assert snap["movers"][0]["change_pct"] == 3.0 and abs(snap["movers"][0]["change_pct"]) >= abs(snap["movers"][-1]["change_pct"])
    assert snap["portfolio"]["virtual"] is True and snap["portfolio"]["equity"] == 10_000
    assert snap["news"][0]["title"] == "Real headline"


def test_risk_flags_concentration_and_drawdown(monkeypatch):
    monkeypatch.setattr(trading, "quote", lambda s, k=None: {"symbol": s.upper(), "kind": "stock", "price": 100.0, "source": "t", "ts": 0, "stale_seconds": None})
    trading.paper_reset(10_000)
    trading.paper_order("AAPL", "buy", 80)                                              # 80% of the account in one stock
    r = market.risk()
    assert r["largest_position"] == "AAPL" and r["largest_position_pct"] == pytest.approx(80, abs=0.5) and r["level"] in ("elevated", "high")
    assert any("AAPL" in w for w in r["warnings"]) and r["exposure_by_class"].get("stocks") == pytest.approx(80, abs=0.5)
    assert r["concentration_hhi"] >= 6000


def test_avatar_answers_from_data_when_no_ai_and_says_so(snap, monkeypatch):
    market._sig = (time.time(), {"signals": [{"symbol": "BTC", "type": "RSI oversold", "direction": "bullish", "detail": "x"}], "problems": []})
    from core.intelligence import providers
    monkeypatch.setattr(providers.PROVIDERS[providers.agent_selection("market")[0]], "configured", lambda: (False, "no key"))
    out = market.ask("what is moving?")
    assert out["source"] == "data" and "No AI model is configured" in out["note"] and "BTC RSI oversold" in out["answer"] and "not financial advice" in out["answer"]
    assert "3.0%" in out["answer"]
    with pytest.raises(trading.TradingError):
        market.ask("   ")
    market._sig = None


def test_avatar_uses_ai_but_only_with_real_data_in_the_prompt(snap, monkeypatch):
    from core.intelligence import engine, providers
    seen = {}
    pid = providers.agent_selection("market")[0]
    monkeypatch.setattr(providers.PROVIDERS[pid], "configured", lambda: (True, "ok"))
    monkeypatch.setattr(providers, "agent_selection", lambda a: (pid, "some-model"))
    monkeypatch.setattr(engine, "complete", lambda prompt, purpose, system=None, max_tokens=0: seen.update(prompt=prompt, system=system) or "AI says hi")
    out = market.ask("explain the market")
    assert out["source"] == "ai" and out["answer"] == "AI says hi" and "Answer ONLY from the real data" in seen["system"] and "A" in seen["prompt"]


def test_endpoints_need_auth_and_return_the_snapshot(snap):
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        assert c.get("/api/trading/city").status_code == 401
        r = c.get("/api/trading/city", headers=H).json()
        assert set(r) >= {"classes", "movers", "sentiment", "portfolio", "risk", "unavailable", "news"}
        assert c.post("/api/trading/avatar/ask", json={"question": ""}, headers=H).status_code == 400


# ------------------------------------------------------------------ secondary sources and back-off
class _Resp:
    def __init__(self, data, status=200, headers=None):
        self._d, self.status_code, self.headers = data, status, headers or {}
    def json(self): return self._d
    def raise_for_status(self):
        if self.status_code >= 400:
            import httpx
            raise httpx.HTTPStatusError("x", request=None, response=self)


def test_yahoo_429_triggers_backoff_and_stops_hitting_the_network(monkeypatch):
    calls = []
    def get(url, **k):
        calls.append(url); return _Resp({}, 429, {"retry-after": "120"})
    monkeypatch.setattr(info.httpx, "get", get)
    info._CHART_CACHE.clear(); info._YAHOO_BLOCK_UNTIL = 0.0
    with pytest.raises(info.UpstreamBlocked, match="429"):
        info.stock_price("ZZZ")
    n = len(calls)
    for sym in ("AAA", "BBB", "CCC"):
        with pytest.raises(info.UpstreamBlocked, match="will not ask again|backing off|not ask"):
            info.stock_price(sym)
    assert len(calls) == n and info.yahoo_blocked_until() > time.time()          # no further requests while blocked
    info._YAHOO_BLOCK_UNTIL = 0.0


def test_forex_falls_back_to_ecb_rates_and_is_labelled_delayed(monkeypatch):
    monkeypatch.setattr(market, "_yahoo_entry", lambda s, n: {"symbol": s, "name": n, "price": None, "error": "UpstreamBlocked: 429"})
    def get(url, params=None, **k):
        qs = params["symbols"].split(",")
        return _Resp({"rates": {"2026-12-09": {q: 1.0 for q in qs}, "2026-12-10": {q: 1.01 for q in qs}}})
    monkeypatch.setattr(market.httpx, "get", get)
    out = market.quotes("forex")
    assert all(q["price"] for q in out) and all(q["delayed"] and "not live" in q["note"] and "ECB" in q["source"] for q in out)
    assert out[0]["change_pct"] == pytest.approx(1.0, abs=0.01)


def test_crypto_falls_back_to_binance_when_coingecko_fails(monkeypatch):
    import httpx
    monkeypatch.setattr(info, "crypto_prices", lambda s: (_ for _ in ()).throw(httpx.ConnectError("down")))
    def get(url, params=None, **k):
        syms = __import__("json").loads(params["symbols"])
        return _Resp([{"symbol": s, "lastPrice": "100.5", "priceChangePercent": "-1.25", "quoteVolume": "5000"} for s in syms])
    monkeypatch.setattr(market.httpx, "get", get)
    out = market.quotes("crypto")
    assert all(q["price"] == 100.5 and "binance" in q["source"] and q["change_pct"] == -1.25 for q in out)


def test_all_sources_down_is_reported_as_unavailable_never_filled_in(monkeypatch):
    import httpx
    monkeypatch.setattr(info, "crypto_prices", lambda s: (_ for _ in ()).throw(httpx.ConnectError("down")))
    monkeypatch.setattr(market.httpx, "get", lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectError("also down")))
    monkeypatch.setattr(market, "_yahoo_entry", lambda s, n: {"symbol": s, "name": n, "price": None, "error": "x"})
    for cls in market.UNIVERSE:
        out = market.quotes(cls)
        assert all(q["price"] is None and q["error"] for q in out), cls


def test_metals_spot_has_no_invented_daily_change(monkeypatch):
    monkeypatch.setattr(market, "_yahoo_entry", lambda s, n: {"symbol": s, "name": n, "price": None, "error": "x"})
    monkeypatch.setattr(market.httpx, "get", lambda url, **k: _Resp({"price": 2000.5, "currency": "USD"}))
    out = {q["symbol"]: q for q in market.quotes("commodities")}
    assert out["GC=F"]["price"] == 2000.5 and out["GC=F"]["change_pct"] is None and out["CL=F"]["price"] is None       # oil has no keyless source: stays unavailable


def test_optional_finnhub_key_fills_in_stocks(monkeypatch):
    monkeypatch.setattr(market, "_yahoo_entry", lambda s, n: {"symbol": s, "name": n, "price": None, "error": "429"})
    monkeypatch.setattr(market.config, "get", lambda name: "KEY" if name == "finnhub_api_key" else "")
    monkeypatch.setattr(info, "finnhub_quote", lambda s: {"price": 123.0, "change_pct": 0.5, "source": "finnhub.io"})
    out = market.quotes("stocks")
    assert all(q["price"] == 123.0 and q["source"] == "finnhub.io" for q in out)
