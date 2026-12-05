"""JARVIS background core entry point.

    python -m backend.main            # run the core (systemd runs exactly this)
    python -m backend.main --check    # import everything, migrate DB, exit
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import sys

from core.config import VERSION, settings


def setup_logging() -> None:
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fh = logging.handlers.RotatingFileHandler(settings.log_dir / "jarvis.log", maxBytes=5 * 2**20, backupCount=5)
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root.handlers = [fh, sh]


def main() -> None:
    ap = argparse.ArgumentParser(description="JARVIS core")
    ap.add_argument("--check", action="store_true", help="validate installation and exit")
    ap.add_argument("--host", default=settings.host)
    ap.add_argument("--port", type=int, default=settings.port)
    args = ap.parse_args()
    setup_logging()

    if args.check:
        from backend.api.app import app  # noqa: F401
        from core.orchestration.registry import registry
        from database.db import db
        v = db.migrate()
        print(f"JARVIS {VERSION}: OK – schema v{v}, {len(registry.tools)} tools, {len(registry.agents)} agents, "
              f"db integrity {'ok' if db.integrity_ok() else 'FAILED'}")
        db.close()
        return

    import uvicorn
    uvicorn.run("backend.api.app:app", host=args.host, port=args.port, log_level="info", proxy_headers=False,
                timeout_graceful_shutdown=10, access_log=False)


if __name__ == "__main__":
    main()
