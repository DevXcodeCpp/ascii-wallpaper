"""Главное окно: предпросмотр, панель настроек, меню и горячие клавиши."""

from __future__ import annotations

import dataclasses
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from gi.repository import Gdk, Gio, GLib, Gtk

from .. import __app_name__, cache, i18n, live, power
from ..caption import human_time
from ..export import save_frame
from ..i18n import tr
from ..pipeline import Pipeline
from ..settings import (
    CACHE_DIR,
    BUILTIN_PRESETS,
    Settings,
    apply_preset,
    load_user_preset,
    save_user_preset,
    user_presets,
)
from ..wallpaper import (
    restore_wallpaper,
    save_current_wallpaper,
    set_wallpaper,
)
from .controls import SettingsPanel
from .export_dialog import ExportDialog
from .preview import Preview
from .screen import cap_canvas_to_display
from .settings_dialog import SettingsDialog

CANVASES = [
    ("HD", 1280, 720),
    ("HD+", 1600, 900),
    ("Full HD", 1920, 1080),
]

VIDEO_EXT = (".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".mpg", ".mpeg")
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tiff")
STRUCTURAL = {"canvas", "font", "font_size", "charset", "custom_charset", "bold"}
SOURCE_REBUILD = {"fps", "loop", "speed", "use_cache", "cache_scale"}

_css_loaded = False


def load_css() -> None:
    global _css_loaded
    if _css_loaded:
        return
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_path(str(Path(__file__).with_name("style.css")))
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _css_loaded = True


def _clear(box: Gtk.Box) -> None:
    child = box.get_first_child()
    while child is not None:
        nxt = child.get_next_sibling()
        box.remove(child)
        child = nxt


def _menu_button(label: str) -> Gtk.MenuButton:
    btn = Gtk.MenuButton()
    btn.set_label(label)
    btn.add_css_class("flat")
    return btn


class MainWindow(Gtk.ApplicationWindow):
    def __init__(self, app: Gtk.Application, settings: Settings,
                 start_fullscreen: bool = False, config_path: Path | None = None):
        super().__init__(application=app, title=__app_name__)
        load_css()
        self.settings = settings
        self._config_path = config_path
        self.set_default_size(
            max(900, min(3840, int(settings.window_w))),
            max(600, min(2160, int(settings.window_h))))
        self.add_css_class("app-window")

        self.pipeline = Pipeline(settings)
        self._closing = False
        self._toast_id = 0
        self._cfg_id = 0
        self._autosave_id = 0
        self._user_paused = False
        self._seek_hold = 0.0
        self._duration = -1.0
        self._last_error = ""
        self._last_cache_error = ""
        self._power_at = 0.0
        self._prev_wallpaper = save_current_wallpaper()
        self._desk_proc: subprocess.Popen | None = None
        self._live_timer = 0
        self._still_active = False

        # ---- шапка ----------------------------------------------------
        self.header = Gtk.HeaderBar()
        self.header.set_show_title_buttons(True)
        self.set_titlebar(self.header)

        open_btn = Gtk.Button(label=tr("Открыть"))
        open_btn.set_tooltip_text(tr("Открыть видео или картинку (Ctrl+O)"))
        open_btn.connect("clicked", lambda _b: self.open_any())
        self.header.pack_start(open_btn)

        self.presets_btn = _menu_button(tr("Пресеты"))
        self.presets_btn.set_popover(self._build_presets())
        self.header.pack_start(self.presets_btn)

        self.library_btn = _menu_button(tr("Библиотека"))
        self.library_btn.set_tooltip_text(tr("Сохранённые кэшированные обои"))
        self.library_btn.set_popover(self._build_library_menu())
        self.header.pack_start(self.library_btn)

        self.panel_btn = Gtk.ToggleButton(icon_name="sidebar-show-symbolic")
        self.panel_btn.set_active(True)
        self.panel_btn.set_tooltip_text(tr("Показать/скрыть настройки"))
        self.panel_btn.connect("toggled", self._on_panel_toggle)
        self.header.pack_start(self.panel_btn)

        self.settings_btn = Gtk.Button(icon_name="preferences-system-symbolic")
        self.settings_btn.set_tooltip_text(tr("Настройки"))
        self.settings_btn.connect("clicked", lambda _b: self.open_settings())
        self.header.pack_start(self.settings_btn)

        self.fs_btn = Gtk.Button(label=tr("Экран"))
        self.fs_btn.set_tooltip_text(tr("Полноэкранные обои (F11)"))
        self.fs_btn.connect("clicked", lambda _b: self._toggle_fullscreen())
        self.header.pack_end(self.fs_btn)

        self.wall_btn = _menu_button(tr("Обои"))
        self.wall_btn.set_popover(self._build_wallpaper_menu())
        self.header.pack_end(self.wall_btn)

        export_btn = Gtk.Button(label=tr("Экспорт"))
        export_btn.set_tooltip_text(tr("Сохранить видео/кадр (Ctrl+E)"))
        export_btn.connect("clicked", lambda _b: self._open_export())
        self.header.pack_end(export_btn)

        # ---- предпросмотр ---------------------------------------------
        self.preview = Preview(self.pipeline)
        self.preview.set_size_request(520, 292)

        self.overlay = Gtk.Overlay()
        self.overlay.set_child(self.preview)
        self.overlay.set_hexpand(True)
        self.overlay.set_vexpand(True)
        self.overlay.add_css_class("preview-wrap")

        self.toast = Gtk.Label()
        self.toast.add_css_class("toast")
        self.toast.set_wrap(True)
        self.toast.set_max_width_chars(64)
        self.toast.set_halign(Gtk.Align.CENTER)
        self.toast.set_valign(Gtk.Align.END)
        self.toast.set_margin_bottom(26)
        self.toast.set_margin_start(16)
        self.toast.set_margin_end(16)
        self.toast.set_can_target(False)
        self.toast.set_visible(False)
        self.overlay.add_overlay(self.toast)

        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_drop)
        self.overlay.add_controller(drop)

        # ---- панель воспроизведения ----------------------------------
        self.playbar = self._build_playbar()

        stage = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        stage.set_hexpand(True)
        stage.append(self.overlay)
        stage.append(self.playbar)

        # ---- настройки ------------------------------------------------
        actions = {
            "video": self.open_video,
            "image": self.open_image,
            "demo": self.use_demo,
            "camera": self.use_camera,
        }
        self.panel = SettingsPanel(
            self.settings, self._on_setting_change, CANVASES, actions)

        root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        root.append(stage)
        root.append(self.panel)
        self.set_child(root)

        # ---- горячие клавиши -----------------------------------------
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

        self.connect("close-request", self._on_close)
        self.connect("notify::fullscreen", self._on_fullscreen_changed)
        self.connect("notify::visible", self._on_visible_changed)

        self._update_source_label()
        self._sync_play_icon()
        self._update_power_hint()

        self._preview_ms = self._preview_interval()
        self._preview_seen_at = time.monotonic()
        GLib.timeout_add(self._preview_ms, self._tick_preview)
        GLib.timeout_add(300, self._tick_status)
        GLib.timeout_add(900, self._greet)
        # Если обои уже работают в фоне (GUI закрывали), подхватываем их.
        GLib.idle_add(self._adopt_live)

        if start_fullscreen:
            GLib.idle_add(self._enter_fullscreen)

    # ------------------------------------------------------------------
    # сборка интерфейса
    # ------------------------------------------------------------------
    def _build_playbar(self) -> Gtk.Box:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        bar.add_css_class("playbar")

        self.play_btn = Gtk.Button(icon_name="media-playback-pause-symbolic")
        self.play_btn.set_tooltip_text(tr("Пауза / продолжить (Space)"))
        self.play_btn.connect("clicked", lambda _b: self._toggle_play())
        bar.append(self.play_btn)

        self.time_label = Gtk.Label(label="00:00")
        self.time_label.add_css_class("value")
        self.time_label.set_size_request(52, -1)
        bar.append(self.time_label)

        self.pos_adj = Gtk.Adjustment(value=0, lower=0, upper=1,
                                      step_increment=0.5, page_increment=10)
        self.pos_scale = Gtk.Scale(
            orientation=Gtk.Orientation.HORIZONTAL, adjustment=self.pos_adj)
        self.pos_scale.set_draw_value(False)
        self.pos_scale.set_hexpand(True)
        self.pos_scale.set_valign(Gtk.Align.CENTER)
        self.pos_scale.set_sensitive(False)
        self.pos_scale.connect("change-value", self._on_seek)
        bar.append(self.pos_scale)

        self.dur_label = Gtk.Label(label="/ --:--")
        self.dur_label.add_css_class("value")
        self.dur_label.set_size_request(78, -1)
        bar.append(self.dur_label)

        self.live_label = Gtk.Label(label="● LIVE")
        self.live_label.add_css_class("error")
        self.live_label.set_visible(False)
        bar.append(self.live_label)

        self.fps_label = Gtk.Label(label="—")
        self.fps_label.add_css_class("value")
        self.fps_label.set_size_request(58, -1)
        self.fps_label.set_xalign(1.0)
        bar.append(self.fps_label)

        self.cache_label = Gtk.Label(label="")
        self.cache_label.add_css_class("value")
        self.cache_label.set_visible(False)
        bar.append(self.cache_label)
        return bar

    # ------------------------------------------------------------------
    # меню
    # ------------------------------------------------------------------
    def _build_presets(self) -> Gtk.Popover:
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        box.set_margin_top(10)
        box.set_margin_bottom(10)
        box.set_margin_start(10)
        box.set_margin_end(10)
        box.set_size_request(250, -1)
        pop.set_child(box)
        self._presets_popover = pop
        self._presets_box = box
        self._fill_presets()
        return pop

    def _fill_presets(self) -> None:
        box = self._presets_box
        _clear(box)

        head = Gtk.Label(label=tr("ВСТРОЕННЫЕ"), xalign=0)
        head.add_css_class("panel-title")
        head.set_margin_top(4)
        box.append(head)
        for name in BUILTIN_PRESETS:
            b = Gtk.Button(label=name)
            b.set_halign(Gtk.Align.FILL)
            b.add_css_class("flat")
            b.connect("clicked", lambda _b, n=name: self._apply_preset_name(n))
            box.append(b)

        custom = user_presets()
        head = Gtk.Label(label=tr("МОИ"), xalign=0)
        head.add_css_class("panel-title")
        head.set_margin_top(10)
        box.append(head)
        if not custom:
            hint = Gtk.Label(label=tr("Пока пусто"), xalign=0)
            hint.add_css_class("hint")
            box.append(hint)
        for name, path in custom.items():
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
            b = Gtk.Button(label=name)
            b.set_hexpand(True)
            b.set_halign(Gtk.Align.FILL)
            b.add_css_class("flat")
            b.connect("clicked", lambda _b, p=path: self._load_preset_file(p))
            dele = Gtk.Button(icon_name="user-trash-symbolic")
            dele.add_css_class("flat")
            dele.set_tooltip_text(tr("Удалить пресет"))
            dele.connect("clicked", lambda _b, p=path: self._delete_preset(p))
            row.append(b)
            row.append(dele)
            box.append(row)

        box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        save = Gtk.Button(label=tr("Сохранить текущий…"))
        save.add_css_class("flat")
        save.set_halign(Gtk.Align.FILL)
        save.connect("clicked", lambda _b: self._save_preset_dialog())
        box.append(save)

    def _build_library_menu(self) -> Gtk.Popover:
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        box.set_margin_top(10)
        box.set_margin_bottom(10)
        box.set_margin_start(10)
        box.set_margin_end(10)
        box.set_size_request(320, -1)
        pop.set_child(box)
        self._library_popover = pop
        self._library_box = box
        self._fill_library()
        pop.connect("map", lambda _p: self._fill_library())
        return pop

    def _fill_library(self) -> None:
        box = self._library_box
        _clear(box)
        head = Gtk.Label(label=tr("СОХРАНЁННЫЕ ОБОИ"), xalign=0)
        head.add_css_class("panel-title")
        box.append(head)

        entries = sorted(cache.load_library().values(),
                         key=lambda e: float(e.get("created_at") or 0),
                         reverse=True)
        if not entries:
            hint = Gtk.Label(label=tr("Пока пусто: добавьте текущие обои"), xalign=0)
            hint.add_css_class("hint")
            hint.set_wrap(True)
            box.append(hint)
        for entry in entries:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
            btn = Gtk.Button(label=str(entry.get("name") or "ASCII"))
            btn.set_hexpand(True)
            btn.set_halign(Gtk.Align.FILL)
            btn.add_css_class("flat")
            btn.set_tooltip_text(tr("Загрузить сохранённые обои"))
            btn.connect("clicked", lambda _b, e=entry: self._load_library_entry(e))
            dele = Gtk.Button(icon_name="user-trash-symbolic")
            dele.add_css_class("flat")
            dele.set_tooltip_text(tr("Удалить из библиотеки"))
            dele.connect("clicked", lambda _b, e=entry: self._delete_library_entry(e))
            row.append(btn)
            row.append(dele)
            box.append(row)

        box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        add = Gtk.Button(label=tr("Добавить текущие обои…"))
        add.set_halign(Gtk.Align.FILL)
        add.add_css_class("flat")
        add.connect("clicked", lambda _b: self._add_to_library())
        box.append(add)

    def _add_to_library(self) -> None:
        loaded = cache.load_cache(self.settings)
        if loaded is None:
            st = self.pipeline.status()
            if st.get("cache_state") == "building":
                self.show_toast(tr("Кэш ещё готовится: {p}%",
                                   p=st.get("cache_percent", 0)))
            else:
                self.show_toast(tr("Библиотека доступна для видео с готовым кэшем"))
            return
        path, meta = loaded
        default = Path(self.settings.source).stem if self.settings.source else "ASCII"
        self._prompt(tr("Название обоев"), default,
                     lambda name: self._add_to_library_named(name, meta))

    def _add_to_library_named(self, name: str, meta: dict) -> None:
        if not name.strip():
            return
        try:
            cache.add_to_library(name, self.settings, meta)
        except Exception as exc:
            self.show_toast(tr("Не удалось сохранить: {exc}", exc=exc))
            return
        self._fill_library()
        self._library_popover.popdown()
        self.show_toast(tr("Обои «{name}» добавлены в библиотеку", name=name))

    def _load_library_entry(self, entry: dict) -> None:
        data = entry.get("library")
        if not isinstance(data, dict):
            self.show_toast(tr("В записи нет настроек"))
            return
        if entry.get("source_kind") == "video":
            src = str(entry.get("source") or data.get("source") or "")
            if src and not os.path.isfile(src):
                self.show_toast(tr("Файл источника не найден: {p}", p=src))
                return
        fresh = Settings.from_dict(data)
        self._copy_into(fresh)
        self._library_popover.popdown()
        self.show_toast(tr("Обои «{name}» загружены", name=entry.get("name", "ASCII")))

    def _delete_library_entry(self, entry: dict) -> None:
        entry_id = str(entry.get("id") or "")
        if not entry_id or not cache.remove_from_library(entry_id):
            self.show_toast(tr("Не удалось удалить запись"))
            return
        self._fill_library()
        self.show_toast(tr("Запись удалена из библиотеки"))

    def _build_wallpaper_menu(self) -> Gtk.Popover:
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        box.set_margin_top(10)
        box.set_margin_bottom(10)
        box.set_margin_start(10)
        box.set_margin_end(10)
        box.set_size_request(280, -1)
        pop.set_child(box)

        still = Gtk.Button(label=tr("Поставить кадр обоями"))
        still.set_halign(Gtk.Align.FILL)
        still.add_css_class("flat")
        still.connect("clicked", lambda _b: self._set_still_wallpaper())
        box.append(still)

        self.live_btn = Gtk.Button(label=tr("Включить живые обои"))
        self.live_btn.set_halign(Gtk.Align.FILL)
        self.live_btn.add_css_class("flat")
        self.live_btn.set_tooltip_text(tr(
            "Слой под окнами: иконки и клики работают, настройки применяются на лету"))
        self.live_btn.connect("clicked", lambda _b: self._toggle_live())
        box.append(self.live_btn)

        refresh = Gtk.Button(label=tr("Обновить обои"))
        refresh.set_halign(Gtk.Align.FILL)
        refresh.add_css_class("flat")
        refresh.set_tooltip_text(tr(
            "Сразу применить текущие настройки к работающим обоям"))
        refresh.connect("clicked", lambda _b: self._refresh_wallpaper())
        box.append(refresh)

        save = Gtk.Button(label=tr("Сохранить кадр…"))
        save.set_halign(Gtk.Align.FILL)
        save.add_css_class("flat")
        save.connect("clicked", lambda _b: self._save_frame_dialog())
        box.append(save)

        box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        back = Gtk.Button(label=tr("Вернуть прежние обои"))
        back.set_halign(Gtk.Align.FILL)
        back.add_css_class("flat")
        back.connect("clicked", lambda _b: self._restore_wallpaper())
        box.append(back)

        self.power_label = Gtk.Label(xalign=0, wrap=True)
        self.power_label.add_css_class("hint")
        self.power_label.set_text(power.describe(self.settings))
        box.append(self.power_label)

        settings_btn = Gtk.Button(label=tr("Настройки приложения…"))
        settings_btn.set_halign(Gtk.Align.FILL)
        settings_btn.add_css_class("flat")
        settings_btn.connect("clicked", lambda _b: self.open_settings())
        box.append(settings_btn)

        hint = Gtk.Label(
            label=tr("Живые обои — отдельный слой под окнами: иконки, клики "
                     "и контекстное меню стола работают. Настройки применяются "
                     "на лету, а при закрытии окна обои остаются в фоне. "
                     "Остановить их можно кнопкой «Остановить живые обои»."),
            xalign=0, wrap=True)
        hint.add_css_class("hint")
        hint.set_margin_top(6)
        box.append(hint)

        self._wallpaper_popover = pop
        return pop

    # ------------------------------------------------------------------
    # источник
    # ------------------------------------------------------------------
    def _set_source(self, kind: str, path: str) -> None:
        self._schedule_autosave()
        self.settings.source_kind = kind
        self.settings.source = path
        self.settings.start = 0.0
        self._duration = -1.0
        self._last_error = ""
        self.pipeline.configure(self.settings)
        self._user_paused = False
        self._apply_playing()
        self.panel.sync()
        self.preview.clear()
        self._update_source_label()

    def _update_source_label(self) -> None:
        kind = self.settings.source_kind
        src = self.settings.source
        if kind == "video" and src:
            text = Path(src).name
        elif kind == "image" and src:
            text = tr("Картинка: {name}", name=Path(src).name)
        elif kind == "camera":
            text = tr("Камера: {src}", src=src or "/dev/video0")
        else:
            text = tr("Демо: зимняя ночь")
        try:
            self.panel.set_source_label(text)
        except Exception:
            pass

    def _filters(self, kind: str) -> list[Gtk.FileFilter]:
        f = Gtk.FileFilter()
        if kind == "video":
            f.set_name(tr("Видео"))
            f.add_mime_type("video/*")
            for ext in VIDEO_EXT:
                f.add_pattern("*" + ext)
        else:
            f.set_name(tr("Изображения"))
            f.add_mime_type("image/*")
            for ext in IMAGE_EXT:
                f.add_pattern("*" + ext)
        every = Gtk.FileFilter()
        every.set_name(tr("Все файлы"))
        every.add_pattern("*")
        return [f, every]

    def open_any(self) -> None:
        filters = self._filters("video")
        filters[0].set_name(tr("Видео и картинки"))
        for ext in IMAGE_EXT:
            filters[0].add_pattern("*" + ext)
        self._choose_file(tr("Открыть видео или картинку"), filters,
                          self._open_any_path)

    def open_video(self) -> None:
        self._choose_file(tr("Открыть видео"), self._filters("video"),
                          self._open_video_path)

    def _open_any_path(self, path: str) -> None:
        if Path(path).suffix.lower() in IMAGE_EXT:
            self._open_image_path(path)
        else:
            self._open_video_path(path)

    def open_image(self) -> None:
        self._choose_file(tr("Открыть картинку"), self._filters("image"),
                          self._open_image_path)

    def _choose_file(self, title: str, filters: list[Gtk.FileFilter], cb) -> None:
        dialog = Gtk.FileDialog(title=title)
        store = Gio.ListStore.new(Gtk.FileFilter)
        for f in filters:
            store.append(f)
        dialog.set_filters(store)
        dialog.set_default_filter(filters[0])
        dialog.open(self, None, self._on_file_chosen, cb)

    def _on_file_chosen(self, dialog: Gtk.FileDialog, result, cb) -> None:
        try:
            gfile = dialog.open_finish(result)
        except GLib.Error:
            return
        if gfile is None:
            return
        path = gfile.get_path()
        if path:
            cb(path)

    def _open_video_path(self, path: str) -> None:
        if not os.path.exists(path):
            self.show_toast(tr("Файл не найден"))
            return
        self._set_source("video", path)
        self.show_toast(tr("Видео: {name}", name=Path(path).name))

    def _open_image_path(self, path: str) -> None:
        if not os.path.exists(path):
            self.show_toast(tr("Файл не найден"))
            return
        self._set_source("image", path)
        self.show_toast(tr("Картинка: {name}", name=Path(path).name))

    def use_demo(self) -> None:
        self._set_source("demo", "")
        self.show_toast(tr("Демо-режим: зимняя ночь"))

    def use_camera(self) -> None:
        dev = "/dev/video0"
        if not os.path.exists(dev):
            self.show_toast(tr("Камера /dev/video0 не найдена"))
            return
        self._set_source("camera", dev)
        self.show_toast(tr("Камера подключена"))

    # ------------------------------------------------------------------
    # настройки
    # ------------------------------------------------------------------
    def _on_setting_change(self, field: str) -> None:
        # Любое изменение должно попасть в config.json: по нему работают
        # живые обои и восстанавливается состояние после перезапуска.
        self._schedule_autosave()
        if field == "cache_limit_mb":
            try:
                cache.enforce_limit(self.settings.cache_limit_mb)
            except Exception:
                pass
            return
        if field in STRUCTURAL or field in SOURCE_REBUILD:
            self._schedule_reconfigure()
            return
        self.pipeline.configure(self.settings)
        if field == "status_text":
            self._refresh_status_now()

    def _schedule_reconfigure(self) -> None:
        if self._cfg_id:
            GLib.source_remove(self._cfg_id)
        self._cfg_id = GLib.timeout_add(220, self._flush_reconfigure)

    def _flush_reconfigure(self) -> bool:
        self._cfg_id = 0
        if self._closing:
            return False
        self.pipeline.configure(self.settings)
        self._sync_play_icon()
        self._duration = -1.0
        # Структурные правки (разрешение, шрифт, символы) применяем
        # сразу, не дожидаясь двухсекундного автосохранения.
        if self._autosave_id:
            GLib.source_remove(self._autosave_id)
            self._autosave_id = 0
        self._save_and_push()
        return False

    def _refresh_status_now(self) -> None:
        self.pipeline.configure(self.settings)

    def _schedule_autosave(self) -> None:
        if self._closing:
            return
        if self._autosave_id:
            GLib.source_remove(self._autosave_id)
        self._autosave_id = GLib.timeout_add_seconds(2, self._autosave)

    def _autosave(self) -> bool:
        self._autosave_id = 0
        if not self._closing:
            self._save_and_push()
        return False

    def _save_and_push(self) -> None:
        """Записать настройки и сразу попросить обои перечитать их."""
        try:
            self._save_settings()
        except Exception:
            pass
        pid = self._desk_pid()
        if pid:
            try:
                live.request_reload(pid)
            except Exception:
                pass

    def _save_settings(self) -> None:
        try:
            if (self.settings.remember_window and not self.is_fullscreen()
                    and self.get_width() > 400):
                self.settings.window_w = int(self.get_width())
                self.settings.window_h = int(self.get_height())
            self.settings.save(self._config_path)
        except Exception:
            pass

    def _on_panel_toggle(self, btn: Gtk.ToggleButton) -> None:
        self.panel.set_visible(btn.get_active())

    # ------------------------------------------------------------------
    # воспроизведение
    # ------------------------------------------------------------------
    def _sync_play_icon(self) -> None:
        name = ("media-playback-start-symbolic" if self._user_paused
                else "media-playback-pause-symbolic")
        self.play_btn.set_icon_name(name)

    def _apply_playing(self) -> None:
        """Единая точка: рендерим, только если пользователь не на паузе
        и окно видимо. Живые обои идут отдельным процессом, но
        предпросмотр в окне должен продолжать обновляться."""
        playing = not self._user_paused and self.get_visible()
        self.pipeline.set_playing(playing)
        self._sync_play_icon()

    def _toggle_play(self) -> None:
        self._user_paused = not self._user_paused
        self._apply_playing()

    def _on_seek(self, _scale, _scroll, value: float) -> bool:
        if self._duration <= 0:
            return False
        was_paused = self._user_paused
        self.pipeline.seek(max(0.0, float(value)))
        self._seek_hold = time.monotonic()
        if was_paused:
            self.pipeline.set_playing(True)
            GLib.timeout_add(230, self._pause_after_seek, True)
        return False

    def _pause_after_seek(self, _resume_pause: bool = True) -> bool:
        if self._closing:
            return False
        try:
            self.pipeline.render_once()
        except Exception:
            pass
        self._apply_playing()
        return False

    # ------------------------------------------------------------------
    # таймеры
    # ------------------------------------------------------------------
    def _preview_interval(self) -> int:
        """Таймер предпросмотра по реальному fps (с учётом батарейного лимита)."""
        fps = max(1, int(self.pipeline.settings.fps or 24))
        return max(8, int(round(1000.0 / fps)))

    def _tick_preview(self) -> bool:
        if self._closing:
            return False
        updated = False
        try:
            updated = self.preview.refresh()
        except Exception:
            pass
        now = time.monotonic()
        if updated:
            self._preview_seen_at = now
        elif self.pipeline.playing:
            # Страховка от «чёрного» предпросмотра: если новый кадр давно
            # не приходил, просим перерисовать последний. Если поток
            # рендера умер — поднимаем его заново.
            stalled = now - self._preview_seen_at
            if stalled > 1.2:
                try:
                    self.pipeline.nudge()
                except Exception:
                    pass
            if stalled > 5.0:
                try:
                    self.pipeline.ensure_running()
                except Exception:
                    pass
                self._preview_seen_at = now
        interval = self._preview_interval()
        if interval != self._preview_ms:
            # FPS сменился (слайдер или лимит батареи) — перепланируем.
            self._preview_ms = interval
            GLib.timeout_add(interval, self._tick_preview)
            return False
        return True

    def _tick_status(self) -> bool:
        if self._closing:
            return False
        st = self.pipeline.status()
        dur = float(st.get("duration") or 0.0)
        pos = float(st.get("position") or 0.0)

        err = st.get("error") or ""
        if err and err != self._last_error:
            self._last_error = err
            self.show_toast(err, 5000)
        elif not err:
            self._last_error = ""

        fps = float(st.get("fps") or 0.0)
        self.fps_label.set_text(f"{fps:.0f} fps" if fps > 0 else "— fps")
        decode = st.get("decode") or ""
        detail = st.get("detail") or ""
        tip = ""
        if decode == "cache":
            tip = tr("Декодер: {mode}", mode=tr("кэш кадров"))
        elif decode:
            mode = "VAAPI" if decode == "vaapi" else tr("программный")
            tip = tr("Декодер: {mode}", mode=mode)
        if detail:
            tip += ("\n" if tip else "") + detail
        self.fps_label.set_tooltip_text(tip or None)

        cstate = st.get("cache_state") or ""
        if cstate == "building":
            pct = int(st.get("cache_percent") or 0)
            self.cache_label.set_text(tr("Кэш {p}%", p=pct))
            self.cache_label.set_tooltip_text(
                tr("Готово {done} из {total} кадров",
                   done=st.get("cache_done", 0), total=st.get("cache_total", 0)))
            self.cache_label.set_visible(True)
        elif cstate == "ready" and st.get("cached"):
            self.cache_label.set_text(tr("КЭШ"))
            self.cache_label.set_tooltip_text(detail or tr("Готовые кадры с диска"))
            self.cache_label.set_visible(True)
        elif cstate == "error":
            self.cache_label.set_text(tr("Кэш: ошибка"))
            self.cache_label.set_tooltip_text(st.get("cache_error") or "")
            self.cache_label.set_visible(True)
            err = st.get("cache_error") or ""
            if err and err != self._last_cache_error:
                self._last_cache_error = err
                self.show_toast(tr("Кэш: {err}", err=err), 6000)
        else:
            self.cache_label.set_visible(False)
            if cstate != "error":
                self._last_cache_error = ""

        live_kind = self.settings.source_kind in ("demo", "camera")
        self.live_label.set_visible(live_kind)
        if live_kind:
            self.live_label.set_text("● LIVE")
            self.live_label.remove_css_class("error")
            self.live_label.add_css_class("value")

        if abs(dur - self._duration) > 0.5 or (dur <= 0 < self._duration):
            self._duration = dur
            self.pos_adj.set_upper(max(1.0, dur))
            self.pos_scale.set_sensitive(dur > 0)
            self.dur_label.set_text(f"/ {human_time(dur)}" if dur > 0 else "/ --:--")
            if dur <= 0:
                self.pos_adj.set_value(0)

        if dur > 0 and time.monotonic() - self._seek_hold > 0.8:
            self.pos_adj.set_value(min(pos, dur))
        self.time_label.set_text("LIVE" if dur <= 0 and live_kind else human_time(pos))

        try:
            self.panel.set_grid(int(st.get("cols") or 0),
                                int(st.get("rows") or 0),
                                float(self.settings.fps))
        except Exception:
            pass
        now = time.monotonic()
        if now - self._power_at > 5.0:
            self._power_at = now
            try:
                text = power.describe(self.settings)
                if self.pipeline.power_limited:
                    text += tr(" (применено)")
                self.power_label.set_text(text)
                self._update_power_hint()
            except Exception:
                pass
        return True

    def _update_power_hint(self) -> None:
        """Подсказать у выбора разрешения, что полотно ужато питанием.

        Иначе выбор 1600×900/1920×1080 на батарее выглядит как «не работает»:
        значение меняется, а рендер остаётся 1280×720.
        """
        text = ""
        if self.pipeline.power_limited:
            text = tr("Батарея: полотно ограничено до {w}×{h}. Отключите оптимизацию в настройках.",
                      w=power.BATTERY_CANVAS_W, h=power.BATTERY_CANVAS_H)
        try:
            self.panel.set_canvas_hint(text)
        except Exception:
            pass

    def _greet(self) -> bool:
        if self._closing:
            return False
        if self.settings.source_kind == "demo" and not self.settings.source:
            self.show_toast(tr("Перетащите видео или картинку в окно — "
                               "или нажмите «Открыть»"), 4200)
        return False

    # ------------------------------------------------------------------
    # тосты
    # ------------------------------------------------------------------
    def show_toast(self, text: str, ms: int = 3200) -> None:
        if self._closing or not text:
            return
        if self._toast_id:
            GLib.source_remove(self._toast_id)
            self._toast_id = 0
        self.toast.set_text(text)
        self.toast.set_visible(True)
        self._toast_id = GLib.timeout_add(ms, self._hide_toast)

    def _hide_toast(self) -> bool:
        self._toast_id = 0
        self.toast.set_visible(False)
        return False

    # ------------------------------------------------------------------
    # пресеты
    # ------------------------------------------------------------------
    def _apply_preset_name(self, name: str) -> None:
        try:
            preset = apply_preset(self.settings, name)
        except KeyError:
            return
        self._copy_into(preset)
        self._presets_popover.popdown()
        self.show_toast(tr("Пресет «{name}»", name=name))

    def _load_preset_file(self, path: Path) -> None:
        try:
            preset = load_user_preset(path)
        except Exception:
            self.show_toast(tr("Не удалось прочитать пресет"))
            return
        self._copy_into(preset)
        self._presets_popover.popdown()
        self.show_toast(tr("Пресет «{name}»", name=preset.preset_name or path.stem))

    def _copy_into(self, other: Settings) -> None:
        for f in dataclasses.fields(Settings):
            setattr(self.settings, f.name, getattr(other, f.name))
        self.pipeline.configure(self.settings)
        self._schedule_autosave()
        self.panel.sync()
        self._update_source_label()
        self._sync_play_icon()
        self._duration = -1.0

    def _save_preset_dialog(self) -> None:
        self._presets_popover.popdown()
        self._prompt(tr("Название пресета"), self.settings.preset_name or tr("Мой пресет"),
                     self._save_preset_named)

    def _save_preset_named(self, name: str) -> None:
        if not name:
            return
        self.settings.preset_name = name
        try:
            save_user_preset(self.settings, name)
        except Exception as exc:
            self.show_toast(tr("Не удалось сохранить: {exc}", exc=exc))
            return
        self._fill_presets()
        self.show_toast(tr("Пресет «{name}» сохранён", name=name))

    def _delete_preset(self, path: Path) -> None:
        try:
            path.unlink()
        except Exception:
            self.show_toast(tr("Не удалось удалить пресет"))
            return
        self._fill_presets()
        self.show_toast(tr("Пресет удалён"))

    # ------------------------------------------------------------------
    # диалоги
    # ------------------------------------------------------------------
    def _prompt(self, title: str, initial: str, on_ok) -> None:
        win = Gtk.Window(title=title, transient_for=self, modal=True)
        win.set_default_size(380, -1)
        win.add_css_class("dialog")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)
        win.set_child(box)

        entry = Gtk.Entry(text=initial)
        entry.set_activates_default(True)
        box.append(entry)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.set_halign(Gtk.Align.END)
        cancel = Gtk.Button(label=tr("Отмена"))
        cancel.connect("clicked", lambda _b: win.close())
        ok = Gtk.Button(label="OK")
        ok.add_css_class("suggested-action")
        ok.set_receives_default(True)

        def accept():
            text = entry.get_text().strip()
            win.close()
            on_ok(text)

        ok.connect("clicked", lambda _b: accept())
        entry.connect("activate", lambda _e: accept())
        row.append(cancel)
        row.append(ok)
        box.append(row)
        win.present()
        entry.grab_focus()

    def _open_export(self) -> None:
        dialog = ExportDialog(self, self.settings)
        dialog.present()

    # ------------------------------------------------------------------
    # обои и кадры
    # ------------------------------------------------------------------
    def _grab(self) -> np.ndarray | None:
        frame = self.pipeline.grab()
        if frame is None:
            self.show_toast(tr("Кадр ещё не готов"))
        return frame

    def _set_still_wallpaper(self) -> None:
        frame = self._grab()
        if frame is None:
            return
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path = CACHE_DIR / "wallpaper_frame.jpg"
        try:
            save_frame(frame, path, quality=94)
        except Exception as exc:
            self.show_toast(tr("Не удалось сохранить кадр: {exc}", exc=exc))
            return
        prev = save_current_wallpaper()
        ok, msg = set_wallpaper(path, "zoom")
        if ok and prev:
            self._prev_wallpaper = prev
        self._still_active = bool(ok)
        self._wallpaper_popover.popdown()
        self.show_toast(msg)

    def _restore_wallpaper(self) -> None:
        if not self._prev_wallpaper:
            self.show_toast(tr("Прежние обои не сохранены"))
            return
        restore_wallpaper(self._prev_wallpaper)
        self._still_active = False
        self._wallpaper_popover.popdown()
        self.show_toast(tr("Прежние обои восстановлены"))

    def _refresh_wallpaper(self) -> None:
        """Сразу применить настройки к обоям — без перезапуска приложения."""
        self._wallpaper_popover.popdown()
        if self._autosave_id:
            GLib.source_remove(self._autosave_id)
            self._autosave_id = 0
        try:
            self._save_settings()
        except Exception:
            pass
        pid = self._desk_pid()
        if pid:
            if live.request_reload(pid):
                self.show_toast(tr("Обои обновлены"))
            else:
                self.show_toast(tr("Не удалось обновить обои: процесс не отвечает"),
                                5000)
            return
        if self._still_active:
            # Статичные обои тоже можно пересобрать из текущего кадра.
            self._set_still_wallpaper()
            return
        self.show_toast(tr("Живые обои не запущены: включите их в меню «Обои»"))

    def _desk_pid(self) -> int | None:
        """PID живого слоя обоев: своего процесса или найденного в фоне."""
        proc = self._desk_proc
        if proc is not None:
            if proc.poll() is None:
                return proc.pid
            self._desk_proc = None
        return live.running()

    def _desk_alive(self) -> bool:
        return self._desk_pid() is not None

    def _adopt_live(self) -> bool:
        """Подхватить обои, оставшиеся работать после закрытия GUI."""
        if self._closing:
            return False
        self._ensure_autostart()
        if self._desk_alive():
            self.live_btn.set_label(tr("Остановить живые обои"))
            self._apply_playing()
            if not self._live_timer:
                self._live_timer = GLib.timeout_add(1500, self._tick_live)
        return False

    def _ensure_autostart(self) -> None:
        """Старые записи вели в полноэкранное окно — переписываем на слой X11."""
        if not live.autostart_enabled():
            return
        try:
            root = Path(__file__).resolve().parents[2]
            live.write_autostart(sys.executable, root, self._config_path)
        except Exception:
            pass

    def _toggle_live(self) -> None:
        if self._desk_alive():
            self._stop_live()
            return
        try:
            self._save_settings()
        except Exception:
            pass
        root = Path(__file__).resolve().parents[2]
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        log = CACHE_DIR / "desktop-layer.log"
        cmd = [sys.executable, "-m", "ascii_wall", "--desktop-proto"]
        if self._config_path:
            cmd += ["--config", str(self._config_path)]
        try:
            with open(log, "ab") as fh:
                self._desk_proc = subprocess.Popen(
                    cmd, cwd=str(root), stdout=fh, stderr=fh,
                    start_new_session=True)
        except Exception as exc:
            self.show_toast(tr("Не удалось запустить слой обоев: {exc}", exc=exc), 6000)
            return
        # PID-файл нужен сразу: GUI может закрыться раньше, чем слой
        # успеет сам записать свой PID.
        try:
            live.claim(self._desk_proc.pid)
        except Exception:
            pass
        # Обои рисует отдельный процесс, но предпросмотр в окне остаётся
        # живым: иначе он замирает на последнем кадре или остаётся чёрным.
        self._apply_playing()
        self.live_btn.set_label(tr("Остановить живые обои"))
        self._wallpaper_popover.popdown()
        self.show_toast(tr("Живые обои включены: слой под окнами, иконки работают"), 5000)
        if self._live_timer:
            GLib.source_remove(self._live_timer)
        self._live_timer = GLib.timeout_add(1000, self._tick_live)

    def _tick_live(self) -> bool:
        if self._closing:
            self._live_timer = 0
            return False
        if self._desk_alive():
            return True
        self._live_timer = 0
        self._desk_proc = None
        live.release()
        self._apply_playing()
        self.live_btn.set_label(tr("Включить живые обои"))
        err = ""
        try:
            text = (CACHE_DIR / "desktop-layer.log").read_text(errors="replace")
            lines = [ln for ln in text.strip().splitlines() if ln.strip()]
            err = lines[-1] if lines else ""
        except Exception:
            pass
        self.show_toast(tr("Слой обоев остановился. {err}", err=err).strip(), 7000)
        return False

    def _stop_live(self, quiet: bool = False) -> None:
        if self._live_timer:
            GLib.source_remove(self._live_timer)
            self._live_timer = 0
        proc = self._desk_proc
        pid = self._desk_pid()
        self._desk_proc = None
        target = None
        if proc is not None and proc.poll() is None:
            target = proc.pid
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        elif pid is not None:
            target = pid
            live.stop(pid)
        if target is not None:
            live.release(target)
        if not self._closing:
            self._apply_playing()
        self.live_btn.set_label(tr("Включить живые обои"))
        if not quiet:
            self.show_toast(tr("Живые обои выключены"))

    def apply_battery(self, enabled: bool) -> None:
        self.settings.battery_saver = bool(enabled)
        self.pipeline.configure(self.settings)
        try:
            self._save_settings()
        except Exception:
            pass
        self._power_at = 0.0
        self.power_label.set_text(power.describe(self.settings))
        self._update_power_hint()
        if enabled:
            self.show_toast(tr("На батарее: до 1280×720 и 12 fps"))
        else:
            self.show_toast(tr("Ограничения на батарее выключены"))

    def apply_autostart(self, enabled: bool) -> None:
        try:
            if enabled:
                root = Path(__file__).resolve().parents[2]
                live.write_autostart(sys.executable, root, self._config_path)
                self.show_toast(tr("Обои будут запускаться при входе как слой X11"))
            else:
                live.remove_autostart()
                self.show_toast(tr("Автозапуск выключен"))
        except Exception as exc:
            self.show_toast(tr("Автозапуск: {exc}", exc=exc), 5000)

    def open_settings(self) -> None:
        try:
            self._wallpaper_popover.popdown()
        except Exception:
            pass
        SettingsDialog(self).present()

    def _save_frame_dialog(self) -> None:
        frame = self._grab()
        if frame is None:
            return
        self._wallpaper_popover.popdown()
        dialog = Gtk.FileDialog(title=tr("Сохранить кадр"))
        dialog.set_initial_name("ascii-frame.png")
        dialog.save(self, None, self._on_save_frame, frame)

    def _on_save_frame(self, dialog: Gtk.FileDialog, result, frame) -> None:
        try:
            gfile = dialog.save_finish(result)
        except GLib.Error:
            return
        if gfile is None or not gfile.get_path():
            return
        path = gfile.get_path()
        if not Path(path).suffix:
            path += ".png"
        try:
            save_frame(frame, path)
        except Exception as exc:
            self.show_toast(tr("Не удалось сохранить: {exc}", exc=exc))
            return
        self.show_toast(tr("Сохранено: {name}", name=Path(path).name))

    # ------------------------------------------------------------------
    # drag & drop
    # ------------------------------------------------------------------
    def _on_drop(self, _target, value, _x, _y) -> bool:
        try:
            files = value.get_files()
        except Exception:
            return False
        if not files:
            return False
        path = files[0].get_path()
        if not path:
            self.show_toast(tr("Поддерживаются только локальные файлы"))
            return False
        suffix = Path(path).suffix.lower()
        if suffix in IMAGE_EXT:
            self._open_image_path(path)
            return True
        self._open_video_path(path)
        return True

    # ------------------------------------------------------------------
    # полноэкранный режим
    # ------------------------------------------------------------------
    def _toggle_fullscreen(self) -> None:
        if self.is_fullscreen():
            self.unfullscreen()
        else:
            self.fullscreen()
        # notify::fullscreen на X11 приходит не всегда — обновляем
        # оформление сами, с небольшой задержкой на смену состояния.
        GLib.timeout_add(150, self._apply_chrome)

    def _enter_fullscreen(self) -> bool:
        self.fullscreen()
        # На X11/Wayland notify::fullscreen иногда приходит до фактической
        # смены состояния — подстраховываемся отложенной проверкой.
        GLib.timeout_add(150, self._apply_chrome)
        return False

    def _apply_chrome(self) -> bool:
        full = self.is_fullscreen()
        self.header.set_visible(not full)
        self.panel.set_visible(not full and self.panel_btn.get_active())
        self.playbar.set_visible(not full)
        return False

    def _on_fullscreen_changed(self, *_args) -> None:
        self._apply_chrome()
        if self.is_fullscreen():
            self.show_toast(tr("F11 или Esc — вернуться в настройки"), 2600)

    def _on_visible_changed(self, *_args) -> None:
        """Свёрнутое окно не должно жечь CPU на рендер 24 fps."""
        if self._closing:
            return
        self._apply_playing()

    # ------------------------------------------------------------------
    # клавиатура и закрытие
    # ------------------------------------------------------------------
    def _on_key(self, _ctrl, keyval, _code, state) -> bool:
        name = Gdk.keyval_name(keyval) or ""
        if state & Gdk.ModifierType.CONTROL_MASK:
            key = name.lower()
            if key == "o":
                self.open_any()
                return True
            if key == "e":
                self._open_export()
                return True
            if key == "comma":
                self.open_settings()
                return True
            if key == "s":
                self._save_frame_dialog()
                return True
            if key == "q":
                self.close()
                return True
            if key == "f":
                self._toggle_fullscreen()
                return True
            return False
        focus = self.get_focus()
        if isinstance(focus, (Gtk.Entry, Gtk.Text, Gtk.SpinButton, Gtk.DropDown)):
            return False
        if name == "F11":
            self._toggle_fullscreen()
            return True
        if name == "space":
            self._toggle_play()
            return True
        if name == "Escape":
            if self.is_fullscreen():
                self.unfullscreen()
                GLib.timeout_add(150, self._apply_chrome)
                return True
            if not self.header.get_visible():
                self._apply_chrome()
                return True
            if not self.panel_btn.get_active():
                self.panel_btn.set_active(True)
                return True
        return False

    def _on_close(self, *_args) -> bool:
        self._closing = True
        if self._live_timer:
            GLib.source_remove(self._live_timer)
            self._live_timer = 0
        # Живой слой обоев — отдельный процесс: закрытие окна настроек
        # не должно его останавливать. Он остаётся в фоне и продолжает
        # читать config.json; при следующем запуске GUI его подхватит.
        self._desk_proc = None
        try:
            self._save_settings()
        except Exception:
            pass
        try:
            self.pipeline.close()
        except Exception:
            pass
        return False


# ---------------------------------------------------------------------------
class AsciiWallApp(Gtk.Application):
    def __init__(self, settings: Settings, fullscreen: bool = False,
                 config_path: Path | None = None):
        super().__init__(application_id="io.github.ascii_wall",
                         flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.settings = settings
        self.start_fullscreen = fullscreen
        self.config_path = config_path
        self.window: MainWindow | None = None

    def do_activate(self) -> None:  # noqa: N802
        i18n.configure(self.settings.language)
        load_css()
        if self.window is None:
            self.window = MainWindow(self, self.settings, self.start_fullscreen,
                                     self.config_path)
        self.window.present()


def run_app(settings: Settings, fullscreen: bool = False,
            config_path: Path | None = None) -> int:
    i18n.configure(settings.language)
    # Полотно больше экрана всё равно не видно — не тратим на него CPU.
    cap_canvas_to_display(settings)
    app = AsciiWallApp(settings, fullscreen, config_path)
    return app.run([])
