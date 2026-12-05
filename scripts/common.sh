# Shared helpers for JARVIS scripts (sourced, not executed).
set -euo pipefail
JARVIS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$JARVIS_DIR/.venv/bin/python"
CONFIG_DIR="${JARVIS_CONFIG_DIR:-$HOME/.config/jarvis-core}"
DATA_DIR="${JARVIS_DATA_DIR:-$HOME/.local/share/jarvis-core}"
PORT="${JARVIS_PORT:-8777}"
URL="http://127.0.0.1:$PORT"
UNIT="jarvis-core.service"
c_ok() { printf '\033[32m✔\033[0m %s\n' "$*"; }
c_warn() { printf '\033[33m!\033[0m %s\n' "$*"; }
c_err() { printf '\033[31m✘\033[0m %s\n' "$*" >&2; }
c_info() { printf '\033[36m›\033[0m %s\n' "$*"; }
healthy() { curl -fsS -m 2 "$URL/api/health" >/dev/null 2>&1; }
unit_installed() { systemctl --user cat "$UNIT" >/dev/null 2>&1; }
wait_healthy() { for _ in $(seq 1 "${1:-60}"); do healthy && return 0; sleep 1; done; return 1; }
