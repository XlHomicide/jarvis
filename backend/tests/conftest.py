"""Shared fixtures: isolated JARVIS home, app context, HTTP client, fake OpenAI server."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))


def pytest_configure(config):
    for m in ("desktop: needs Xvfb/xfwm4/xdotool", "e2e: starts the real server and drives the HUD in Chromium",
              "slow: long-running"):
        config.addinivalue_line("markers", m)


@pytest.fixture()
def home(tmp_path, monkeypatch):
    h = tmp_path / "jarvis-home"
    monkeypatch.setenv("JARVIS_HOME", str(h))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    return h


@pytest.fixture()
def paths(home):
    from jarvis.core.paths import get_paths

    p = get_paths(home)
    p.ensure()
    return p


@pytest.fixture()
def ctx(paths):
    from jarvis.app_context import AppContext

    app = AppContext(paths)
    # deterministic: no real desktop session in unit tests unless a test opts in
    yield app
    try:
        app.db.close()
    except Exception:
        pass


@pytest.fixture()
def started(ctx):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(ctx.startup())
    yield ctx, loop
    loop.run_until_complete(ctx.shutdown())
    loop.close()


@pytest.fixture()
def client(paths):
    from fastapi.testclient import TestClient

    from jarvis.app import create_app
    from jarvis.app_context import AppContext

    app_ctx = AppContext(paths)
    app = create_app(app_ctx)
    with TestClient(app, base_url="http://127.0.0.1:8770") as c:
        c.ctx = app_ctx
        c.headers.update({"Authorization": f"Bearer {app_ctx.auth.owner_token}"})
        yield c


@pytest.fixture()
def fake_openai():
    from fake_openai import REQUESTS, FakeOpenAI

    REQUESTS.clear()
    with FakeOpenAI() as f:
        yield f


def configure_ai(app_ctx, fake, key: str = "sk-test-fake-key-1234567890", **ai):
    app_ctx.credentials.set("OPENAI_API_KEY", key)
    app_ctx.settings.update({"ai": {"base_url": fake.base_url, "model": ai.pop("model", "gpt-fake-1"), "fast_path": False,
                                    "max_retries": 0, **ai}, "memory": {"auto_extract": False}})


@pytest.fixture()
def run():
    loop = asyncio.new_event_loop()

    def _run(coro):
        return loop.run_until_complete(coro)

    yield _run
    loop.close()


def pytest_collection_modifyitems(config, items):
    if not os.environ.get("JARVIS_RUN_DESKTOP"):
        skip = pytest.mark.skip(reason="set JARVIS_RUN_DESKTOP=1 (needs Xvfb, xfwm4, xdotool, wmctrl)")
        for it in items:
            if "desktop" in it.keywords:
                it.add_marker(skip)
    if not os.environ.get("JARVIS_RUN_E2E"):
        skip = pytest.mark.skip(reason="set JARVIS_RUN_E2E=1 (needs Node + Playwright Chromium)")
        for it in items:
            if "e2e" in it.keywords:
                it.add_marker(skip)
