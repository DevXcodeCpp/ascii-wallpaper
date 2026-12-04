"""Установка обоев рабочего стола (GNOME/KDE/X11) и «живой» режим GNOME."""

from __future__ import annotations

import os
import queue
import shutil
import subprocess
import threading
from pathlib import Path

import numpy as np
from PIL import Image

from .i18n import tr
from .settings import CACHE_DIR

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


class LiveGnomeWallpaper:
    """Экспериментальные «живые» обои для GNOME.

    GNOME не умеет анимированный фон, поэтому мы периодически (1–10 fps)
    подменяем файл обоев. Два чередующихся имени сбрасывают кэш оболочки.
    """

    def __init__(self, fps: int = 4, quality: int = 85):
        self.fps = max(1, min(12, fps))
        self.quality = quality
        self._dir = CACHE_DIR / "live"
        self._dir.mkdir(parents=True, exist_ok=True)
        self._paths = [self._dir / "wall_a.jpg", self._dir / "wall_b.jpg"]
        self._k = 0
        self._prev = ""
        self.active = False
        self.error = ""
        self._queue: queue.Queue[np.ndarray | None] = queue.Queue(maxsize=1)
        self._thread: threading.Thread | None = None

    def start(self) -> tuple[bool, str]:
        if not shutil.which("gsettings"):
            return False, "gsettings не найден"
        if not _gsettings_get("picture-uri"):
            return False, "Не удалось прочитать настройки GNOME (gsettings)"
        self._prev = save_current_wallpaper()
        self.active = True
        self._queue = queue.Queue(maxsize=1)
        self._thread = threading.Thread(
            target=self._worker, name="live-wallpaper", daemon=True)
        self._thread.start()
        return True, f"Живые обои включены ({self.fps} fps). Для остановки — меню «Обои»."

    def push(self, rgb: np.ndarray) -> None:
        """Поставить кадр в очередь. Кодирование и gsettings — в фоне."""
        if not self.active or rgb is None:
            return
        try:
            self._queue.get_nowait()  # старый кадр больше не нужен
        except queue.Empty:
            pass
        try:
            self._queue.put_nowait(rgb)
        except queue.Full:
            pass

    def _worker(self) -> None:
        while self.active:
            try:
                rgb = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if rgb is None:
                break
            path = self._paths[self._k % 2]
            self._k += 1
            try:
                Image.fromarray(rgb).save(path, quality=self.quality)
                ok, err = _gsettings_set("picture-uri", path.absolute().as_uri())
                if not ok:
                    self.error = err
            except Exception as exc:
                self.error = str(exc)

    def stop(self) -> None:
        self.active = False
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        if self._prev:
            restore_wallpaper(self._prev)
        for p in self._paths:
            try:
                p.unlink()
            except Exception:
                pass
