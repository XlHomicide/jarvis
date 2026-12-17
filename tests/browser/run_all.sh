#!/usr/bin/env bash
# Real-browser test suite (headless Chromium via playwright-core). Starts an ISOLATED JARVIS on :8790 with a throw-away data
# directory (never your live data), runs every suite, then stops the server it started.
#   one-time setup:  cd tests/browser && npm init -y && npm i playwright-core     (and have chromium installed)
set -u
cd "$(dirname "$0")/../.."
export CHROMIUM="${CHROMIUM:-/usr/bin/chromium}" ; SANDBOX=/tmp/jarvis-browser-tests
fail=0
start_server() {   # $1 = extra env for the harness
  rm -rf "$SANDBOX"; mkdir -p "$SANDBOX"
  env $1 setsid .venv/bin/python tests/browser/harness_server.py > "$SANDBOX/server.log" 2>&1 & echo $! > "$SANDBOX/pid"
  for i in $(seq 1 40); do curl -s http://127.0.0.1:8790/api/health >/dev/null && return; sleep 1; done; echo "server did not start"; exit 1
}
stop_server() { kill "$(cat "$SANDBOX/pid")" 2>/dev/null; sleep 1; }
run() { echo "=== $1"; TOKEN="$(find "$SANDBOX" -name desktop.token | head -1 | xargs cat)" node "tests/browser/$1.mjs" || fail=1; }
start_server "CITY_JOB_DELAY=26"; run city; stop_server
start_server "TEST_FIXED_QUOTES=1 CITY_JOB_DELAY=99999"; run game; stop_server
start_server "TEST_FIXED_QUOTES=1 TEST_CITY_QUOTES=1 CITY_JOB_DELAY=99999"; run tradingcity; stop_server
start_server "CITY_JOB_DELAY=1 CITY_JOB_STEPS=170"; run jarvis3d; stop_server
start_server "CITY_JOB_DELAY=99999"; run cityultra; stop_server
start_server "TEST_FAKE_MODEL=1 CITY_JOB_DELAY=99999"; run ops; stop_server
start_server "CITY_JOB_DELAY=99999"; for s in mic nav scroll vpnterm theme mobile; do run $s; done; stop_server
exit $fail
