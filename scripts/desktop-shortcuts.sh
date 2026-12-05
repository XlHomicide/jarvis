#!/usr/bin/env bash
# Desktop integration for the JARVIS app: menu entry, desktop icon, open at login.
#   scripts/desktop-shortcuts.sh            install all three
#   scripts/desktop-shortcuts.sh --remove   remove the desktop icon and the login autostart (menu entry kept)
set -euo pipefail
JARVIS_DIR="$(cd "$(dirname "$0")/.." && pwd)"
APPS="$HOME/.local/share/applications"
DESK="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
AUTO="$HOME/.config/autostart"
ICON_FILE="$DESK/JARVIS.desktop"        # a file next to (not inside) the JARVIS project folder
AUTO_FILE="$AUTO/jarvis-desktop.desktop"

if [[ "${1:-}" == "--remove" ]]; then
  rm -f "$ICON_FILE" "$AUTO_FILE"
  echo "Removed desktop icon and login autostart."
  exit 0
fi

[[ -x "$JARVIS_DIR/desktop/node_modules/.bin/electron" ]] || { echo "Desktop app not installed (run scripts/install.sh)"; exit 1; }
mkdir -p "$APPS" "$AUTO"
render() { sed "s|@JARVIS_DIR@|$JARVIS_DIR|g" "$JARVIS_DIR/scripts/jarvis.desktop"; }

render > "$APPS/jarvis.desktop"
render > "$ICON_FILE"
{ render; printf 'X-GNOME-Autostart-enabled=true\nX-XFCE-Autostart-Override=true\nHidden=false\n'; } > "$AUTO_FILE"
chmod +x "$APPS/jarvis.desktop" "$ICON_FILE" "$AUTO_FILE"

# XFCE only launches desktop icons it trusts: mark ours trusted (same as "Allow launching")
if command -v gio >/dev/null; then
  gio set -t string "$ICON_FILE" metadata::xfce-exe-checksum "$(sha256sum "$ICON_FILE" | cut -d' ' -f1)" 2>/dev/null || true
  gio set -t string "$ICON_FILE" metadata::trusted true 2>/dev/null || true
fi
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" 2>/dev/null || true
echo "Menu entry:    $APPS/jarvis.desktop"
echo "Desktop icon:  $ICON_FILE"
echo "Open at login: $AUTO_FILE"
