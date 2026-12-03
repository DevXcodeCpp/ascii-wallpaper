"""Виджет предпросмотра: готовый RGB-кадр отдаётся в GTK как текстура.

Раньше кадр конвертировался в BGRA и оборачивался в cairo-поверхность на
каждом кадре. Теперь RGB8 уходит в GdkMemoryTexture напрямую: без swap
каналов и без CPU-масштабирования в cairo — масштаб делает GSK.

Виджет хранит последний кадр и умеет перерисовать его без участия
пайплайна: после сворачивания окна, смены монитора или потери текстуры
предпросмотр не остаётся чёрным.
"""

from __future__ import annotations

import numpy as np
from gi.repository import Gdk, GLib, Gtk


class Preview(Gtk.Picture):
    def __init__(self, pipeline, cover: bool = False):
        super().__init__()
        self.pipeline = pipeline
        self.cover = cover
        self.set_content_fit(
            Gtk.ContentFit.COVER if cover else Gtk.ContentFit.CONTAIN)
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.add_css_class("preview")
        self._version = -1
        self._rgb: np.ndarray | None = None
        self._needs_repaint = True
        # После map/unmap GTK может потерять текстуру — перерисуем последний
        # кадр, даже если пайплайн не выпустил новый (например, картинка).
        self.connect("map", self._on_map)
        self.connect("unmap", self._on_unmap)

    def _on_map(self, *_args) -> None:
        self._needs_repaint = True

    def _on_unmap(self, *_args) -> None:
        self._needs_repaint = True

    def refresh(self, force: bool = False) -> bool:
        """Забрать новый кадр, если он появился. Возвращает True при обновлении."""
        version, rgb = self.pipeline.snapshot()
        if rgb is not None:
            # Пайплайн мог сбросить version при перезапуске источника.
            if (version != self._version or force or self._needs_repaint
                    or version < self._version
                    or self.get_paintable() is None):
                self._rgb = np.ascontiguousarray(rgb)
                self._paint(self._rgb)
                self._version = version
                self._needs_repaint = False
                return True
            return False
        if self._rgb is not None and (force or self._needs_repaint
                                      or self.get_paintable() is None):
            self._paint(self._rgb)
            self._needs_repaint = False
            return True
        return False

    def _paint(self, rgb: np.ndarray) -> None:
        h, w = rgb.shape[:2]
        if h <= 0 or w <= 0:
            return
        data = GLib.Bytes.new(rgb.tobytes())
        self.set_paintable(Gdk.MemoryTexture.new(
            w, h, Gdk.MemoryFormat.R8G8B8, data, w * 3))

    def clear(self) -> None:
        self.set_paintable(None)
        self._version = -1
        self._rgb = None
        self._needs_repaint = True
