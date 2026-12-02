#!/usr/bin/env bash
# Собрать .deb без внешних сборщиков: нужен только dpkg-deb.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VERSION="${VERSION:-$(python3 -c 'import sys; sys.path.insert(0, "'"$ROOT"'"); import ascii_wall; print(ascii_wall.__version__)')}"
OUT="${OUT:-$ROOT/dist}"
PKG="ascii-wallpaper_${VERSION}_all"
STAGE="$OUT/$PKG"

rm -rf "$STAGE"
mkdir -p "$STAGE/DEBIAN" \
         "$STAGE/usr/bin" \
         "$STAGE/usr/lib/python3/dist-packages" \
         "$STAGE/usr/share/applications" \
         "$STAGE/usr/share/icons/hicolor/scalable/apps" \
         "$STAGE/usr/share/doc/ascii-wallpaper"

cp -r "$ROOT/ascii_wall" "$STAGE/usr/lib/python3/dist-packages/"
find "$STAGE/usr/lib/python3/dist-packages/ascii_wall" -name '__pycache__' \
     -type d -prune -exec rm -rf {} +
install -m 755 "$ROOT/packaging/common/ascii-wall" "$STAGE/usr/bin/ascii-wall"
install -m 644 "$ROOT/packaging/common/ascii-wall.desktop" \
        "$STAGE/usr/share/applications/io.github.ascii_wall.desktop"
install -m 644 "$ROOT/assets/ascii-wall.svg" \
        "$STAGE/usr/share/icons/hicolor/scalable/apps/io.github.ascii_wall.svg"
install -m 644 "$ROOT/LICENSE" "$STAGE/usr/share/doc/ascii-wallpaper/copyright"

cat > "$STAGE/DEBIAN/control" <<EOF
Package: ascii-wallpaper
Version: $VERSION
Section: video
Priority: optional
Architecture: all
Maintainer: DevXcodeCpp <devxcodecpp@users.noreply.github.com>
Homepage: https://github.com/DevXcodeCpp/ascii-wallpaper
Depends: python3 (>= 3.10), python3-numpy, python3-pil, python3-gi, gir1.2-gtk-4.0, ffmpeg
Recommends: fonts-dejavu-core
Description: Live colored ASCII wallpaper for Linux
 Turns video, images, a camera feed or a built-in demo into an animated
 character canvas on the X11 desktop. Includes a GTK4 settings window,
 presets, export to video/GIF and a live wallpaper layer.
EOF

dpkg-deb --root-owner-group --build "$STAGE" "$OUT/$PKG.deb"
echo "Готово: $OUT/$PKG.deb"
