#!/usr/bin/env bash
# Start the JARVIS core (systemd service if installed, otherwise a background process).
source "$(dirname "$0")/common.sh"
if healthy; then c_ok "JARVIS already running at $URL"; exit 0; fi
if unit_installed; then systemctl --user start "$UNIT"
else
  mkdir -p "$DATA_DIR/logs"
  (cd "$JARVIS_DIR" && nohup "$PY" -m backend.main >>"$DATA_DIR/logs/console.log" 2>&1 & echo $! >"$DATA_DIR/jarvis.pid")
fi
wait_healthy 90 && c_ok "JARVIS running at $URL" || { c_err "JARVIS did not start – run scripts/diagnostics.sh"; exit 1; }
