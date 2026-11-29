"""Виджет предпросмотра: готовый RGB-кадр отдаётся в GTK как текстура.

Раньше кадр конвертировался в BGRA и оборачивался в cairo-поверхность на
каждом кадре. Теперь RGB8 уходит в GdkMemoryTexture напрямую: без swap
каналов и без CPU-масштабирования в cairo — масштаб делает GSK.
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

    def refresh(self) -> bool:
        """Забрать новый кадр, если он появился. Возвращает True при обновлении."""
        version, rgb = self.pipeline.snapshot()
        if rgb is None or version == self._version:
            return False
        h, w = rgb.shape[:2]
        if h <= 0 or w <= 0:
            return False
        self._version = version
        data = GLib.Bytes.new(np.ascontiguousarray(rgb).tobytes())
        self.set_paintable(Gdk.MemoryTexture.new(
            w, h, Gdk.MemoryFormat.R8G8B8, data, w * 3))
        return True

    def clear(self) -> None:
        self.set_paintable(None)
        self._version = -1
