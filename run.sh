#!/usr/bin/env bash
# Запуск ASCII Wallpaper без установки пакета.
set -euo pipefail
cd "$(dirname "$0")"
exec python3 -m ascii_wall "$@"
