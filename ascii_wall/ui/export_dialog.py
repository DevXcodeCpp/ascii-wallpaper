"""Диалог экспорта ASCII-анимации."""

from __future__ import annotations

import threading
from pathlib import Path

from gi.repository import GLib, Gtk

from ..export import export_media
from ..i18n import tr
from ..settings import Settings

FORMATS = [
    ("MP4 (H.264)", ".mp4"),
    ("WebM (VP9)", ".webm"),
    ("GIF", ".gif"),
    ("PNG-секвенция", ".png"),
]


class ExportDialog(Gtk.Window):
    def __init__(self, parent: Gtk.Window, settings: Settings):
        super().__init__(title=tr("Экспорт"))
        self.set_transient_for(parent)
        self.set_modal(True)
        self.set_default_size(560, -1)
        self.add_css_class("dialog")
        self.settings = settings.copy()
        self._cancel = threading.Event()
        self._busy = False

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        root.set_margin_top(18)
        root.set_margin_bottom(18)
        root.set_margin_start(18)
        root.set_margin_end(18)
        self.set_child(root)

        title = Gtk.Label(label=tr("Рендер в файл"), xalign=0)
        title.add_css_class("panel-title")
        root.append(title)

        grid = Gtk.Grid(column_spacing=12, row_spacing=10)
        root.append(grid)

        # формат
        self._format_names = [tr(name) for name, _suffix in FORMATS]
        self.fmt = Gtk.DropDown.new_from_strings(self._format_names)
        self.fmt.set_selected(0)
        self.fmt.connect("notify::selected", self._on_format)
        self._attach(grid, 0, tr("Формат"), self.fmt)

        # разрешение
        self.canvas = Gtk.DropDown.new_from_strings([
            tr("Как в настройках"), "1280×720", "1600×900", "1920×1080", "2560×1440",
        ])
        self.canvas.set_selected(0)
        self._attach(grid, 1, tr("Разрешение"), self.canvas)

        # fps
        self.fps = Gtk.SpinButton.new_with_range(5, 60, 1)
        self.fps.set_value(self.settings.fps)
        self._attach(grid, 2, "FPS", self.fps)

        # тайминг
        timing = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.start = Gtk.SpinButton.new_with_range(0, 36000, 0.5)
        self.start.set_value(0)
        self.end = Gtk.SpinButton.new_with_range(0, 36000, 0.5)
        self.end.set_value(0)
        timing.append(Gtk.Label(label=tr("с")))
        timing.append(self.start)
        timing.append(Gtk.Label(label=tr("по (0 = конец)")))
        timing.append(self.end)
        self._attach(grid, 3, tr("Отрезок"), timing)

        # путь
        pathbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.path_entry = Gtk.Entry()
        self.path_entry.set_hexpand(True)
        self.path_entry.set_text(str(Path.home() / "ascii-wall.mp4"))
        browse = Gtk.Button(label=tr("Обзор…"))
        browse.connect("clicked", self._browse)
        pathbox.append(self.path_entry)
        pathbox.append(browse)
        self._attach(grid, 4, tr("Файл"), pathbox)

        self.progress = Gtk.ProgressBar(show_text=True)
        self.progress.set_text(tr("Готов к экспорту"))
        root.append(self.progress)

        self.info = Gtk.Label(label="", xalign=0, wrap=True)
        self.info.add_css_class("hint")
        root.append(self.info)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        buttons.set_halign(Gtk.Align.END)
        self.close_btn = Gtk.Button(label=tr("Закрыть"))
        self.close_btn.connect("clicked", lambda _b: self.close())
        self.run_btn = Gtk.Button(label=tr("Экспорт"))
        self.run_btn.add_css_class("suggested-action")
        self.run_btn.connect("clicked", self._start)
        buttons.append(self.close_btn)
        buttons.append(self.run_btn)
        root.append(buttons)

    # ------------------------------------------------------------------
    def _attach(self, grid: Gtk.Grid, row: int, text: str, widget: Gtk.Widget):
        lab = Gtk.Label(label=text, xalign=0)
        lab.add_css_class("row-label")
        grid.attach(lab, 0, row, 1, 1)
        grid.attach(widget, 1, row, 1, 1)
        widget.set_hexpand(True)

    def _on_format(self, *_):
        suffix = FORMATS[self.fmt.get_selected()][1]
        p = Path(self.path_entry.get_text())
        known = {f[1] for f in FORMATS}
        if p.suffix.lower() in known:
            self.path_entry.set_text(str(p.with_suffix(suffix)))
        elif not p.suffix:
            self.path_entry.set_text(str(p.with_suffix(suffix)))

    def _browse(self, _b):
        dialog = Gtk.FileDialog(title=tr("Куда сохранить"))
        dialog.set_initial_name(Path(self.path_entry.get_text()).name or "ascii-wall.mp4")
        dialog.save(self, None, self._on_browse_done)

    def _on_browse_done(self, dialog, result):
        try:
            gfile = dialog.save_finish(result)
        except GLib.Error:
            return
        if gfile and gfile.get_path():
            self.path_entry.set_text(gfile.get_path())

    # ------------------------------------------------------------------
    def _start(self, _b):
        if self._busy:
            return
        text = self.path_entry.get_text().strip()
        if not text:
            self.info.set_text(tr("Укажите путь к файлу"))
            return
        path = Path(text).expanduser()
        cfg = self.settings.copy()
        idx = self.canvas.get_selected()
        if idx == 1:
            cfg.canvas_w, cfg.canvas_h = 1280, 720
        elif idx == 2:
            cfg.canvas_w, cfg.canvas_h = 1600, 900
        elif idx == 3:
            cfg.canvas_w, cfg.canvas_h = 1920, 1080
        elif idx == 4:
            cfg.canvas_w, cfg.canvas_h = 2560, 1440
        cfg.fps = int(self.fps.get_value())
        start = float(self.start.get_value())
        end = float(self.end.get_value()) or None
        if end is not None and end <= start:
            end = None

        self._busy = True
        self._cancel.clear()
        self.run_btn.set_sensitive(False)
        self.close_btn.set_sensitive(False)
        self.progress.set_fraction(0)
        self.progress.set_text(tr("Рендер…"))
        self.info.set_text(tr("Идёт рендер. Это может занять время — всё считается на CPU."))

        def work():
            ok, msg = export_media(cfg, path, start, end, cfg.fps,
                                   progress=lambda d, t: GLib.idle_add(
                                       self._on_progress, d, t),
                                   cancel=self._cancel)
            GLib.idle_add(self._on_done, ok, msg)

        threading.Thread(target=work, daemon=True).start()

    def _on_progress(self, done: int, total: int) -> bool:
        if total > 0:
            self.progress.set_fraction(min(1.0, done / total))
            self.progress.set_text(tr("{done} / {total} кадров", done=done, total=total))
        else:
            self.progress.pulse()
            self.progress.set_text(tr("{done} кадров", done=done))
        return False

    def _on_done(self, ok: bool, msg: str) -> bool:
        self._busy = False
        self.run_btn.set_sensitive(True)
        self.close_btn.set_sensitive(True)
        self.progress.set_fraction(1.0 if ok else 0.0)
        self.progress.set_text(tr("Готово") if ok else tr("Ошибка"))
        self.info.set_text(msg)
        self.info.remove_css_class("error")
        if not ok:
            self.info.add_css_class("error")
        return False

    def close(self):
        if self._busy:
            self._cancel.set()
        super().close()
