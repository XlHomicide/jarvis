"""Game layer for PAPER trading only. Everything (XP, level, achievements, daily challenges) is derived from the real paper-order
history in the database – it cannot be changed from the UI, and it never touches broker (real-money) data.
Leaderboard = the player's local runs (each paper-account reset archives the finished run)."""
from __future__ import annotations

import datetime as dt
import math
import random
import time

from backend.services import kv
from core import trading
from database.db import db, now

TITLES = ["Rookie", "Apprentice", "Trader", "Analyst", "Strategist", "Portfolio Master", "Market Wizard", "Legend"]
XP_TRADE, XP_PROFIT_SELL, XP_ACHIEVEMENT, XP_CHALLENGE = 10, 25, 50, 40


def xp_for_level(n: int) -> int:
    return 50 * n * (n - 1)               # L1=0, L2=100, L3=300, L4=600 …


def level_for(xp: int) -> int:
    n = 1
    while xp_for_level(n + 1) <= xp:
        n += 1
    return n


def _schema() -> None:
    trading._schema()
    db.execute("CREATE TABLE IF NOT EXISTS game_achievements (id TEXT PRIMARY KEY, unlocked_at REAL NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS game_challenges (day TEXT NOT NULL, cid TEXT NOT NULL, done_at REAL NOT NULL, PRIMARY KEY(day, cid))")
    db.execute("""CREATE TABLE IF NOT EXISTS paper_runs (id INTEGER PRIMARY KEY, player TEXT, started_at REAL, ended_at REAL, starting REAL,
        final_equity REAL, return_pct REAL, trades INTEGER, xp INTEGER, level INTEGER)""")


def player_name() -> str:
    return kv.get("game_player_name", "Player 1")


def set_player_name(name: str) -> str:
    name = (name or "").strip()[:24]
    if not name:
        raise trading.TradingError("Give the player a name (up to 24 characters).")
    kv.set("game_player_name", name)
    return name


# ------------------------------------------------------------------ stats from real orders
def _stats(pf: dict, orders: list[dict]) -> dict:
    sells = [o for o in orders if o["side"] == "sell"]
    symbols = {o["symbol"] for o in orders}
    streak = best = 0
    for o in sorted(sells, key=lambda x: x["id"]):
        streak = streak + 1 if (o["realised"] or 0) > 0 else 0
        best = max(best, streak)
    first_buy = {}
    for o in sorted(orders, key=lambda x: x["id"]):
        if o["side"] == "buy":
            first_buy.setdefault(o["symbol"], o["at"])
    held_days = max([(time.time() - first_buy[p["symbol"]]) / 86400 for p in pf["positions"] if p["symbol"] in first_buy] or [0])
    return {"trades": len(orders), "sells": len(sells), "profitable_sells": sum(1 for o in sells if (o["realised"] or 0) > 0), "symbols": len(symbols),
            "crypto_trades": sum(1 for o in orders if o["kind"] == "crypto"), "best_streak": best,
            "best_sell": max([(o["realised"] or 0) for o in sells] or [0]), "realised": pf["realised_pnl"], "return_pct": pf["total_return_pct"],
            "positions": len(pf["positions"]), "largest_pct": pf["risk"]["largest_position_pct"], "held_days": held_days, "start": pf["starting_balance"]}


ACHIEVEMENTS = [
    ("first_trade", "First Steps", "Place your first paper trade.", lambda s: s["trades"] >= 1),
    ("ten_trades", "Getting Active", "Complete 10 trades.", lambda s: s["trades"] >= 10),
    ("fifty_trades", "Floor Regular", "Complete 50 trades.", lambda s: s["trades"] >= 50),
    ("first_profit", "In the Green", "Close a trade at a profit.", lambda s: s["profitable_sells"] >= 1),
    ("streak3", "Hot Streak", "Close 3 profitable trades in a row.", lambda s: s["best_streak"] >= 3),
    ("diversified", "Diversified", "Trade 5 different assets.", lambda s: s["symbols"] >= 5),
    ("crypto", "Crypto Curious", "Trade a cryptocurrency.", lambda s: s["crypto_trades"] >= 1),
    ("big_win", "Big Win", "Close a single trade for 1% of your starting balance.", lambda s: s["best_sell"] >= s["start"] * 0.01),
    ("up_10", "Ten Percent Club", "Reach +10% total return.", lambda s: s["return_pct"] >= 10),
    ("risk_manager", "Risk Manager", "Hold 4+ positions with none over 25% of the portfolio.", lambda s: s["positions"] >= 4 and s["largest_pct"] <= 25),
    ("hodler", "Diamond Hands", "Hold a position for 7 days.", lambda s: s["held_days"] >= 7),
]

CHALLENGES = [
    ("three_trades", "Active Day", "Make 3 trades today.", 3, lambda d: d["trades_today"]),
    ("profit_close", "Take Profit", "Close a trade in profit today.", 1, lambda d: d["profit_sells_today"]),
    ("new_symbol", "Explorer", "Trade an asset you have never traded before.", 1, lambda d: d["new_symbols_today"]),
    ("crypto_today", "Crypto Day", "Make a crypto trade today.", 1, lambda d: d["crypto_today"]),
    ("hold_three", "Spread Your Bets", "Hold 3 positions at once.", 3, lambda d: d["positions"]),
    ("balanced", "Stay Balanced", "Hold 2+ positions with none over 40% of the portfolio.", 1, lambda d: 1 if d["positions"] >= 2 and d["largest_pct"] <= 40 else 0),
]


def todays_challenges() -> list[tuple]:
    day = dt.date.today().isoformat()
    rnd = random.Random(day)                    # same three for everyone on a given day
    return rnd.sample(CHALLENGES, 3)


def _day_data(orders: list[dict], pf: dict) -> dict:
    start = dt.datetime.combine(dt.date.today(), dt.time.min).timestamp()
    today = [o for o in orders if o["at"] >= start]
    before = {o["symbol"] for o in orders if o["at"] < start}
    return {"trades_today": len(today), "profit_sells_today": sum(1 for o in today if o["side"] == "sell" and (o["realised"] or 0) > 0),
            "new_symbols_today": len({o["symbol"] for o in today} - before), "crypto_today": sum(1 for o in today if o["kind"] == "crypto"),
            "positions": len(pf["positions"]), "largest_pct": pf["risk"]["largest_position_pct"]}


def profile(refresh_prices: bool = False) -> dict:
    """The player card, computed from the real order history (and stored unlock/completion timestamps for bonus XP)."""
    _schema()
    pf = trading.paper_portfolio(refresh=refresh_prices)
    orders = db.query("SELECT * FROM paper_orders ORDER BY id")
    st = _stats(pf, orders)
    unlocked = {r["id"]: r["unlocked_at"] for r in db.query("SELECT id, unlocked_at FROM game_achievements")}
    ach = []
    for aid, name, desc, test in ACHIEVEMENTS:
        ok = bool(test(st))
        if ok and aid not in unlocked:
            unlocked[aid] = now()
            db.execute("INSERT OR IGNORE INTO game_achievements(id, unlocked_at) VALUES(?,?)", (aid, unlocked[aid]))
        ach.append({"id": aid, "name": name, "description": desc, "unlocked": aid in unlocked, "unlocked_at": unlocked.get(aid)})
    day, dd = dt.date.today().isoformat(), _day_data(orders, pf)
    done_today = {r["cid"] for r in db.query("SELECT cid FROM game_challenges WHERE day=?", (day,))}
    chal = []
    for cid, name, desc, target, meter in todays_challenges():
        prog = min(target, meter(dd))
        if prog >= target and cid not in done_today:
            done_today.add(cid)
            db.execute("INSERT OR IGNORE INTO game_challenges(day, cid, done_at) VALUES(?,?,?)", (day, cid, now()))
        chal.append({"id": cid, "name": name, "description": desc, "progress": prog, "target": target, "done": cid in done_today})
    completed = db.one("SELECT COUNT(*) AS n FROM game_challenges")["n"]
    xp = (st["trades"] * XP_TRADE + st["profitable_sells"] * XP_PROFIT_SELL + int(max(0, st["realised"]) / max(1.0, st["start"] / 1000)) +
          len(unlocked) * XP_ACHIEVEMENT + completed * XP_CHALLENGE)
    lvl = level_for(xp)
    lo, hi = xp_for_level(lvl), xp_for_level(lvl + 1)
    return {"player": player_name(), "xp": xp, "level": lvl, "title": TITLES[min(len(TITLES) - 1, (lvl - 1) // 2)], "xp_in_level": xp - lo, "xp_to_next": hi - lo,
            "balance": pf["cash"], "net_worth": pf["equity"], "total_pnl": pf["total_pnl"], "return_pct": pf["total_return_pct"], "realised_pnl": pf["realised_pnl"],
            "stats": {k: st[k] for k in ("trades", "profitable_sells", "symbols", "best_streak", "positions")},
            "win_rate": (100 * st["profitable_sells"] / st["sells"]) if st["sells"] else None, "achievements": ach, "challenges": chal, "virtual": True,
            "achievements_unlocked": len(unlocked)}


def diff(before: dict, after: dict) -> dict:
    return {"xp_gained": after["xp"] - before["xp"], "level": after["level"], "level_up": after["level"] > before["level"], "title": after["title"],
            "new_achievements": [a["name"] for a in after["achievements"] if a["unlocked"] and not next(b for b in before["achievements"] if b["id"] == a["id"])["unlocked"]],
            "challenges_completed": [c["name"] for c in after["challenges"] if c["done"] and not next((b for b in before["challenges"] if b["id"] == c["id"]), {"done": False})["done"]]}


# ------------------------------------------------------------------ local leaderboard
def archive_run() -> dict | None:
    """Save the current run to the leaderboard (called before a paper-account reset). Skips an untouched account."""
    _schema()
    p = profile()
    if not p["stats"]["trades"]:
        return None
    acct = trading.paper_account()
    rid = db.insert("paper_runs", player=p["player"], started_at=acct["created_at"], ended_at=now(), starting=acct["starting_balance"], final_equity=p["net_worth"],
                    return_pct=p["return_pct"], trades=p["stats"]["trades"], xp=p["xp"], level=p["level"])
    return {"run_id": rid}


def leaderboard() -> list[dict]:
    _schema()
    p = profile()
    cur = {"player": p["player"], "current": True, "return_pct": p["return_pct"], "final_equity": p["net_worth"], "trades": p["stats"]["trades"], "level": p["level"], "xp": p["xp"], "ended_at": None}
    rows = [dict(r, current=False) for r in db.query("SELECT * FROM paper_runs ORDER BY return_pct DESC LIMIT 20")]
    allr = sorted(rows + [cur], key=lambda r: r["return_pct"], reverse=True)
    for i, r in enumerate(allr, 1):
        r["rank"] = i
    return allr


# ------------------------------------------------------------------ real market tickers (no invented prices)
DEFAULT_TICKERS = [("BTC", "crypto"), ("ETH", "crypto"), ("AAPL", "stock"), ("MSFT", "stock"), ("NVDA", "stock"), ("SPY", "stock")]


def tickers(extra: list[str] | None = None) -> list[dict]:
    syms = [(s, k) for s, k in DEFAULT_TICKERS]
    seen = {s for s, _ in syms}
    for w in db.query("SELECT symbol, kind FROM watchlist ORDER BY symbol"):
        if w["symbol"] not in seen:
            syms.append((w["symbol"], w["kind"])); seen.add(w["symbol"])
    out = []
    for s, k in syms[:14]:
        try:
            q = trading.quote(s, k)
            out.append({"symbol": q["symbol"], "kind": q["kind"], "price": q["price"], "source": q["source"], "stale_seconds": q.get("stale_seconds")})
        except trading.TradingError as exc:
            out.append({"symbol": s, "kind": k, "price": None, "error": str(exc)[:140]})
    return out
