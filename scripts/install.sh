#!/usr/bin/env bash
# JARVIS installer for Kali Linux / Debian-based XFCE desktops.
#
#   ./scripts/install.sh [--yes] [--no-apt] [--voice] [--autostart] [--hotkey] [--systemd] [--electron]
#
# What it does (and never does):
#   * inspects the machine first (OS, desktop session, Python, storage, other JARVIS installs, ports)
#   * refuses to run as root — JARVIS runs as your user; privileged actions ask for approval
#   * never modifies or deletes other JARVIS installations it finds
#   * installs into this directory's .venv (system site-packages visible for python3-pyatspi)
#   * stores data in ~/.local/share/jarvis (override with JARVIS_HOME)
set -euo pipefail

JARVIS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
YES=0; APT=1; VOICE=0; AUTOSTART=0; HOTKEY=0; SYSTEMD=0; ELECTRON=0
for arg in "$@"; do
  case "$arg" in
    --yes|-y) YES=1 ;;
    --no-apt) APT=0 ;;
    --voice) VOICE=1 ;;
    --autostart) AUTOSTART=1 ;;
    --hotkey) HOTKEY=1 ;;
    --systemd) SYSTEMD=1 ;;
    --electron) ELECTRON=1 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

c() { printf '\033[36m%s\033[0m\n' "$*"; }
ok() { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
die() { printf '\033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }
ask() { [ "$YES" = 1 ] && return 0; read -r -p "  $1 [y/N] " r; [[ "$r" =~ ^[Yy]$ ]]; }

c "JARVIS installer — $JARVIS_DIR"

# ------------------------------------------------------------------ checks
[ "$(id -u)" -eq 0 ] && die "Do not install or run JARVIS as root. Run this as your normal user (privileged actions are approved per action)."
. /etc/os-release 2>/dev/null || true
ok "OS: ${PRETTY_NAME:-unknown}"
ok "Session: ${XDG_SESSION_TYPE:-unknown} / ${XDG_CURRENT_DESKTOP:-unknown} (DISPLAY=${DISPLAY:-unset})"

PY="$(command -v python3 || true)"
[ -n "$PY" ] || die "python3 not found (sudo apt install python3)"
PYV="$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || die "Python >= 3.11 required (found $PYV)"
ok "Python $PYV"
"$PY" -c 'import venv, ensurepip' 2>/dev/null || { warn "python3-venv missing"; NEED_VENV_PKG=1; }

FREE_MB=$(df -Pm "$JARVIS_DIR" | awk 'NR==2 {print $4}')
HOME_FREE_MB=$(df -Pm "$HOME" | awk 'NR==2 {print $4}')
ok "Free space: ${FREE_MB} MB (install dir), ${HOME_FREE_MB} MB (home)"
[ "$FREE_MB" -lt 300 ] && die "Less than 300 MB free — free some space first (JARVIS core needs ~120 MB incl. venv)."
[ "$VOICE" = 1 ] && [ "$HOME_FREE_MB" -lt 200 ] && { warn "Not enough space for the voice model; skipping --voice"; VOICE=0; }

c "Looking for other JARVIS installations (read-only)…"
OTHERS=$(find "$HOME" -maxdepth 4 -type d -iname '*jarvis*' \
  -not -path "$JARVIS_DIR" -not -path "$JARVIS_DIR/*" -not -path "$HOME/.local/share/jarvis*" \
  -not -path '*/node_modules/*' -not -path '*/.cache/*' -not -path '*/site-packages/*' 2>/dev/null | head -20 || true)
if [ -n "$OTHERS" ]; then
  while IFS= read -r d; do
    size=$(du -sh "$d" 2>/dev/null | cut -f1); envf=""; [ -f "$d/.env" ] && envf=" (.env present)"
    warn "found $d — ${size}${envf} — left untouched"
  done <<< "$OTHERS"
  echo "    Tip: reuse an old API key with:  jarvis import-env <path>   — and ask JARVIS to compare/clean up old copies."
else
  ok "none found"
fi

PORT=8770
if command -v ss >/dev/null && ss -ltn 2>/dev/null | awk '{print $4}' | grep -qE "[:.]$PORT\$"; then
  warn "port $PORT is in use — set another with: JARVIS_SERVER__PORT=8780 (or Settings → Server)"
fi

# ---------------------------------------------------------- system packages
WANT=(python3-venv python3-pyatspi xdotool wmctrl x11-utils libnotify-bin pulseaudio-utils alsa-utils espeak-ng imagemagick ripgrep playerctl unzip)
MISSING=()
for p in "${WANT[@]}"; do dpkg -s "$p" >/dev/null 2>&1 || MISSING+=("$p"); done
if [ "${#MISSING[@]}" -gt 0 ]; then
  warn "recommended system packages missing: ${MISSING[*]}"
  if [ "$APT" = 1 ] && command -v apt-get >/dev/null && ask "Install them now with sudo apt-get?"; then
    sudo apt-get update -qq && sudo apt-get install -y --no-install-recommends "${MISSING[@]}"
  else
    echo "    Install later with: sudo apt install ${MISSING[*]}"
  fi
else
  ok "system packages present"
fi

# ------------------------------------------------------------------ venv
c "Creating virtual environment…"
if [ ! -x "$JARVIS_DIR/.venv/bin/python" ]; then
  "$PY" -m venv --system-site-packages "$JARVIS_DIR/.venv" || die "venv creation failed (sudo apt install python3-venv)"
fi
"$JARVIS_DIR/.venv/bin/python" -m pip install --quiet --no-cache-dir --upgrade pip >/dev/null
"$JARVIS_DIR/.venv/bin/python" -m pip install --quiet --no-cache-dir -r "$JARVIS_DIR/requirements.txt"
ok "Python dependencies installed ($(du -sh "$JARVIS_DIR/.venv" | cut -f1))"

export JARVIS_HOME="${JARVIS_HOME:-$HOME/.local/share/jarvis}"
mkdir -p "$JARVIS_HOME/models"

if [ "$VOICE" = 1 ]; then
  c "Installing offline voice (Vosk + small English model, ~50 MB)…"
  "$JARVIS_DIR/.venv/bin/python" -m pip install --quiet --no-cache-dir -r "$JARVIS_DIR/requirements-voice.txt"
  if [ ! -d "$JARVIS_HOME/models/vosk-model-small-en-us-0.15" ]; then
    tmp="$(mktemp -d)"
    if curl -fL --progress-bar -o "$tmp/m.zip" https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip; then
      (cd "$JARVIS_HOME/models" && unzip -q "$tmp/m.zip") && ok "Vosk model installed"
    else
      warn "model download failed — download vosk-model-small-en-us-0.15 manually into $JARVIS_HOME/models"
    fi
    rm -rf "$tmp"
  fi
fi

# --------------------------------------------------------------- launcher
mkdir -p "$HOME/.local/bin"
ln -sf "$JARVIS_DIR/scripts/jarvis" "$HOME/.local/bin/jarvis"
ok "launcher: ~/.local/bin/jarvis"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) warn "add ~/.local/bin to your PATH (e.g. in ~/.zshrc / ~/.bashrc)";; esac

# owner token + database
"$HOME/.local/bin/jarvis" token >/dev/null && ok "secure owner token created (chmod 600)"

# ---------------------------------------------------------- desktop entry
ICON_DIR="$HOME/.local/share/icons/hicolor/512x512/apps"
mkdir -p "$ICON_DIR" "$HOME/.local/share/applications"
cp "$JARVIS_DIR/frontend/assets/icons/icon-512.png" "$ICON_DIR/jarvis.png"
sed "s#__JARVIS_BIN__#$HOME/.local/bin/jarvis#" "$JARVIS_DIR/desktop/jarvis.desktop" > "$HOME/.local/share/applications/jarvis.desktop"
chmod +x "$HOME/.local/share/applications/jarvis.desktop"
command -v update-desktop-database >/dev/null && update-desktop-database -q "$HOME/.local/share/applications" || true
ok "application menu entry: JARVIS"
DESKTOP_DIR="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
if [ -d "$DESKTOP_DIR" ]; then
  cp "$HOME/.local/share/applications/jarvis.desktop" "$DESKTOP_DIR/JARVIS.desktop"
  chmod +x "$DESKTOP_DIR/JARVIS.desktop"
  # XFCE 4.16+ only runs launchers it trusts: record the checksum it expects
  command -v gio >/dev/null && gio set "$DESKTOP_DIR/JARVIS.desktop" "metadata::xfce-exe-checksum" "$(sha256sum "$DESKTOP_DIR/JARVIS.desktop" | cut -d' ' -f1)" 2>/dev/null || true
  ok "desktop shortcut: $DESKTOP_DIR/JARVIS.desktop"
fi

if [ "$AUTOSTART" = 1 ]; then
  mkdir -p "$HOME/.config/autostart"
  sed "s#__JARVIS_BIN__#$HOME/.local/bin/jarvis#; s#Exec=.*#Exec=$HOME/.local/bin/jarvis serve --no-ui --quiet#" \
    "$JARVIS_DIR/desktop/jarvis.desktop" > "$HOME/.config/autostart/jarvis.desktop"
  echo "X-GNOME-Autostart-enabled=true" >> "$HOME/.config/autostart/jarvis.desktop"
  ok "starts automatically when you log in (XDG autostart)"
fi

if [ "$HOTKEY" = 1 ] && command -v xfconf-query >/dev/null; then
  xfconf-query -c xfce4-keyboard-shortcuts -n -t string -p "/commands/custom/<Super>j" -s "$HOME/.local/bin/jarvis listen" && \
    ok "Super+J toggles voice listening"
fi

if [ "$SYSTEMD" = 1 ] && command -v systemctl >/dev/null; then
  mkdir -p "$HOME/.config/systemd/user"
  cp "$JARVIS_DIR/scripts/systemd/jarvis.service" "$HOME/.config/systemd/user/jarvis.service"
  systemctl --user daemon-reload && systemctl --user enable --now jarvis.service && ok "systemd user service enabled"
fi

if [ "$ELECTRON" = 1 ]; then
  command -v npm >/dev/null || die "npm required for --electron"
  (cd "$JARVIS_DIR/desktop/electron" && npm install --no-fund --no-audit --omit=dev) && ok "Electron shell installed (optional)"
fi

c "Done."
cat <<EOF

  Next steps
  ──────────
  1. Store your OpenAI API key (encrypted):   jarvis set-key
  2. Launch:                                   jarvis launch      (or the JARVIS desktop icon)
  3. Check this machine any time:              jarvis doctor
  4. Voice: Settings → Voice → Start listening  (offline wake word needs: ./scripts/install.sh --voice)

  Data lives in: $JARVIS_HOME   ·   HUD: http://127.0.0.1:$PORT
EOF
