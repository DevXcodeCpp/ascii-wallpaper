"""Установка и восстановление статичных обоев рабочего стола (GNOME/KDE/X11)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from .i18n import tr

BG_SCHEMA = "org.gnome.desktop.background"
_URI_KEYS = ("picture-uri", "picture-uri-dark")


def _run(cmd: list[str], timeout: float = 8.0) -> tuple[bool, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if p.returncode == 0:
            # stdout нужен вызывающим: gsettings get печатает значение сюда.
            return True, (p.stdout or "").strip()
        return False, (p.stderr or p.stdout or "").strip()
    except Exception as exc:
        return False, str(exc)


def _gsettings_get(key: str) -> str:
    ok, out = _run(["gsettings", "get", BG_SCHEMA, key])
    return out.strip().strip("'") if ok else ""


def _gsettings_set(key: str, value: str) -> tuple[bool, str]:
    return _run(["gsettings", "set", BG_SCHEMA, key, value])


def desktop_is_gnome() -> bool:
    return "gnome" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower()


def set_wallpaper(path: str | Path, options: str = "zoom") -> tuple[bool, str]:
    """Поставить статичную картинку обоями. Возвращает (успех, сообщение)."""
    p = Path(path).expanduser().absolute()
    if not p.exists():
        return False, tr("Файл не найден: {p}", p=p)
    uri = p.as_uri()

    if shutil.which("gsettings") and desktop_is_gnome():
        if _gsettings_get("picture-uri"):
            _gsettings_set("picture-options", options)
            ok, _ = _gsettings_set("picture-uri", uri)
            # picture-uri-dark появился в GNOME 42. На старых версиях его
            # отсутствие не должно отменять уже успешную установку.
            _gsettings_set("picture-uri-dark", uri)
            if ok:
                return True, tr("Обои установлены (GNOME)")
    if shutil.which("plasma-apply-wallpaperimage"):
        ok, err = _run(["plasma-apply-wallpaperimage", str(p)])
        if ok:
            return True, tr("Обои установлены (KDE)")
    if shutil.which("feh"):
        ok, err = _run(["feh", "--bg-fill", str(p)])
        if ok:
            return True, tr("Обои установлены (feh/X11)")
    return False, tr("Не удалось установить обои: нет поддерживаемого окружения")


def save_current_wallpaper() -> str:
    return _gsettings_get("picture-uri") if shutil.which("gsettings") else ""


def restore_wallpaper(uri: str) -> None:
    if not uri or not shutil.which("gsettings"):
        return
    for key in _URI_KEYS:
        _gsettings_set(key, uri)
