"""Окно настроек приложения: язык, обои, автозапуск и диагностика."""

from __future__ import annotations

from gi.repository import Gtk

from .. import deps, i18n, live
from ..i18n import tr


class SettingsDialog(Gtk.Window):
    """Редко используемые пункты, вынесенные из главного окна."""

    def __init__(self, parent):
        super().__init__(title=tr("Настройки"), transient_for=parent, modal=True)
        self.parent = parent
        self.settings = parent.settings
        self.set_default_size(460, -1)
        self.add_css_class("dialog")

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        box.set_margin_top(18)
        box.set_margin_bottom(18)
        box.set_margin_start(18)
        box.set_margin_end(18)
        self.set_child(box)

        self._build_interface(box)
        self._build_wallpaper(box)
        self._build_cache(box)
        self._build_diagnostics(box)

        close = Gtk.Button(label=tr("Закрыть"))
        close.add_css_class("suggested-action")
        close.set_halign(Gtk.Align.END)
        close.connect("clicked", lambda _b: self.close())
        box.append(close)

    # ------------------------------------------------------------------
    def _section(self, parent: Gtk.Box, title: str) -> Gtk.Box:
        head = Gtk.Label(label=title, xalign=0)
        head.add_css_class("panel-title")
        parent.append(head)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        body.set_margin_start(6)
        parent.append(body)
        return body

    def _row(self, parent: Gtk.Box, text: str, widget: Gtk.Widget) -> None:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        lab = Gtk.Label(label=text, xalign=0)
        lab.set_hexpand(True)
        row.append(lab)
        row.append(widget)
        parent.append(row)

    def _switch(self, parent: Gtk.Box, text: str, value: bool, cb) -> None:
        sw = Gtk.Switch(active=bool(value))
        sw.set_valign(Gtk.Align.CENTER)
        sw.connect("notify::active", lambda w, _p: cb(bool(w.get_active())))
        self._row(parent, text, sw)

    def _scale(self, parent: Gtk.Box, field: str, text: str, lo: float,
               hi: float, step: float, fmt: str, *, digits: int = 0,
               is_int: bool = False, hint: str = "") -> None:
        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lab = Gtk.Label(label=text, xalign=0)
        lab.set_hexpand(True)
        value = getattr(self.settings, field)
        val = Gtk.Label(label=fmt.format(value))
        val.add_css_class("value")
        head.append(lab)
        head.append(val)
        parent.append(head)

        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
        scale.set_value(value)
        scale.set_digits(digits)
        scale.set_draw_value(False)
        scale.set_hexpand(True)
        scale.set_valign(Gtk.Align.CENTER)
        parent.append(scale)

        def on_value(sc):
            v = sc.get_value()
            v = int(round(v)) if is_int else float(v)
            setattr(self.settings, field, v)
            val.set_text(fmt.format(v))
            self.parent._on_setting_change(field)

        scale.connect("value-changed", on_value)
        if hint:
            h = Gtk.Label(label=hint, xalign=0, wrap=True)
            h.add_css_class("hint")
            parent.append(h)

    # ------------------------------------------------------------------
    def _build_interface(self, parent: Gtk.Box) -> None:
        body = self._section(parent, tr("Интерфейс"))

        dd = Gtk.DropDown.new_from_strings([tr(label) for _code, label in i18n.LANGUAGES])
        codes = [code for code, _label in i18n.LANGUAGES]
        try:
            dd.set_selected(codes.index(self.settings.language))
        except ValueError:
            dd.set_selected(0)

        def on_language(w, _p):
            i = w.get_selected()
            if i is None or i >= len(codes):
                return
            self.settings.language = codes[i]
            i18n.configure(self.settings.language)
            self.parent._schedule_autosave()
            hint.set_text(tr("Язык изменится после перезапуска приложения."))

        dd.connect("notify::selected", on_language)
        self._row(body, tr("Язык"), dd)
        hint = Gtk.Label(label=tr("Настройки применяются сразу."), xalign=0, wrap=True)
        hint.add_css_class("hint")
        body.append(hint)

        self._switch(body, tr("Запоминать размер окна"),
                     self.settings.remember_window, self._set_remember_window)

    def _build_wallpaper(self, parent: Gtk.Box) -> None:
        body = self._section(parent, tr("Обои"))
        self._switch(body, tr("Оптимизация от батареи"),
                     self.settings.battery_saver, self.parent.apply_battery)
        self._switch(body, tr("Запускать обои при входе"),
                     live.autostart_enabled(), self.parent.apply_autostart)
        self._switch(body, tr("Пауза, когда обои закрыты окном"),
                     self.settings.pause_when_covered, self._set_pause_covered)

    def _build_cache(self, parent: Gtk.Box) -> None:
        body = self._section(parent, tr("Кэш видео"))
        self._switch(body, tr("Играть готовые кадры"),
                     self.settings.use_cache, self._set_use_cache)
        body.append(self._hint(
            tr("Один раз рендерит видео в ASCII и затем читает кадры с диска "
                "без ffmpeg и движка.")))
        self._scale(body, "cache_scale", tr("Качество кэша"), 0.25, 1.0,
                    0.05, "{:.0%}", hint=tr(
                        "Разрешение готовых кадров. Меньше — легче CPU и "
                        "меньше места, но картинка мягче."))
        self._scale(body, "cache_limit_mb", tr("Лимит кэша, МБ"), 256,
                    16384, 256, "{:.0f}", is_int=True, hint=tr(
                        "Старые кэши удаляются после превышения лимита. "
                        "Обои из библиотеки не удаляются."))

    def _hint(self, text: str) -> Gtk.Label:
        hint = Gtk.Label(label=text, xalign=0, wrap=True)
        hint.add_css_class("hint")
        return hint

    def _build_diagnostics(self, parent: Gtk.Box) -> None:
        body = self._section(parent, tr("Зависимости"))
        btn = Gtk.Button(label=tr("Проверить окружение"))
        btn.add_css_class("flat")
        btn.set_halign(Gtk.Align.START)
        btn.connect("clicked", lambda _b: self._show_report())
        body.append(btn)

    # ------------------------------------------------------------------
    def _set_use_cache(self, value: bool) -> None:
        self.settings.use_cache = value
        self.parent._on_setting_change("use_cache")
        if value and self.settings.source_kind == "video" and self.settings.source:
            self.parent.show_toast(tr("Пожалуйста, подождите: готовится кэш "
                                      "видео…"))

    def _set_remember_window(self, value: bool) -> None:
        self.settings.remember_window = value
        self.parent._schedule_autosave()

    def _set_pause_covered(self, value: bool) -> None:
        self.settings.pause_when_covered = value
        self.parent._schedule_autosave()

    def _show_report(self) -> None:
        win = Gtk.Window(title=tr("Зависимости"), transient_for=self, modal=True)
        win.set_default_size(560, 360)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)
        view = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        view.get_buffer().set_text(deps.format_report())
        scroll = Gtk.ScrolledWindow()
        scroll.set_child(view)
        scroll.set_vexpand(True)
        box.append(scroll)
        close = Gtk.Button(label=tr("Закрыть"))
        close.set_halign(Gtk.Align.END)
        close.connect("clicked", lambda _b: win.close())
        box.append(close)
        win.set_child(box)
        win.present()
