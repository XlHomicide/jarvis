"""Real-world information sources (no fabricated data).

* Weather – Open-Meteo (free, no key)
* News / tech news – RSS feeds (configurable)
* Market prices – CoinGecko (crypto) and Stooq (stocks/indices/FX), both keyless
* Email – IMAP (read-only summaries); sending requires approval and SMTP config
"""
from __future__ import annotations

import csv
import email
import email.header
import imaplib
import io
import time

import feedparser
import httpx

from backend.services import kv
from core import config
from database.db import db

UA = {"User-Agent": "JARVIS-personal-assistant/1.0"}
WMO = {0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "freezing fog",
       51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
       66: "freezing rain", 67: "heavy freezing rain", 71: "light snow", 73: "snow", 75: "heavy snow",
       77: "snow grains", 80: "rain showers", 81: "heavy showers", 82: "violent showers", 85: "snow showers",
       86: "heavy snow showers", 95: "thunderstorm", 96: "thunderstorm with hail", 99: "severe thunderstorm"}


def geocode(place: str) -> dict:
    r = httpx.get("https://geocoding-api.open-meteo.com/v1/search", params={"name": place, "count": 1}, timeout=15)
    r.raise_for_status()
    res = (r.json().get("results") or [])
    if not res:
        raise ValueError(f"Location '{place}' not found")
    g = res[0]
    return {"name": f"{g['name']}, {g.get('country', '')}", "latitude": g["latitude"], "longitude": g["longitude"]}


def weather(place: str | None = None) -> dict:
    if place:
        loc = geocode(place)
    else:
        loc = {"name": kv.get("location_name"), "latitude": kv.get("latitude"), "longitude": kv.get("longitude")}
    r = httpx.get("https://api.open-meteo.com/v1/forecast", timeout=15, params={
        "latitude": loc["latitude"], "longitude": loc["longitude"], "timezone": "auto",
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset",
        "forecast_days": 3})
    r.raise_for_status()
    d = r.json()
    cur = d["current"]
    daily = d["daily"]
    return {
        "location": loc["name"],
        "now": {"temp_c": cur["temperature_2m"], "feels_like_c": cur["apparent_temperature"],
                "humidity": cur["relative_humidity_2m"], "wind_kmh": cur["wind_speed_10m"],
                "conditions": WMO.get(cur["weather_code"], str(cur["weather_code"]))},
        "forecast": [{"date": daily["time"][i], "min_c": daily["temperature_2m_min"][i],
                      "max_c": daily["temperature_2m_max"][i], "rain_chance": daily["precipitation_probability_max"][i],
                      "conditions": WMO.get(daily["weather_code"][i], "")} for i in range(len(daily["time"]))],
        "source": "open-meteo.com",
    }


def headlines(feeds: list[str] | None = None, limit: int = 8) -> list[dict]:
    feeds = feeds or kv.get("news_feeds")
    items = []
    for url in feeds:
        try:
            r = httpx.get(url, timeout=15, headers=UA, follow_redirects=True)
            f = feedparser.parse(r.content)
            src = f.feed.get("title", url)
            for e in f.entries[:limit]:
                items.append({"title": e.get("title", ""), "link": e.get("link", ""), "source": src,
                              "published": e.get("published", "")})
        except Exception as exc:
            items.append({"title": f"(feed error: {exc})", "link": url, "source": url})
    return items[: limit * max(1, len(feeds))]


# ---------------------------------------------------------------- markets (read-only)
CRYPTO_IDS = {"BTC": "bitcoin", "ETH": "ethereum", "SOL": "solana", "XRP": "ripple", "DOGE": "dogecoin",
              "ADA": "cardano", "BNB": "binancecoin", "LTC": "litecoin", "DOT": "polkadot", "AVAX": "avalanche-2"}


def crypto_price(symbol: str) -> dict:
    cid = CRYPTO_IDS.get(symbol.upper(), symbol.lower())
    r = httpx.get("https://api.coingecko.com/api/v3/simple/price", headers=UA, timeout=15,
                  params={"ids": cid, "vs_currencies": "usd,gbp", "include_24hr_change": "true"})
    r.raise_for_status()
    d = r.json().get(cid)
    if not d:
        raise ValueError(f"Unknown crypto asset '{symbol}'")
    return {"symbol": symbol.upper(), "kind": "crypto", "price_usd": d["usd"], "price_gbp": d.get("gbp"),
            "change_24h_pct": round(d.get("usd_24h_change") or 0, 2), "source": "coingecko.com", "ts": time.time()}


def stock_price(symbol: str) -> dict:
    s = symbol.lower()
    if "." not in s and not s.startswith("^"):
        s += ".us"
    r = httpx.get("https://stooq.com/q/l/", params={"s": s, "f": "sd2t2ohlcv", "h": "", "e": "csv"},
                  headers=UA, timeout=15)
    r.raise_for_status()
    row = next(csv.DictReader(io.StringIO(r.text)))
    if row.get("Close") in (None, "N/D"):
        raise ValueError(f"No quote for '{symbol}'")
    o, c = float(row["Open"]), float(row["Close"])
    return {"symbol": symbol.upper(), "kind": "stock", "price": c, "open": o, "high": float(row["High"]),
            "low": float(row["Low"]), "change_pct": round((c - o) / o * 100, 2) if o else None,
            "date": row["Date"], "time": row["Time"], "source": "stooq.com", "ts": time.time()}


def price(symbol: str, kind: str | None = None) -> dict:
    if kind == "crypto" or (kind is None and symbol.upper() in CRYPTO_IDS):
        return crypto_price(symbol)
    return stock_price(symbol)


def watchlist() -> list[dict]:
    return db.query("SELECT * FROM watchlist ORDER BY symbol")


def watch(symbol: str, kind: str = "stock", alert_above: float | None = None, alert_below: float | None = None) -> dict:
    db.execute("INSERT INTO watchlist(symbol, kind, alert_above, alert_below) VALUES(?,?,?,?) "
               "ON CONFLICT(symbol) DO UPDATE SET kind=excluded.kind, alert_above=excluded.alert_above, "
               "alert_below=excluded.alert_below", (symbol.upper(), kind, alert_above, alert_below))
    return db.one("SELECT * FROM watchlist WHERE symbol=?", (symbol.upper(),))


def unwatch(symbol: str) -> bool:
    return bool(db.execute("DELETE FROM watchlist WHERE symbol=?", (symbol.upper(),)))


def check_watchlist() -> list[dict]:
    from backend.services.notifications import notify
    out = []
    for w in watchlist():
        try:
            p = price(w["symbol"], w["kind"])
        except Exception as exc:
            out.append({"symbol": w["symbol"], "error": str(exc)})
            continue
        value = p.get("price") or p.get("price_usd")
        db.execute("UPDATE watchlist SET last_price=?, last_checked=? WHERE id=?", (value, time.time(), w["id"]))
        if w["alert_above"] is not None and value >= w["alert_above"]:
            notify(f"{w['symbol']} above {w['alert_above']}", f"Now {value}", level="warning", category="market")
        if w["alert_below"] is not None and value <= w["alert_below"]:
            notify(f"{w['symbol']} below {w['alert_below']}", f"Now {value}", level="warning", category="market")
        out.append(p)
    return out


# ---------------------------------------------------------------- email (read-only)
def _decode(h: str | None) -> str:
    if not h:
        return ""
    return "".join(p.decode(enc or "utf-8", "replace") if isinstance(p, bytes) else p
                   for p, enc in email.header.decode_header(h))


def unread_emails(limit: int = 15) -> list[dict]:
    host, user, pw = config.get("imap_host"), config.get("imap_user"), config.get("imap_password")
    if not (host and user and pw):
        raise RuntimeError("Email is not configured (Settings → API keys → IMAP).")
    with imaplib.IMAP4_SSL(host, timeout=30) as m:
        m.login(user, pw)
        m.select("INBOX", readonly=True)
        typ, data = m.search(None, "UNSEEN")
        ids = data[0].split()[-limit:]
        out = []
        for i in reversed(ids):
            typ, msg_data = m.fetch(i, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)] BODY.PEEK[TEXT]<0.600>)")
            hdr = email.message_from_bytes(msg_data[0][1])
            snippet = msg_data[1][1].decode("utf-8", "replace") if len(msg_data) > 1 and isinstance(msg_data[1], tuple) else ""
            out.append({"from": _decode(hdr["From"]), "subject": _decode(hdr["Subject"]), "date": hdr["Date"],
                        "snippet": " ".join(snippet.split())[:300]})
        return out
