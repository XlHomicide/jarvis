#!/usr/bin/env bash
# Full JARVIS health report (works even if the core is down).
source "$(dirname "$0")/common.sh"
cd "$JARVIS_DIR"
echo "JARVIS diagnostics – $(date)"
healthy && c_ok "Core API responding at $URL" || c_err "Core API not responding at $URL"
if unit_installed; then systemctl --user --no-pager status "$UNIT" 2>/dev/null | sed -n 1,4p; else c_info "systemd unit not installed"; fi
"$PY" - <<'PY'
from database.db import db; db.migrate()
import agents  # noqa
from diagnostics import engine
r = engine.run()
icon = {"ok": "\033[32m✔\033[0m", "warning": "\033[33m!\033[0m", "error": "\033[31m✘\033[0m", "info": "\033[36mi\033[0m"}
for key, c in r["results"].items():
    print(f"{icon.get(c['status'], '?')} {c['title']:<26} {c['summary']}")
    for rec in c.get("recommendations", [])[:2]:
        print(f"    → {rec}")
print("Summary:", r["counts"])
PY
