"""Панель настроек: аккуратные секции со слайдерами, списками и цветами."""

from __future__ import annotations

from typing import Callable

from gi.repository import Gdk, Gtk

from .. import caption, charsets, fonts
from ..i18n import tr
from ..settings import Settings

COLOR_MODES = [
    ("truecolor", "Истинный цвет"),
    ("ansi256", "ANSI 256"),
    ("duotone", "Дуотон"),
    ("mono", "Моно"),
]
DITHERS = [("none", "Нет"), ("bayer", "Байер"), ("noise", "Шум")]

# Подписи для слайдеров: без них ползунки нечитаемы.
SLIDER_LABELS = {
    "speed": "Скорость",
    "fps": "Кадров в секунду",
    "font_size": "Размер символа, px",
    "brightness": "Экспозиция символов",
    "contrast": "Контраст символов",
    "gamma": "Гамма символов",
    "output_brightness": "Яркость изображения",
    "output_contrast": "Контраст изображения",
    "output_gamma": "Гамма изображения",
    "sparkle": "Снег и искры",
    "smoothing": "Сглаживание во времени",
    "dither_strength": "Сила дизеринга",
    "saturation": "Насыщенность",
    "color_gain": "Усиление цвета",
    "posterize": "Постеризация, уровней",
    "bloom": "Свечение",
    "bloom_radius": "Радиус свечения",
    "vignette": "Виньетка",
    "scanlines": "Скан-линии",
    "grain": "Зерно",
    "cache_scale": "Качество кэша",
    "cache_limit_mb": "Лимит кэша, МБ",
}


def hex_to_rgba(value: str) -> Gdk.RGBA:
    c = Gdk.RGBA()
    c.parse(value if value.startswith("#") else "#" + value)
    return c


def rgba_to_hex(c: Gdk.RGBA) -> str:
    return "#{:02x}{:02x}{:02x}".format(
        int(round(c.red * 255)), int(round(c.green * 255)), int(round(c.blue * 255)))


def _label(text: str, css: str | None = None, xalign: float = 0.0) -> Gtk.Label:
    lab = Gtk.Label(label=text, xalign=xalign)
    if css:
        lab.add_css_class(css)
    return lab


class SettingsPanel(Gtk.ScrolledWindow):
    def __init__(self, settings: Settings, on_change: Callable[[str], None],
                 canvases: list[tuple[str, int, int]],
                 actions: dict[str, Callable]):
        super().__init__()
        self.settings = settings
        self.on_change = on_change
        self.actions = actions
        self._syncing = False
        self._syncers: list[Callable] = []

        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.set_hexpand(False)
        self.set_size_request(372, -1)
        self.add_css_class("side")

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.set_child(outer)
        self._outer = outer
        self._grid_label = None
        self._canvas_hint = None

        self._build_source(outer, canvases)
        self._build_cache(outer)
        self._build_grid(outer, canvases)
        self._build_tone(outer)
        self._build_output(outer)
        self._build_color(outer)
        self._build_effects(outer)
        self._build_overlay(outer)

    # ------------------------------------------------------------------
    def _section(self, parent: Gtk.Box, title: str, expanded: bool = True) -> Gtk.Box:
        exp = Gtk.Expander(label=title)
        exp.set_expanded(expanded)
        exp.add_css_class("section")
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        body.set_margin_start(14)
        body.set_margin_end(14)
        body.set_margin_top(4)
        body.set_margin_bottom(14)
        exp.set_child(body)
        parent.append(exp)
        return body

    def _row(self, parent: Gtk.Box, text: str, widget: Gtk.Widget,
             hint: str | None = None) -> Gtk.Box:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lab = _label(text, "row-label")
        lab.set_hexpand(True)
        lab.set_valign(Gtk.Align.CENTER)
        row.append(lab)
        row.append(widget)
        parent.append(row)
        if hint:
            h = _label(hint, "hint")
            h.set_wrap(True)
            h.set_xalign(0.0)
            h.set_max_width_chars(44)
            parent.append(h)
        return row

    # ------------------------------------------------------------------
    def _scale(self, parent, field, lo, hi, step, fmt="{:.2f}", digits=2,
               hint=None, is_int=False):
        s = self.settings
        value = getattr(s, field)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        cap = _label(tr(SLIDER_LABELS.get(field, field)), "row-label")
        cap.set_hexpand(True)
        cap.set_valign(Gtk.Align.CENTER)
        val = _label(fmt.format(value), "value", xalign=1.0)
        head.append(cap)
        head.append(val)
        box.append(head)

        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
        scale.set_value(value)
        scale.set_digits(digits)
        scale.set_draw_value(False)
        scale.set_hexpand(True)
        scale.set_valign(Gtk.Align.CENTER)
        scale.set_tooltip_text(tr(SLIDER_LABELS.get(field, field)))
        box.append(scale)

        def on_value(sc):
            v = sc.get_value()
            v = int(round(v)) if is_int else float(v)
            setattr(self.settings, field, v)
            val.set_text(fmt.format(v))
            if not self._syncing:
                self.on_change(field)

        scale.connect("value-changed", on_value)

        def sync():
            v = getattr(self.settings, field)
            scale.set_value(v)
            val.set_text(fmt.format(v))

        self._syncers.append(sync)
        parent.append(box)
        if hint:
            h = _label(hint, "hint")
            h.set_wrap(True)
            h.set_xalign(0.0)
            h.set_max_width_chars(44)
            parent.append(h)
        return scale

    def _switch(self, parent, field, text, hint=None):
        sw = Gtk.Switch(active=bool(getattr(self.settings, field)))
        sw.set_valign(Gtk.Align.CENTER)

        def on_state(w, _p):
            if self._syncing:
                return
            setattr(self.settings, field, bool(w.get_active()))
            self.on_change(field)

        sw.connect("notify::active", on_state)
        self._syncers.append(lambda: sw.set_active(bool(getattr(self.settings, field))))
        self._row(parent, text, sw, hint)
        return sw

    def _dropdown(self, parent, field, options, text, hint=None, on_set=None):
        labels = [o[1] for o in options]
        values = [o[0] for o in options]
        dd = Gtk.DropDown.new_from_strings(labels)
        dd.set_valign(Gtk.Align.CENTER)
        try:
            idx = values.index(getattr(self.settings, field))
        except ValueError:
            idx = 0
        dd.set_selected(idx)

        def on_sel(w, _p):
            if self._syncing:
                return
            i = w.get_selected()
            if i is None or i >= len(values):
                return
            setattr(self.settings, field, values[i])
            if on_set:
                on_set(values[i])
            self.on_change(field)

        dd.connect("notify::selected", on_sel)

        def sync():
            try:
                dd.set_selected(values.index(getattr(self.settings, field)))
            except ValueError:
                dd.set_selected(0)

        self._syncers.append(sync)
        self._row(parent, text, dd, hint)
        return dd

    def _color(self, parent, field, text, hint=None):
        dialog = Gtk.ColorDialog(title=text, with_alpha=False)
        btn = Gtk.ColorDialogButton(dialog=dialog)
        btn.set_rgba(hex_to_rgba(getattr(self.settings, field)))
        btn.set_valign(Gtk.Align.CENTER)
        btn.set_tooltip_text(getattr(self.settings, field))

        def on_color(b, _p):
            if self._syncing:
                return
            value = rgba_to_hex(b.get_rgba())
            setattr(self.settings, field, value)
            b.set_tooltip_text(value)
            self.on_change(field)

        btn.connect("notify::rgba", on_color)

        def sync():
            v = getattr(self.settings, field)
            btn.set_rgba(hex_to_rgba(v))
            btn.set_tooltip_text(v)

        self._syncers.append(sync)
        self._row(parent, text, btn, hint)
        return btn

    def _entry(self, parent, field, text, hint=None, placeholder=""):
        entry = Gtk.Entry(text=str(getattr(self.settings, field)))
        entry.set_hexpand(True)
        entry.set_placeholder_text(placeholder)
        if hint:
            entry.set_tooltip_text(hint)

        def on_changed(e):
            if self._syncing:
                return
            setattr(self.settings, field, e.get_text())
            self.on_change(field)

        entry.connect("changed", on_changed)
        self._syncers.append(lambda: entry.set_text(str(getattr(self.settings, field))))
        row = self._row(parent, text, entry, hint)
        entry.set_hexpand(True)
        row.get_first_child().set_hexpand(False)
        row.get_first_child().set_size_request(64, -1)
        return entry

    def _button_row(self, parent, buttons: list[tuple[str, Callable]]):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row.set_homogeneous(True)
        for text, cb in buttons:
            b = Gtk.Button(label=text)
            b.connect("clicked", lambda _w, f=cb: f())
            b.add_css_class("flat")
            row.append(b)
        parent.append(row)

    # ------------------------------------------------------------------
    def _build_source(self, parent, canvases):
        body = self._section(parent, tr("Источник"))
        self._button_row(body, [
            (tr("Видео…"), self.actions["video"]),
            (tr("Картинка…"), self.actions["image"]),
            (tr("Демо"), self.actions["demo"]),
            (tr("Камера"), self.actions["camera"]),
        ])
        self._source_label = _label(tr("Демо-режим"), "hint")
        self._source_label.set_ellipsize(3)
        self._source_label.set_hexpand(True)
        body.append(self._source_label)
        self._switch(body, "loop", tr("Зацикливать"))
        self._scale(body, "speed", 0.25, 4.0, 0.05, "{:.2f}")
        self._scale(body, "fps", 5, 60, 1, "{:.0f}", digits=0,
                    hint=tr("Частота кадров рендера. 24 — безопасный выбор для 1080p."),
                    is_int=True)

    def _build_cache(self, parent):
        body = self._section(parent, tr("Кэш видео"))
        self._switch(body, "use_cache", tr("Играть готовые кадры"),
                     hint=tr("Один раз рендерит видео в ASCII и затем читает "
                             "кадры с диска без ffmpeg и движка."))
        self._scale(body, "cache_scale", 0.25, 1.0, 0.05, "{:.0%}", digits=0,
                    hint=tr("Разрешение готовых кадров. Меньше — легче CPU и "
                            "меньше места, но картинка мягче."))
        self._scale(body, "cache_limit_mb", 256, 16384, 256, "{:.0f}", digits=0,
                    hint=tr("Старые кэши удаляются после превышения лимита. "
                            "Обои из библиотеки не удаляются."), is_int=True)

    def _build_grid(self, parent, canvases):
        body = self._section(parent, tr("Сетка и символы"))
        options = [(f"{w}x{h}", f"{label}  ({w}×{h})") for label, w, h in canvases]
        labels_map = {f"{w}x{h}": (label, w, h) for label, w, h in canvases}
        self._canvases = labels_map
        dd = Gtk.DropDown.new_from_strings([o[1] for o in options])
        dd.set_valign(Gtk.Align.CENTER)
        keys = [o[0] for o in options]
        current = f"{self.settings.canvas_w}x{self.settings.canvas_h}"
        dd.set_selected(keys.index(current) if current in keys else 0)

        def on_canvas(w, _p):
            if self._syncing:
                return
            i = w.get_selected()
            if i is None or i >= len(keys):
                return
            label, cw, ch = labels_map[keys[i]]
            self.settings.canvas_w, self.settings.canvas_h = cw, ch
            self.on_change("canvas")

        dd.connect("notify::selected", on_canvas)

        def sync():
            key = f"{self.settings.canvas_w}x{self.settings.canvas_h}"
            dd.set_selected(keys.index(key) if key in keys else 0)
        self._syncers.append(sync)
        self._row(body, tr("Разрешение"), dd)

        hint = _label("", "hint")
        hint.set_wrap(True)
        hint.set_xalign(0.0)
        hint.set_max_width_chars(44)
        hint.set_visible(False)
        body.append(hint)
        self._canvas_hint = hint

        families = fonts.mono_families()
        if self.settings.font_family not in families:
            families = [self.settings.font_family] + families
        fdd = Gtk.DropDown.new_from_strings(families)
        fdd.set_valign(Gtk.Align.CENTER)
        fdd.set_selected(families.index(self.settings.font_family))

        def on_font(w, _p):
            if self._syncing:
                return
            i = w.get_selected()
            if i is None or i >= len(families):
                return
            self.settings.font_family = families[i]
            self.on_change("font")

        fdd.connect("notify::selected", on_font)
        self._syncers.append(lambda: fdd.set_selected(families.index(self.settings.font_family)))
        self._row(body, tr("Шрифт"), fdd)

        self._scale(body, "font_size", 8, 40, 1, "{:.0f}", digits=0, is_int=True,
                    hint=tr("Высота символа в пикселях. Меньше — плотнее и детальнее."))

        charset_options = [("custom", tr("Свой набор…"))] + [
            (k, tr(v[0])) for k, v in charsets.CHARSETS.items()]
        self._dropdown(body, "charset", charset_options, tr("Символы"))
        self._entry(body, "custom_charset", tr("Свои символы"),
                    placeholder=" .:-=+*#%@", hint=tr("От тёмных к светлым"))
        self._switch(body, "invert", tr("Инверсия"))

        self._grid_label = _label("", "hint")
        self._grid_label.set_wrap(True)
        self._grid_label.set_max_width_chars(44)
        body.append(self._grid_label)

    def _build_tone(self, parent):
        body = self._section(parent, tr("Символы и тон"))
        self._scale(body, "brightness", 0.2, 2.0, 0.01, "{:.2f}",
                    hint=tr("Сдвигает, какие символы выбираются для теней и света. "
                            "На яркость пикселей не влияет — см. раздел «Вывод»."))
        self._scale(body, "contrast", 0.4, 2.2, 0.01, "{:.2f}")
        self._scale(body, "gamma", 0.3, 3.0, 0.01, "{:.2f}")
        self._scale(body, "sparkle", 0.0, 1.0, 0.01, "{:.2f}",
                    hint=tr("Подмешивает яркие пиксели ячейки: снег и искры не теряются."))
        self._scale(body, "smoothing", 0.0, 0.9, 0.01, "{:.2f}",
                    hint=tr("Сглаживание во времени: меньше мерцания."))
        self._dropdown(body, "dither", [(k, tr(v)) for k, v in DITHERS], tr("Дизеринг"))
        self._scale(body, "dither_strength", 0.0, 1.0, 0.01, "{:.2f}")

    def _build_output(self, parent):
        body = self._section(parent, tr("Вывод"))
        self._scale(body, "output_brightness", 0.2, 2.0, 0.01, "{:.2f}",
                    hint=tr("Яркость готового изображения. 1.00 — без изменений."))
        self._scale(body, "output_contrast", 0.5, 2.0, 0.01, "{:.2f}",
                    hint=tr("Контраст готового изображения вокруг среднего тона."))
        self._scale(body, "output_gamma", 0.3, 3.0, 0.01, "{:.2f}",
                    hint=tr("Больше 1 — светлее средние тона, меньше 1 — темнее."))

    def _build_color(self, parent):
        body = self._section(parent, tr("Цвет"))
        self._dropdown(body, "color_mode", [(k, tr(v)) for k, v in COLOR_MODES], tr("Режим"))
        self._scale(body, "saturation", 0.0, 2.5, 0.01, "{:.2f}")
        self._scale(body, "color_gain", 0.2, 2.5, 0.01, "{:.2f}")
        self._scale(body, "posterize", 0, 12, 1, "{:.0f}", digits=0, is_int=True,
                    hint=tr("0 — выключено, иначе число уровней на канал."))
        self._color(body, "tint", tr("Оттенок"),
                    hint=tr("Цветовой фильтр поверх кадра. Белый — без изменений."))
        self._color(body, "fg", tr("Тёмный / моно"),
                    hint=tr("Дуотон: цвет тени. Моно: цвет символов."))
        self._color(body, "fg2", tr("Светлый"), hint=tr("Дуотон: цвет ярких ячеек."))
        self._color(body, "bg", tr("Фон"))

    def _build_effects(self, parent):
        body = self._section(parent, tr("Эффекты"))
        self._scale(body, "bloom", 0.0, 2.0, 0.01, "{:.2f}")
        self._scale(body, "bloom_radius", 1, 40, 1, "{:.0f}", digits=0, is_int=True)
        self._scale(body, "vignette", 0.0, 1.0, 0.01, "{:.2f}")
        self._scale(body, "scanlines", 0.0, 0.8, 0.01, "{:.2f}")
        self._scale(body, "grain", 0.0, 0.35, 0.005, "{:.3f}",
                    hint=tr("Зерно дорогое по CPU — включайте при запасе FPS."))

    def _build_overlay(self, parent):
        body = self._section(parent, tr("Подпись"))
        self._switch(body, "status", tr("Показывать строку"))
        self._entry(body, "title", tr("Заголовок"), placeholder="WINTER NIGHT")
        self._entry(body, "status_text", tr("Шаблон"),
                    placeholder="{title} | {clock} | {cols}x{rows} | {fps} fps",
                    hint=tr("Подпись видна и в окне, и на живых обоях. "
                            "Доступно больше 40 параметров — список ниже."))
        self._caption_help(body)

    def _caption_help(self, parent):
        exp = Gtk.Expander(label=tr("Все параметры подписи"))
        exp.add_css_class("section")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.set_margin_start(12)
        box.set_margin_end(12)
        box.set_margin_top(4)
        box.set_margin_bottom(10)
        label = Gtk.Label(label=caption.help_text(self.settings), xalign=0)
        label.set_selectable(True)
        label.set_wrap(True)
        label.add_css_class("hint")
        box.append(label)
        exp.set_child(box)
        parent.append(exp)

    # ------------------------------------------------------------------
    def sync(self) -> None:
        self._syncing = True
        try:
            for fn in self._syncers:
                try:
                    fn()
                except Exception:
                    pass
        finally:
            self._syncing = False

    def set_canvas_hint(self, text: str) -> None:
        """Пояснить, почему выбранное разрешение ограничено питанием."""
        if self._canvas_hint is None:
            return
        self._canvas_hint.set_text(text)
        self._canvas_hint.set_visible(bool(text))

    def set_source_label(self, text: str) -> None:
        try:
            self._source_label.set_text(text)
        except Exception:
            pass

    def set_grid(self, cols: int, rows: int, fps: float) -> None:
        if self._grid_label is None:
            return
        self._grid_label.set_text(
            tr("Сетка: {cols} × {rows} символов   •   рендер: {fps:.0f} fps",
               cols=cols, rows=rows, fps=fps))
