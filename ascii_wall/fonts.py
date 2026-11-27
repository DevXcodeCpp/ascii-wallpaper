"""Поиск моноширинных шрифтов через fontconfig."""

from __future__ import annotations

import functools
import shutil
import subprocess

FALLBACK_FONTS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeMono.ttf",
]


@functools.lru_cache(maxsize=1)
def mono_families() -> list[str]:
    """Список доступных моноширинных семейств (для выпадающего списка)."""
    if not shutil.which("fc-list"):
        return ["DejaVu Sans Mono"]
    try:
        out = subprocess.run(
            ["fc-list", ":spacing=mono", "family"],
            capture_output=True, text=True, timeout=5,
        ).stdout
    except Exception:
        return ["DejaVu Sans Mono"]
    names: set[str] = set()
    for line in out.splitlines():
        # В одной строке может быть несколько семейств через запятую.
        for part in line.split(","):
            part = part.strip()
            if part:
                names.add(part)
    preferred = ["DejaVu Sans Mono", "Hack", "Liberation Mono", "Noto Mono", "FreeMono"]
    ordered = [n for n in preferred if n in names]
    ordered += sorted(n for n in names if n not in preferred)
    return ordered or ["DejaVu Sans Mono"]


def _fc_match(family: str, bold: bool = False) -> str | None:
    if not shutil.which("fc-match"):
        return None
    pattern = family + (":bold" if bold else ":regular")
    try:
        path = subprocess.run(
            ["fc-match", "-f", "%{file}", pattern],
            capture_output=True, text=True, timeout=5,
        ).stdout.strip()
    except Exception:
        return None
    return path or None


@functools.lru_cache(maxsize=64)
def find_font(family: str, bold: bool = False) -> str:
    """Путь к файлу шрифта. Всегда возвращает существующий файл."""
    for candidate in (_fc_match(family, bold), _fc_match("monospace", bold)):
        if candidate and candidate.lower().endswith((".ttf", ".otf", ".ttc")):
            return candidate
    for path in FALLBACK_FONTS:
        if path:
            import os
            if os.path.exists(path):
                return path
    # Последняя попытка: любой ttf из системы.
    import glob
    for path in glob.glob("/usr/share/fonts/**/*.ttf", recursive=True):
        return path
    raise RuntimeError("Не найден ни один шрифт TTF/OTF в системе")


def family_label(family: str) -> str:
    return family
