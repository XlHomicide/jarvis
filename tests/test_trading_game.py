"""Trading game layer: everything derives from real paper-order history; separate from broker data."""
import pytest

from core import trading, trading_game as g


@pytest.fixture
def px(monkeypatch):
    prices = {"AAPL": 100.0, "MSFT": 200.0, "BTC": 50000.0, "TSLA": 50.0, "NVDA": 400.0, "AMD": 80.0}
    monkeypatch.setattr(trading, "quote", lambda s, k=None: {"symbol": s.upper(), "kind": "crypto" if s.upper() == "BTC" else "stock", "price": prices[s.upper()], "source": "test", "ts": 0, "stale_seconds": None})
    trading.paper_reset(100_000); g._schema()
    g.db.execute("DELETE FROM game_achievements"); g.db.execute("DELETE FROM game_challenges"); g.db.execute("DELETE FROM paper_runs")
    return prices


def test_level_curve():
    assert [g.level_for(x) for x in (0, 99, 100, 299, 300, 600)] == [1, 1, 2, 2, 3, 4]
    assert g.xp_for_level(2) == 100 and g.xp_for_level(3) == 300


def test_fresh_account_is_level_one_with_no_unlocks(px):
    p = g.profile()
    assert p["level"] == 1 and p["xp"] == 0 and p["achievements_unlocked"] == 0 and p["virtual"] is True and p["balance"] == 100_000


def test_xp_and_achievements_come_from_real_trades(px):
    trading.paper_order("AAPL", "buy", 10)
    p = g.profile()
    done = sum(c["done"] for c in p["challenges"])                                           # a first trade can also finish a daily challenge
    assert p["stats"]["trades"] == 1 and p["xp"] == g.XP_TRADE + g.XP_ACHIEVEMENT + g.XP_CHALLENGE * done
    assert next(a for a in p["achievements"] if a["id"] == "first_trade")["unlocked"]
    px["AAPL"] = 110.0
    trading.paper_order("AAPL", "sell", 10)                                                  # +100 realised
    p2 = g.profile()
    assert next(a for a in p2["achievements"] if a["id"] == "first_profit")["unlocked"] and p2["win_rate"] == 100
    assert p2["xp"] > p["xp"]


def test_diversified_and_crypto_achievements(px):
    for s in ("AAPL", "MSFT", "TSLA", "NVDA", "AMD"):
        trading.paper_order(s, "buy", 1)
    trading.paper_order("BTC", "buy", 0.1)
    ids = {a["id"] for a in g.profile()["achievements"] if a["unlocked"]}
    assert {"diversified", "crypto", "first_trade"} <= ids


def test_diff_reports_what_a_trade_earned(px):
    before = g.profile()
    trading.paper_order("AAPL", "buy", 1)
    d = g.diff(before, g.profile())
    assert d["xp_gained"] >= g.XP_TRADE and "First Steps" in d["new_achievements"]


def test_daily_challenges_are_deterministic_and_track_real_activity(px):
    a = [c[0] for c in g.todays_challenges()]
    assert a == [c[0] for c in g.todays_challenges()] and len(set(a)) == 3
    for _ in range(3):
        trading.paper_order("AAPL", "buy", 1)
    ch = {c["id"]: c for c in g.profile()["challenges"]}
    if "three_trades" in ch:
        assert ch["three_trades"]["progress"] == 3 and ch["three_trades"]["done"]


def test_leaderboard_archives_runs_on_reset(px):
    trading.paper_order("AAPL", "buy", 10)
    g.set_player_name("Alice")
    assert g.archive_run()["run_id"]
    trading.paper_reset(100_000); g._schema()
    board = g.leaderboard()
    assert any(r["player"] == "Alice" and not r["current"] for r in board) and any(r["current"] for r in board)
    assert [r["rank"] for r in board] == list(range(1, len(board) + 1))
    g.set_player_name("Player 1")


def test_untouched_account_is_not_archived(px):
    assert g.archive_run() is None


def test_game_never_reads_broker_data():
    import inspect
    src = inspect.getsource(g)
    assert "broker_status" not in src and "real_overview" not in src and "Alpaca" not in src


def test_ai_paper_trade_tool_returns_game_progress(px):
    from agents import trading_agent
    r = trading_agent.paper_trade({"symbol": "AAPL", "side": "buy", "qty": 1})
    assert r["virtual"] is True and "xp_gained" in r["game"]


def test_tickers_never_invent_prices(monkeypatch):
    def boom(s, k=None):
        raise trading.TradingError("No real market quote for X")
    monkeypatch.setattr(trading, "quote", boom)
    out = g.tickers()
    assert out and all(t["price"] is None and t["error"] for t in out)
