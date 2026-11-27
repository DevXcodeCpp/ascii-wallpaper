#!/usr/bin/env bash
# Удалить ярлык приложения и иконку (настройки и пресеты остаются).
set -euo pipefail
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
rm -f "$DATA/applications/ascii-wall.desktop"
rm -f "$DATA/icons/hicolor/scalable/apps/ascii-wall.svg"
rm -f "${XDG_CONFIG_HOME:-$HOME/.config}/autostart/ascii-wall.desktop"
if command -v update-desktop-database >/dev/null; then
  update-desktop-database "$DATA/applications" >/dev/null 2>&1 || true
fi
echo "Ярлык удалён."
