"""Виджет предпросмотра: рисует готовый RGB-кадр через cairo."""

from __future__ import annotations

import cairo
from gi.repository import Gtk

from ..engine import rgb_to_bgra


class Preview(Gtk.DrawingArea):
    def __init__(self, pipeline, cover: bool = False):
        super().__init__()
        self.pipeline = pipeline
        self.cover = cover
        self.set_draw_func(self._draw)
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.add_css_class("preview")
        self._surface: cairo.ImageSurface | None = None
        self._bgra = None
        self._version = -1

    def refresh(self) -> bool:
        """Забрать новый кадр, если он появился. Возвращает True при обновлении."""
        version, rgb = self.pipeline.snapshot()
        if rgb is None or version == self._version:
            return False
        self._version = version
        h, w = rgb.shape[:2]
        self._bgra = rgb_to_bgra(rgb, self._bgra)
        self._surface = cairo.ImageSurface.create_for_data(
            self._bgra, cairo.FORMAT_RGB24, w, h, w * 4)
        self.queue_draw()
        return True

    def clear(self) -> None:
        self._surface = None
        self._version = -1
        self.queue_draw()

    def _draw(self, area, cr, width, height):
        cr.set_source_rgb(0, 0, 0)
        cr.paint()
        if self._surface is None or width <= 0 or height <= 0:
            return
        sw = self._surface.get_width()
        sh = self._surface.get_height()
        if sw <= 0 or sh <= 0:
            return
        scale = (max(width / sw, height / sh) if self.cover
                 else min(width / sw, height / sh))
        cr.save()
        cr.translate((width - sw * scale) / 2.0, (height - sh * scale) / 2.0)
        cr.scale(scale, scale)
        cr.set_source_surface(self._surface, 0, 0)
        pattern = cr.get_source()
        pattern.set_filter(cairo.FILTER_GOOD)
        cr.paint()
        cr.restore()
