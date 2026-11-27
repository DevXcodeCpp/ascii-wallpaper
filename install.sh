#!/usr/bin/env bash
# Добавить ASCII Wallpaper в меню приложений GNOME/XDG.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
APPS="$DATA/applications"
ICONS="$DATA/icons/hicolor/scalable/apps"

mkdir -p "$APPS" "$ICONS"
chmod +x "$ROOT/run.sh" 2>/dev/null || true

install -m 644 "$ROOT/assets/ascii-wall.svg" "$ICONS/ascii-wall.svg"

cat > "$APPS/ascii-wall.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=ASCII Wallpaper
Name[ru]=ASCII-обои
GenericName=ASCII video wallpaper
GenericName[ru]=Живые ASCII-обои
Comment=Live colored ASCII wallpaper from video
Comment[ru]=Живые цветные ASCII-обои из видео
Exec="$ROOT/run.sh"
Path=$ROOT
Icon=ascii-wall
Terminal=false
Categories=AudioVideo;Video;
Keywords=ascii;wallpaper;video;animation;обои;арт;
StartupNotify=true
StartupWMClass=io.github.ascii_wall
Actions=Live;

[Desktop Action Live]
Name=Запустить как обои (полный экран)
Name[ru]=Запустить как обои (полный экран)
Exec="$ROOT/run.sh" --live
EOF

if command -v update-desktop-database >/dev/null; then
  update-desktop-database "$APPS" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null; then
  gtk-update-icon-cache -f -t "$DATA/icons/hicolor" >/dev/null 2>&1 || true
fi

echo "Готово: $APPS/ascii-wall.desktop"
echo "Иконка: $ICONS/ascii-wall.svg"
echo "Приложение появится в меню «Приложения» (может понадобиться пара секунд)."
