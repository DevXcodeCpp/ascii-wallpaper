"""Проверка системных зависимостей и дружелюбные подсказки.

PyGObject/GTK4 нельзя поставить обычным pip-пакетом в большинстве
дистрибутивов, поэтому приложение проверяет окружение само и объясняет,
чего не хватает, вместо голого ImportError.
"""

from __future__ import annotations

import shutil
import sys
from dataclasses import dataclass


@dataclass
class Dependency:
    name: str
    ok: bool
    hint: str


def _has_gi_gtk() -> bool:
    try:
        import gi  # noqa: F401
        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk  # noqa: F401
    except Exception:
        return False
    return True


def check_dependencies() -> list[Dependency]:
    """Состояние внешних зависимостей без запуска GUI."""
    items = [
        Dependency("Python 3.11+", sys.version_info >= (3, 11),
                   "Нужен Python 3.11 или новее."),
        Dependency("numpy", _module_ok("numpy"),
                   "pip install numpy"),
        Dependency("Pillow", _module_ok("PIL"),
                   "pip install Pillow"),
        Dependency("ffmpeg", bool(shutil.which("ffmpeg")),
                   "Установите ffmpeg системным пакетным менеджером."),
        Dependency("ffprobe", bool(shutil.which("ffprobe")),
                   "Обычно входит в пакет ffmpeg."),
        Dependency("GTK4 / PyGObject", _has_gi_gtk(),
                   "Debian/Ubuntu: sudo apt install python3-gi gir1.2-gtk-4.0\n"
                   "Fedora: sudo dnf install python3-gobject gtk4\n"
                   "Arch: sudo pacman -S python-gobject gtk4"),
    ]
    return items


def _module_ok(name: str) -> bool:
    try:
        __import__(name)
    except Exception:
        return False
    return True


def format_report(items: list[Dependency] | None = None) -> str:
    items = items if items is not None else check_dependencies()
    lines = ["ASCII Wallpaper — проверка окружения:"]
    for dep in items:
        mark = "OK  " if dep.ok else "НЕТ "
        lines.append(f"  [{mark}] {dep.name}")
        if not dep.ok:
            for hint in dep.hint.splitlines():
                lines.append(f"         {hint}")
    missing = [d for d in items if not d.ok]
    if missing:
        lines.append("")
        lines.append("Без отмеченных компонентов GUI или видео работать не будут.")
    return "\n".join(lines)


def gtk_error_message(exc: BaseException) -> str:
    return (
        "Не удалось загрузить GTK4/PyGObject: "
        f"{exc}\n"
        "Поставьте системные пакеты, например:\n"
        "  Debian/Ubuntu: sudo apt install python3-gi gir1.2-gtk-4.0\n"
        "  Fedora:        sudo dnf install python3-gobject gtk4\n"
        "  Arch:          sudo pacman -S python-gobject gtk4\n"
        "Проверить окружение: python3 -m ascii_wall --check"
    )
