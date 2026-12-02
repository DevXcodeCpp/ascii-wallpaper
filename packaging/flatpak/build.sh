#!/usr/bin/env bash
# Собрать Flatpak-пакет. Нужны flatpak, flatpak-builder и flatpak-pip-generator.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${OUT:-$ROOT/dist}"
BUILD="${BUILD:-$ROOT/build/flatpak}"

mkdir -p "$OUT" "$BUILD"

# 1. Зависимости Python из PyPI (numpy, Pillow) — исходники для песочницы.
if ! python3 -c 'import flatpak_pip_generator' 2>/dev/null; then
  python3 -m pip install --user flatpak-pip-generator
fi
python3 -m flatpak_pip_generator \
  --runtime org.gnome.Sdk//48 \
  --requirements-file "$ROOT/requirements.txt" \
  --output "$HERE/python3-modules"

# 2. Исходники приложения одним архивом.
git -C "$ROOT" archive --format=tar.gz HEAD \
  -o "$HERE/ascii-wallpaper.tar.gz"

# 3. Сборка и экспорт в локальный репозиторий.
flatpak-builder --force-clean --repo "$OUT/flatpak-repo" \
  "$BUILD" "$HERE/io.github.ascii_wall.yml"
flatpak build-bundle "$OUT/flatpak-repo" "$OUT/ascii-wallpaper.flatpak" \
  io.github.ascii_wall
echo "Готово: $OUT/ascii-wallpaper.flatpak"
