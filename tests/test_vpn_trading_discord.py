"""VPN manager, Trading Centre (paper + broker) and Discord Bot Creator."""
import time

import pytest

from core import discord_bots as bots
from core import trading, vpn


# ============================================================ VPN
NMCLI_PROFILES = "home-wg:aaaa-1:wireguard:wg0\nwork\\:ovpn:bbbb-2:vpn:\neth0:cccc-3:802-3-ethernet:enp0s3\n"


def _fake_run(table):
    def run(argv, timeout=60):
        key = " ".join(argv)
        for k, v in table.items():
            if k in key:
                return v
        return 1, f"unexpected command: {key}"
    return run


def test_profiles_only_vpn_types(monkeypatch):
    monkeypatch.setattr(vpn, "_run", _fake_run({"connection show": (0, NMCLI_PROFILES)}))
    ps = vpn.profiles()
    assert [p["name"] for p in ps] == ["home-wg", "work:ovpn"]
    assert ps[0]["active"] and not ps[1]["active"]


def test_connect_verifies_ip_change(monkeypatch):
    monkeypatch.setattr(vpn, "_run", _fake_run({"connection show": (0, NMCLI_PROFILES), "connection up": (0, "ok"),
                                                 "connection down": (0, "ok")}))
    ips = iter(["1.1.1.1", "9.9.9.9"])
    monkeypatch.setattr(vpn, "public_ip", lambda *a, **k: next(ips))
    r = vpn.connect("work:ovpn")
    assert r["connected"] and r["protected"] and r["ip_before"] != r["ip_after"]


def test_connect_failure_reports_real_error(monkeypatch):
    monkeypatch.setattr(vpn, "_run", _fake_run({"connection show": (0, NMCLI_PROFILES),
                                                 "connection up": (4, "Error: Connection activation failed: No secrets provided")}))
    monkeypatch.setattr(vpn, "public_ip", lambda *a, **k: "1.1.1.1")
    with pytest.raises(vpn.VpnError) as e:
        vpn.connect("work:ovpn")
    assert "No secrets provided" in str(e.value)
    assert vpn.history(1)[0]["ok"] == 0


def test_status_not_protected_when_ip_unchanged(monkeypatch):
    monkeypatch.setattr(vpn, "_run", _fake_run({"connection show": (0, NMCLI_PROFILES), "device show": (0, "IP4.DNS[1]:10.0.0.1")}))
    monkeypatch.setattr(vpn, "tools", lambda: {"nmcli": {"installed": True}})
    monkeypatch.setattr(vpn, "geo", lambda ip: {})
    vpn._schema()
    vpn.db.insert("vpn_history", profile="home-wg", action="connect", ok=1, detail="", ip_before="5.5.5.5", ip_after="5.5.5.5", at=time.time())
    monkeypatch.setattr(vpn, "public_ip", lambda *a, **k: "5.5.5.5")
    st = vpn.status()
    assert st["connected"] and st["protected"] is False
    assert "did not change" in st["verification"]
    assert st["kill_switch"]["supported"] is False


def test_unknown_profile():
    with pytest.raises(vpn.VpnError):
        vpn.validate_config("junk", "x.txt")


@pytest.mark.parametrize("text", ["client\nremote a 1194\nup /tmp/evil.sh\n", "client\nremote a 1194\nscript-security 2\n"])
def test_ovpn_with_script_hooks_refused(text):
    with pytest.raises(vpn.VpnError, match="run programs"):
        vpn.validate_config(text, "x.ovpn")


def test_wireguard_postup_refused():
    wg = "[Interface]\nPrivateKey=x\nPostUp = iptables -A\n[Peer]\nPublicKey=y\n"
    with pytest.raises(vpn.VpnError, match="PostUp"):
        vpn.validate_config(wg, "wg0.conf")


def test_valid_configs_accepted():
    assert vpn.validate_config("client\nremote a 1194\n", "a.ovpn") == "openvpn"
    assert vpn.validate_config("[Interface]\nPrivateKey=x\n[Peer]\nPublicKey=y\n", "wg0.conf") == "wireguard"


# ============================================================ paper trading
@pytest.fixture
def paper(monkeypatch):
    prices = {"AAPL": 100.0, "BTC": 50000.0}
    monkeypatch.setattr(trading, "quote", lambda s, k=None: {"symbol": s.upper(), "kind": "crypto" if s.upper() == "BTC" else "stock",
                                                             "price": prices[s.upper()], "source": "test", "ts": 0})
    trading.paper_reset(10_000)
    return prices


def test_paper_buy_sell_pnl(paper):
    trading.paper_order("AAPL", "buy", 10)
    assert trading.paper_account()["cash"] == 9_000
    paper["AAPL"] = 110.0
    pf = trading.paper_portfolio()
    assert pf["equity"] == pytest.approx(10_100) and pf["unrealised_pnl"] == pytest.approx(100)
    r = trading.paper_order("AAPL", "sell", 4)
    assert r["realised_pnl"] == pytest.approx(40) and r["virtual"]
    assert trading.paper_portfolio()["realised_pnl"] == pytest.approx(40)


def test_paper_rejects_overspend_and_short(paper):
    with pytest.raises(trading.TradingError, match="Insufficient"):
        trading.paper_order("BTC", "buy", 1)
    with pytest.raises(trading.TradingError, match="no short"):
        trading.paper_order("AAPL", "sell", 1)


def test_paper_refuses_without_real_quote(monkeypatch):
    def boom(s, k=None):
        raise trading.TradingError("No real market quote")
    monkeypatch.setattr(trading, "quote", boom)
    trading.paper_reset(1000)
    with pytest.raises(trading.TradingError, match="No real market quote"):
        trading.paper_order("AAPL", "buy", 1)
    assert trading.paper_account()["cash"] == 1000


def test_paper_reset_clears(paper):
    trading.paper_order("AAPL", "buy", 1)
    trading.paper_reset(5000)
    assert trading.paper_portfolio()["positions"] == [] and trading.paper_account()["cash"] == 5000


# ============================================================ real trading safeguards
def test_real_trading_disabled_without_broker():
    with pytest.raises(trading.TradingError, match="disabled"):
        trading.real_preview("alpaca", {"symbol": "AAPL", "side": "buy", "qty": 1})
    assert trading.broker_status()[0]["real_trading_enabled"] is False


def test_broker_rejects_bad_credentials(monkeypatch):
    import httpx

    class R:
        status_code, text = 401, "unauthorized"
    monkeypatch.setattr(httpx, "request", lambda *a, **k: R())
    with pytest.raises(trading.TradingError, match="rejected"):
        trading.broker_save("alpaca", {"key_id": "k", "secret_key": "s"}, "paper")
    assert trading.broker_status()[0]["real_trading_enabled"] is False


def test_real_order_needs_exact_preview_token(monkeypatch):
    from backend.services import kv
    monkeypatch.setattr(trading, "_require_enabled", lambda bid: trading.BROKERS[bid])
    monkeypatch.setattr(trading.Alpaca, "account", lambda self: {"account_number": "A1", "environment": "paper"})
    monkeypatch.setattr(trading.Alpaca, "estimate", lambda self, o: {"estimated_price": 10, "estimated_cost": 10 * o["qty"], "fees": 0})
    sent = []
    monkeypatch.setattr(trading.Alpaca, "submit", lambda self, o: sent.append(o) or {"order_id": "1", "status": "accepted"})
    order = {"symbol": "AAPL", "side": "buy", "qty": 2}
    pv = trading.real_preview("alpaca", order)
    assert pv["order"]["qty"] == 2 and "fees" in pv and pv["account"] == "A1"
    with pytest.raises(trading.TradingError):
        trading.real_submit("alpaca", order, "")
    with pytest.raises(trading.TradingError, match="differs"):
        trading.real_submit("alpaca", {**order, "qty": 200}, pv["confirm_token"])
    assert not sent
    assert trading.real_submit("alpaca", order, pv["confirm_token"])["submitted"]
    assert len(sent) == 1


def test_ai_preview_tool_withholds_token(monkeypatch):
    from agents import trading_agent
    monkeypatch.setattr(trading, "real_preview", lambda b, o: {"confirm_token": "secret", "order": o})
    assert "confirm_token" not in trading_agent.real_order_preview({"symbol": "AAPL", "side": "buy", "qty": 1})


def test_no_ai_tool_places_real_orders():
    from core.orchestration.registry import registry
    names = [n for n, t in registry.tools.items() if t.agent == "trading"]
    assert not any("place" in n or "submit" in n or n == "real_trade" for n in names)


# ============================================================ discord bots
@pytest.fixture
def bot(tmp_path, monkeypatch):
    monkeypatch.setattr(bots, "ROOT", tmp_path)
    return bots.create("My Bot", "python", ["moderation", "economy"], "desc")


def test_create_generates_valid_python(bot):
    assert bot["slug"] == "my-bot" and "core" in bot["features"]
    assert bots.check("my-bot")["ok"]
    assert {"main.py", "store.py", "requirements.txt"} <= {f["path"] for f in bots.tree("my-bot")}


def test_create_javascript_and_check():
    import shutil
    if not shutil.which("node"):
        pytest.skip("node missing")
    import tempfile, pathlib
    with tempfile.TemporaryDirectory() as d:
        old = bots.ROOT
        bots.ROOT = pathlib.Path(d)
        try:
            bots.create("Js Bot", "javascript", list(__import__("core.discord_templates", fromlist=["x"]).FEATURES))
            assert bots.check("js-bot")["ok"]
        finally:
            bots.ROOT = old


def test_syntax_error_detected(bot):
    bots.write_file("my-bot", "cogs/moderation.py", "def broken(:\n")
    r = bots.check("my-bot")
    assert not r["ok"] and any("moderation" in f["file"] and not f["ok"] for f in r["files"])


def test_path_traversal_blocked(bot):
    with pytest.raises(bots.BotError):
        bots.read_file("my-bot", "../../etc/passwd")
    with pytest.raises(bots.BotError):
        bots.write_file("my-bot", "../escape.py", "x=1")


def test_token_never_in_files_or_logs(bot):
    tok = "A" * 24 + "." + "b" * 6 + "." + "c" * 27
    bots.set_token("my-bot", tok)
    assert bots.info("my-bot")["token_set"]
    with pytest.raises(bots.BotError, match="token"):
        bots.write_file("my-bot", "main.py", f'TOKEN="{tok}"')
    (bots.ROOT / "my-bot" / "bot.log").write_text(f"login with {tok} ok\n")
    assert tok not in bots.logs("my-bot")["text"]
    assert not any(tok in p.read_text() for p in (bots.ROOT / "my-bot").rglob("*") if p.is_file() and p.suffix in (".py", ".json", ".md", ".txt"))
    bots.clear_token("my-bot")


def test_start_requires_token_and_deps(bot):
    with pytest.raises(bots.BotError, match="token"):
        bots.start("my-bot")


def test_invalid_token_rejected(bot):
    with pytest.raises(bots.BotError):
        bots.set_token("my-bot", "short")


def test_export_excludes_runtime_files(bot):
    import io, zipfile
    (bots.ROOT / "my-bot" / "data.json").write_text("{}")
    names = zipfile.ZipFile(io.BytesIO(bots.export_zip("my-bot"))).namelist()
    assert "my-bot/main.py" in names and not any(n.endswith("data.json") for n in names)


def test_paper_schema_safe_under_concurrent_first_use(monkeypatch):
    """Regression: three simultaneous first requests used to race on creating the account row (HTTP 500)."""
    import threading
    trading._schema_done = False
    trading.db.execute("DROP TABLE IF EXISTS paper_account")
    errors = []

    def go(fn):
        try:
            fn()
        except Exception as exc:                 # noqa: BLE001 - the test reports whatever failed
            errors.append(repr(exc))
    ts = [threading.Thread(target=go, args=(f,)) for f in (trading.paper_account, trading.paper_orders, trading.paper_equity_curve) * 3]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors, errors


def test_stale_quote_refused_for_paper_fill(monkeypatch):
    monkeypatch.setattr(trading, "quote", lambda s, k=None: {"symbol": "AAPL", "kind": "stock", "price": 100.0, "source": "t", "ts": 0, "stale_seconds": 900})
    trading.paper_reset(1000)
    with pytest.raises(trading.TradingError, match="old price"):
        trading.paper_order("AAPL", "buy", 1)
    assert trading.paper_account()["cash"] == 1000


def test_chart_cache_serves_labelled_stale_on_failure(monkeypatch):
    import httpx
    from backend.integrations import info
    info._CHART_CACHE.clear()
    good = {"meta": {"regularMarketPrice": 10.0, "chartPreviousClose": 9.0, "currency": "USD"}, "timestamp": [1], "indicators": {"quote": [{"close": [10.0]}]}}
    monkeypatch.setattr(info, "_yahoo_fetch", lambda *a: good)
    assert info.stock_price("ZZ")["price"] == 10.0
    info._CHART_CACHE[("ZZ", "5d", "1d")] = (time.time() - 100, good)     # expired entry
    def boom(*a):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(info, "_yahoo_fetch", boom)
    q = info.stock_price("ZZ")
    assert q["price"] == 10.0 and q["stale_seconds"] >= 100
    info._CHART_CACHE.clear()
    with pytest.raises(httpx.ConnectError):
        info.stock_price("NEVERSEEN")


def test_crypto_quotes_are_cached_and_stale_fallback_is_labelled(monkeypatch):
    import httpx
    from backend.integrations import info
    info._CRYPTO_CACHE.clear()
    calls = []
    def fetch(sym):
        calls.append(sym)
        return {"symbol": sym, "kind": "crypto", "price_usd": 100.0, "source": "coingecko.com", "ts": time.time()}
    monkeypatch.setattr(info, "_crypto_fetch", fetch)
    info.crypto_price("BTC"); info.crypto_price("BTC")
    assert len(calls) == 1                                           # second call served from cache (no extra rate-limit hit)
    info._CRYPTO_CACHE["BTC"] = (time.time() - 100, info._CRYPTO_CACHE["BTC"][1])
    def boom(sym):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(info, "_crypto_fetch", boom)
    q = info.crypto_price("BTC")
    assert q["price_usd"] == 100.0 and q["stale_seconds"] >= 100
    info._CRYPTO_CACHE.clear()
    with pytest.raises(httpx.ConnectError):
        info.crypto_price("NEVERSEEN")
