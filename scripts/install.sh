#!/usr/bin/env bash
# JARVIS installer – idempotent; safe to re-run. Never uses sudo itself: it prints what to run.
#   scripts/install.sh [--no-service] [--no-desktop] [--test]
source "$(dirname "$0")/common.sh"
SERVICE=1; DESKTOP=1; RUN_TESTS=0
for a in "$@"; do case "$a" in --no-service) SERVICE=0;; --no-desktop) DESKTOP=0;; --test) RUN_TESTS=1;;
  -h|--help) sed -n 2,3p "$0"; exit 0;; *) c_err "unknown option $a"; exit 2;; esac; done
cd "$JARVIS_DIR"
echo "Installing JARVIS from $JARVIS_DIR"

# 1. system requirements (report only)
missing=()
command -v python3 >/dev/null || missing+=(python3)
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null || c_err "Python 3.11+ required"
python3 -c 'import venv, ensurepip' 2>/dev/null || missing+=(python3-venv)
for p in git curl; do command -v $p >/dev/null || missing+=($p); done
for p in bwrap:bubblewrap mpv:mpv ffmpeg:ffmpeg pdftotext:poppler-utils notify-send:libnotify-bin; do
  command -v "${p%%:*}" >/dev/null || missing+=("${p##*:}"); done
[ $DESKTOP = 1 ] && ! command -v npm >/dev/null && missing+=(npm)
if [ ${#missing[@]} -gt 0 ]; then
  c_warn "Missing system packages: ${missing[*]}"
  c_warn "Install them with:  sudo apt install -y ${missing[*]}"
  c_warn "(bubblewrap = sandbox for generated code, mpv/ffmpeg = voice, poppler-utils = PDF reading, npm = desktop app)"
else c_ok "System packages present"; fi

# 2. Python environment
if [ ! -x "$PY" ] || ! "$PY" -c 'import sys' 2>/dev/null; then
  c_info "Creating virtual environment"; python3 -m venv "$JARVIS_DIR/.venv"; fi
"$PY" -m pip install -q --upgrade pip
"$PY" -m pip install -q -r requirements.txt && c_ok "Python dependencies installed"

# 3. configuration (secrets stay outside the repository, mode 0600)
mkdir -p "$CONFIG_DIR" "$DATA_DIR"; chmod 700 "$CONFIG_DIR"
if [ ! -f "$CONFIG_DIR/jarvis.env" ]; then
  cp .env.example "$CONFIG_DIR/jarvis.env"; chmod 600 "$CONFIG_DIR/jarvis.env"
  c_warn "Created $CONFIG_DIR/jarvis.env – add OPENAI_API_KEY and FISH_AUDIO_API_KEY (or enter them in Settings)"
else c_ok "Config present ($CONFIG_DIR/jarvis.env)"; fi

# 4. database + self-check
"$PY" -m backend.main --check && c_ok "Core self-check passed"

# 5. desktop app
if [ $DESKTOP = 1 ] && command -v npm >/dev/null; then
  (cd desktop && npm install --no-audit --no-fund --silent && (npm install-scripts approve electron >/dev/null 2>&1 || true) \
     && npm rebuild electron --silent >/dev/null && npx electron --version >/dev/null) && c_ok "Desktop app ready" \
     || c_warn "Desktop app could not be installed (web app still works at $URL)"
  mkdir -p "$HOME/.local/share/applications"
  sed "s|@JARVIS_DIR@|$JARVIS_DIR|g" scripts/jarvis.desktop > "$HOME/.local/share/applications/jarvis.desktop"
  chmod +x "$HOME/.local/share/applications/jarvis.desktop"
  command -v update-desktop-database >/dev/null && update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
  c_ok "Launcher installed (applications menu → JARVIS)"
fi

# 6. background service
if [ $SERVICE = 1 ]; then
  mkdir -p "$HOME/.config/systemd/user"
  sed "s|@JARVIS_DIR@|$JARVIS_DIR|g" systemd/jarvis-core.service > "$HOME/.config/systemd/user/$UNIT"
  systemctl --user daemon-reload
  if healthy && ! systemctl --user is-active -q "$UNIT"; then
    c_warn "A JARVIS core not managed by systemd is already running on port $PORT – stop it (scripts/stop.sh) then run: systemctl --user start $UNIT"
    systemctl --user enable -q "$UNIT"
  else
    systemctl --user enable -q --now "$UNIT"
    wait_healthy 90 && c_ok "Service $UNIT running ($URL)" || c_err "Service did not become healthy – see: journalctl --user -u $UNIT"
  fi
  if [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" != "yes" ]; then
    c_warn "To start JARVIS at boot before you log in, run once:  sudo loginctl enable-linger $USER"; fi
fi

# 7. tests
[ $RUN_TESTS = 1 ] && "$PY" -m pytest -q -p no:cacheprovider tests && c_ok "Test suite passed"

echo
c_ok "JARVIS installed. Open the desktop app from the menu, or browse to $URL"
c_info "First run on the desktop app: create your owner password for remote (iPhone) access in Settings."
