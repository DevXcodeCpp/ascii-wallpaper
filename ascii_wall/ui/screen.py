"""Геометрия экрана и подгонка полотна под видимую область."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gi.repository import Gdk

if TYPE_CHECKING:
    from ..settings import Settings


def screen_bbox() -> tuple[int, int, int, int]:
    """Общий прямоугольник всех мониторов (x, y, w, h)."""
    display = Gdk.Display.get_default()
    fallback = (0, 0, 1920, 1080)
    if display is None:
        return fallback
    monitors = display.get_monitors()
    n = monitors.get_n_items()
    if not n:
        return fallback
    x0 = y0 = 10 ** 6
    x1 = y1 = -10 ** 6
    for i in range(n):
        geo = monitors.get_item(i).get_geometry()
        x0 = min(x0, geo.x)
        y0 = min(y0, geo.y)
        x1 = max(x1, geo.x + geo.width)
        y1 = max(y1, geo.y + geo.height)
    if x1 <= x0 or y1 <= y0:
        return fallback
    return x0, y0, x1 - x0, y1 - y0


def cap_canvas_to_display(settings: "Settings") -> "Settings":
    """Не рендерить больше, чем помещается на экран: лишние пиксели не видны."""
    _, _, sw, sh = screen_bbox()
    scale = min(1.0, sw / max(1, settings.canvas_w), sh / max(1, settings.canvas_h))
    if scale < 1.0:
        settings.canvas_w = max(320, int(settings.canvas_w * scale) // 2 * 2)
        settings.canvas_h = max(180, int(settings.canvas_h * scale) // 2 * 2)
    return settings
