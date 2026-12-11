"""Test harness (not part of the product): starts JARVIS on :8790 with a sandbox data dir and, shortly after start-up, runs two
REAL module-manager jobs – one that succeeds and one that fails – so the browser tests can watch the City react to genuine jobs."""
import os, sys, threading, time
os.environ.update(JARVIS_DATA_DIR="/tmp/jarvis-browser-tests/data", JARVIS_CONFIG_DIR="/tmp/jarvis-browser-tests/cfg", JARVIS_OFFLINE_TESTS="1", JARVIS_PORT="8790")
sys.path.insert(0, os.getcwd())
import uvicorn
if os.environ.get("TEST_FIXED_QUOTES"):                    # UI tests only: fixed prices so game logic is testable when free data APIs are throttling
    from core import trading
    _real = trading.quote
    FIXED = {"BTC": 50000.0, "ETH": 3000.0, "AAPL": 200.0}
    def _quote(symbol, kind=None):
        if symbol.upper() in FIXED:
            return {"symbol": symbol.upper(), "kind": "crypto" if symbol.upper() in ("BTC", "ETH") else "stock", "price": FIXED[symbol.upper()], "source": "TEST FIXTURE", "ts": time.time(), "stale_seconds": None}
        return _real(symbol, kind)
    trading.quote = _quote
if os.environ.get("TEST_CITY_QUOTES"):                     # UI tests only: deterministic per-class quotes (labelled TEST FIXTURE); STOCKS deliberately have no data to test the unavailable path
    from core import market
    def _cq(cls):
        uni = market.UNIVERSE[cls]
        if cls == "stocks":
            return [{"symbol": s, "name": n, "price": None, "error": "TEST FIXTURE: provider unavailable"} for s, n in uni]
        return [{"symbol": s, "name": n, "price": 50000.0 if s == "BTC" else 100.0 + i, "change_pct": (1.5 if i % 2 == 0 else -0.8), "volume": 1000.0, "currency": "USD", "source": "TEST FIXTURE", "stale_seconds": None} for i, (s, n) in enumerate(uni)]
    market.quotes = _cq
from backend.api import app as appmod


def jobs():
    time.sleep(float(os.environ.get("CITY_JOB_DELAY", "9")))
    from modules.manager import manager
    from security.auth import SYSTEM
    def ok(progress):
        for i in range(1, 9):
            progress(f"step {i}/8: unpacking component {i}")
            time.sleep(1.0)
        return {"installed": True}
    def bad(progress):
        progress("resolving dependencies")
        time.sleep(4)
        raise RuntimeError("Step failed (1): pip install missing-lib==9.9\nERROR: No matching distribution found for missing-lib==9.9")
    manager.run_job("ollama", "install", SYSTEM, ok)
    manager.run_job("n8n", "install", SYSTEM, bad)


threading.Thread(target=jobs, daemon=True).start()
uvicorn.run(appmod.app, host="127.0.0.1", port=8790, log_level="warning")
