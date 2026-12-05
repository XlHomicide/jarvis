"""Test isolation: every test session uses a throw-away data/config dir and no external services.

Must run before any JARVIS module is imported (config reads the environment at import time).
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if "JARVIS_DATA_DIR" not in os.environ or not os.environ.get("JARVIS_SANDBOX"):
    _tmp = Path(tempfile.mkdtemp(prefix="jarvis-test-"))
    os.environ["JARVIS_DATA_DIR"] = str(_tmp / "data")
    os.environ["JARVIS_CONFIG_DIR"] = str(_tmp / "config")
os.environ["JARVIS_OFFLINE_TESTS"] = "1"
for k in ("OPENAI_API_KEY", "FISH_AUDIO_API_KEY", "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN"):
    os.environ.pop(k, None)
os.environ["OPENAI_API_KEY"] = ""          # dotenv must not inject the real key during tests
os.environ["FISH_AUDIO_API_KEY"] = ""
sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

from database.db import db  # noqa: E402

db.migrate()
import agents  # noqa: E402,F401  (register tools)


@pytest.fixture
def remote():
    from security.auth import Principal
    return Principal(username="owner", client="remote")


@pytest.fixture
def desktop():
    from security.auth import Principal
    return Principal(username="owner", client="desktop")
