#!/usr/bin/env bash
# Check for and apply a JARVIS update through the validated pipeline
# (staged tests → DB backup → merge → migrate → restart → health verification → automatic rollback).
#   scripts/update.sh [--check] [--channel stable|beta|development] [--yes]
source "$(dirname "$0")/common.sh"
CHECK=0; YES=0; CHANNEL=""
while [ $# -gt 0 ]; do case "$1" in --check) CHECK=1;; --yes|-y) YES=1;; --channel) CHANNEL="$2"; shift;; *) c_err "unknown option $1"; exit 2;; esac; shift; done
cd "$JARVIS_DIR"
"$PY" - "$CHANNEL" "$CHECK" "$YES" <<'PY'
import sys
from database.db import db; db.migrate()
import agents  # noqa
from updater.manager import updater
channel, check, yes = sys.argv[1] or None, sys.argv[2] == "1", sys.argv[3] == "1"
st = updater.status(channel=channel)
print(f"JARVIS {st['version']} ({st['commit']}) on {st['branch']} – channel {st['channel']}, policy {st['policy']}")
if st.get("error"):
    print("  ", st["error"]); sys.exit(0 if check else 1)
if not st["available"]:
    print("  Up to date."); sys.exit(0)
print(f"  {st['behind']} new commit(s) → {st['target']}:")
for c in st.get("changes", []):
    print("   ", c)
if check:
    sys.exit(0)
if not yes and input("Apply this update now? [y/N] ").strip().lower() != "y":
    print("Cancelled."); sys.exit(0)
r = updater.apply(st["target"])
print("\n".join(r["log"]))
sys.exit(0 if r["ok"] else 1)
PY
