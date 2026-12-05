"""Окно библиотеки: плитки сохранённых кэшированных обоев."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

from .. import cache
from ..caption import human_time
from ..i18n import tr

TICK_MS = 80


def _timeval_now() -> GLib.TimeVal:
    now = GLib.get_real_time()
    tv = GLib.TimeVal()
    tv.tv_sec = int(now // 1_000_000)
    tv.tv_usec = int(now % 1_000_000)
    return tv


class AnimatedPreview(Gtk.Picture):
    """Миниатюра: animated GIF, если он есть, иначе статичный JPEG.

    Своих таймеров у плитки нет: окно библиотеки двигает все превью одним
    общим тикером. Так закрытие окна не зависит от десятков GLib-источников.
    """

    def __init__(self, jpg: Path | None, gif: Path | None,
                 width: int = 280, height: int = 158):
        super().__init__()
        self.set_size_request(width, height)
        self.set_content_fit(Gtk.ContentFit.COVER)
        self.add_css_class("library-thumb")
        self._iter = None
        self._next_at = 0.0
        if gif is not None and gif.is_file():
            try:
                animation = GdkPixbuf.PixbufAnimation.new_from_file(str(gif))
                self._iter = animation.get_iter(None)
                self._paint()
                delay = self._delay()
                self._next_at = time.monotonic() + delay / 1000.0
                return
            except Exception:
                self._iter = None
        if jpg is not None and jpg.is_file():
            self.set_filename(str(jpg))

    def _delay(self) -> int:
        if self._iter is None:
            return 100
        try:
            return max(50, int(self._iter.get_delay_time() or 100))
        except Exception:
            return 100

    def _paint(self) -> None:
        if self._iter is None:
            return
        try:
            pixbuf = self._iter.get_pixbuf()
            if pixbuf is not None:
                self.set_paintable(Gdk.Texture.new_for_pixbuf(pixbuf))
        except Exception:
            pass

    def advance(self, now: float | None = None) -> bool:
        """Продвинуть анимацию, если подошло время. Возвращает True, пока
        анимация жива."""
        if self._iter is None:
            return False
        now = time.monotonic() if now is None else now
        if now < self._next_at:
            return True
        try:
            self._iter.advance(_timeval_now())
            self._paint()
            self._next_at = now + self._delay() / 1000.0
        except Exception:
            self._iter = None
            return False
        return True

    def stop(self) -> None:
        self._iter = None


class LibraryWindow(Gtk.Window):
    """Отдельное окно, по духу повторяющее окно настроек приложения."""

    def __init__(self, parent):
        super().__init__(title=tr("Библиотека"), transient_for=parent)
        self.parent = parent
        self.settings = parent.settings
        self.set_default_size(980, 700)
        self.set_destroy_with_parent(True)
        self.add_css_class("dialog")
        self._previews: list[AnimatedPreview] = []
        self._dialogs: list[Gtk.Window] = []
        self._closing = False
        self._notice_id = 0
        self._ticker_id = 0
        self._refresh_token = 0

        header = Gtk.HeaderBar()
        header.set_show_title_buttons(True)
        self.set_titlebar(header)

        add = Gtk.Button(label=tr("Добавить текущие обои…"))
        add.connect("clicked", lambda _b: self._add_current())
        header.pack_start(add)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        root.set_margin_top(14)
        root.set_margin_bottom(14)
        root.set_margin_start(14)
        root.set_margin_end(14)
        self.set_child(root)

        self.notice = Gtk.Label(xalign=0, wrap=True)
        self.notice.add_css_class("infobar")
        self.notice.set_visible(False)
        root.append(self.notice)

        hint = Gtk.Label(
            label=tr("Здесь хранятся версии обоев, которые вы сохранили. "
                     "Каждую можно загрузить, переименовать или удалить."),
            xalign=0, wrap=True)
        hint.add_css_class("hint")
        root.append(hint)

        self.flow = Gtk.FlowBox()
        self.flow.set_selection_mode(Gtk.SelectionMode.NONE)
        self.flow.set_column_spacing(12)
        self.flow.set_row_spacing(12)
        self.flow.set_max_children_per_line(4)
        self.flow.set_min_children_per_line(1)
        self.flow.set_homogeneous(True)
        self.flow.set_valign(Gtk.Align.START)

        self.empty = Gtk.Label(
            label=tr("Пока пусто: нажмите «Добавить текущие обои…»"),
            xalign=0)
        self.empty.add_css_class("hint")

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        scroll.set_child(self.flow)
        root.append(scroll)
        root.append(self.empty)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

        self.connect("close-request", self._on_close)
        self.connect("destroy", self._on_destroy)
        self._ticker_id = GLib.timeout_add(TICK_MS, self._tick)
        self.refresh()

    # ------------------------------------------------------------------
    def notify(self, text: str) -> None:
        if self._closing or not text:
            return
        if self._notice_id:
            try:
                GLib.source_remove(self._notice_id)
            except Exception:
                pass
        self.notice.set_text(text)
        self.notice.set_visible(True)
        self._notice_id = GLib.timeout_add_seconds(4, self._hide_notice)

    def _hide_notice(self) -> bool:
        self._notice_id = 0
        self.notice.set_visible(False)
        return False

    def _tick(self) -> bool:
        try:
            alive = self.get_realized()
        except Exception:
            alive = False
        if self._closing or not alive:
            self._ticker_id = 0
            self._closing = True
            self._refresh_token += 1
            self._stop_previews()
            return False
        now = time.monotonic()
        for preview in list(self._previews):
            preview.advance(now)
        return True

    def _stop_previews(self) -> None:
        for preview in self._previews:
            preview.stop()
        self._previews.clear()

    def refresh(self) -> None:
        if self._closing:
            return
        self._refresh_token += 1
        token = self._refresh_token
        self._stop_previews()
        child = self.flow.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.flow.remove(child)
            child = nxt

        entries = sorted(cache.load_library().values(),
                         key=lambda e: float(e.get("created_at") or 0),
                         reverse=True)
        self.empty.set_visible(not entries)
        self.flow.set_visible(bool(entries))
        if not entries:
            return
        # Предпросмотры могут читать и кодировать файлы. Делаем это в
        # фоновом потоке, а плитки добавляем короткими idle-шагами — окно
        # остаётся отзывчивым и его можно закрыть в любой момент.
        threading.Thread(target=self._prepare_tiles,
                         args=(token, entries),
                         name="library-previews", daemon=True).start()

    def _prepare_tiles(self, token: int, entries: list[dict]) -> None:
        for entry in entries:
            if self._closing or token != self._refresh_token:
                return
            try:
                jpg, gif = cache.entry_preview(entry)
            except Exception:
                jpg, gif = None, None
            GLib.idle_add(self._add_tile, token, entry, jpg, gif)

    def _add_tile(self, token: int, entry: dict, jpg: Path | None,
                  gif: Path | None) -> bool:
        if self._closing or token != self._refresh_token:
            return False
        try:
            self.flow.append(self._make_tile(entry, jpg, gif))
        except Exception:
            pass
        return False

    # ------------------------------------------------------------------
    def _make_tile(self, entry: dict, jpg: Path | None,
                   gif: Path | None) -> Gtk.Widget:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.add_css_class("library-card")
        card.set_size_request(260, -1)

        if jpg is not None or gif is not None:
            preview = AnimatedPreview(jpg, gif)
            self._previews.append(preview)
            card.append(preview)
        else:
            missing = Gtk.Label(label=tr("Нет предпросмотра"))
            missing.set_size_request(260, 158)
            missing.add_css_class("library-meta")
            card.append(missing)

        title = Gtk.Label(label=str(entry.get("name") or "ASCII"), xalign=0)
        title.add_css_class("library-title")
        title.set_ellipsize(3)
        card.append(title)

        source = Path(str(entry.get("source") or "")).name
        duration = human_time(float(entry.get("duration") or 0.0))
        width = int(entry.get("width") or 0)
        height = int(entry.get("height") or 0)
        fps = int(entry.get("fps") or 0)
        meta_text = tr("{name} • {duration} • {w}×{h} • {fps} fps",
                       name=source or "—", duration=duration,
                       w=width, h=height, fps=fps)
        meta = Gtk.Label(label=meta_text, xalign=0)
        meta.add_css_class("library-meta")
        meta.set_ellipsize(3)
        card.append(meta)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        buttons.set_homogeneous(True)
        load = Gtk.Button(label=tr("Загрузить"))
        load.add_css_class("suggested-action")
        load.connect("clicked", lambda _b, e=entry: self._load(e))
        rename = Gtk.Button(label=tr("Переименовать"))
        rename.add_css_class("flat")
        rename.connect("clicked", lambda _b, e=entry: self._rename(e))
        delete = Gtk.Button(icon_name="user-trash-symbolic")
        delete.add_css_class("flat")
        delete.set_tooltip_text(tr("Удалить из библиотеки"))
        delete.connect("clicked", lambda _b, e=entry: self._delete(e))
        buttons.append(load)
        buttons.append(rename)
        buttons.append(delete)
        card.append(buttons)
        return card

    # ------------------------------------------------------------------
    def _add_current(self) -> None:
        if cache.load_cache(self.parent.settings) is None:
            st = self.parent.pipeline.status()
            if st.get("cache_state") == "building":
                self.notify(tr("Кэш ещё готовится: {p}%",
                               p=st.get("cache_percent", 0)))
            else:
                self.notify(tr("Библиотека доступна для видео с готовым кэшем"))
            return
        self.parent._add_to_library(done=self.refresh, parent=self)

    def _load(self, entry: dict) -> None:
        self.parent._load_library_entry(entry)
        self.close()

    def _rename(self, entry: dict) -> None:
        self._prompt(tr("Название обоев"), str(entry.get("name") or ""),
                     lambda name: self._apply_rename(entry, name))

    def _apply_rename(self, entry: dict, name: str) -> None:
        entry_id = str(entry.get("id") or "")
        if not entry_id or not name.strip():
            return
        if cache.rename_library_entry(entry_id, name) is None:
            self.notify(tr("Не удалось переименовать запись"))
            return
        self.refresh()
        self.notify(tr("Запись переименована"))

    def _delete(self, entry: dict) -> None:
        entry_id = str(entry.get("id") or "")
        if not entry_id or not cache.remove_from_library(entry_id):
            self.notify(tr("Не удалось удалить запись"))
            return
        self.refresh()
        self.notify(tr("Запись удалена из библиотеки"))

    def _prompt(self, title: str, initial: str, on_ok) -> None:
        win = Gtk.Window(title=title, transient_for=self, modal=True)
        win.set_default_size(380, -1)
        win.set_destroy_with_parent(True)
        win.add_css_class("dialog")
        self._dialogs.append(win)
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

        def accept() -> None:
            text = entry.get_text().strip()
            win.close()
            on_ok(text)

        def forget(*_args) -> None:
            if win in self._dialogs:
                self._dialogs.remove(win)

        ok.connect("clicked", lambda _b: accept())
        entry.connect("activate", lambda _e: accept())
        win.connect("destroy", forget)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_dialog_key)
        win.add_controller(keys)
        row.append(cancel)
        row.append(ok)
        box.append(row)
        win.present()
        entry.grab_focus()

    def _on_dialog_key(self, _controller, keyval, _keycode, _state) -> bool:
        if keyval == Gdk.KEY_Escape:
            for win in list(self._dialogs):
                win.close()
            return True
        return False

    # ------------------------------------------------------------------
    def _on_key(self, _controller, keyval, _keycode, _state) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    def _on_close(self, *_args) -> bool:
        self._closing = True
        self._refresh_token += 1
        if self._ticker_id:
            try:
                GLib.source_remove(self._ticker_id)
            except Exception:
                pass
            self._ticker_id = 0
        self._stop_previews()
        if self._notice_id:
            try:
                GLib.source_remove(self._notice_id)
            except Exception:
                pass
            self._notice_id = 0
        for win in list(self._dialogs):
            try:
                win.destroy()
            except Exception:
                pass
        self._dialogs.clear()
        return False

    def _on_destroy(self, *_args) -> None:
        if not self._closing:
            self._closing = True
            self._refresh_token += 1
            if self._ticker_id:
                try:
                    GLib.source_remove(self._ticker_id)
                except Exception:
                    pass
                self._ticker_id = 0
            self._stop_previews()
