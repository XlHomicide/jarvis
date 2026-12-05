#!/usr/bin/env bash
# Stop the JARVIS core gracefully (finishes requests, stops scheduler, checkpoints the database).
source "$(dirname "$0")/common.sh"
if unit_installed && systemctl --user is-active -q "$UNIT"; then systemctl --user stop "$UNIT"; c_ok "Service stopped"; exit 0; fi
pidf="$DATA_DIR/jarvis.pid"
if [ -f "$pidf" ] && kill -0 "$(cat "$pidf")" 2>/dev/null; then
  kill -INT "$(cat "$pidf")"
  for _ in $(seq 1 30); do kill -0 "$(cat "$pidf")" 2>/dev/null || break; sleep 1; done
  rm -f "$pidf"; c_ok "JARVIS stopped"
elif healthy; then
  pid=$(pgrep -f "[p]ython -m backend.main" | head -1 || true)
  [ -n "$pid" ] && kill -INT "$pid" && c_ok "Stopped JARVIS (pid $pid)" || c_warn "JARVIS is running but its process was not found"
else c_info "JARVIS is not running"; fi
