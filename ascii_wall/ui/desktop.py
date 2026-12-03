"""Прототип слоя обоев: окно-рабочий стол поверх статичной картинки.

Окно получает X11-подсказки `_NET_WM_WINDOW_TYPE_DESKTOP`, живёт под всеми
обычными окнами, но под иконками рабочего стола DING, и не перехватывает
клики (пустая input-форма). Настройки обоев GNOME не меняются: выключили
процесс — вернулась обычная картинка.

Управление из терминала:
    kill -HUP  <pid>   сразу перечитать config.json
    kill -USR1 <pid>   включить/выключить «сквозные» клики
    kill -USR2 <pid>   пауза/продолжить рендер
    kill -TERM <pid>   выйти
"""

from __future__ import annotations

import os
import signal
import sys

from gi.repository import Gdk, GdkX11, Gio, GLib, Gtk

from .. import i18n, live, power
from ..caption import should_show_status
from ..i18n import tr
from ..desktop_backend import DesktopBackend, select_backend
from ..pipeline import Pipeline
from ..settings import CONFIG_FILE, Settings
from .preview import Preview
from .screen import cap_canvas_to_display


def _screen_bbox() -> tuple[int, int, int, int]:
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
        mon = monitors.get_item(i)
        geo = mon.get_geometry()
        x0 = min(x0, geo.x)
        y0 = min(y0, geo.y)
        x1 = max(x1, geo.x + geo.width)
        y1 = max(y1, geo.y + geo.height)
    if x1 <= x0 or y1 <= y0:
        return fallback
    return x0, y0, x1 - x0, y1 - y0


def _target_geometry(backend: DesktopBackend) -> tuple[int, int, int, int]:
    """Куда цеплять окно обоев: рабочая область внутри общего экрана."""
    sx, sy, sw, sh = _screen_bbox()
    wa = backend.work_area()
    if wa:
        wx, wy, ww, wh = wa
        x0, y0 = max(sx, wx), max(sy, wy)
        x1, y1 = min(sx + sw, wx + ww), min(sy + sh, wy + wh)
        if x1 > x0 and y1 > y0:
            return x0, y0, x1 - x0, y1 - y0
    return sx, sy, sw, sh


def _surface_xid(window: Gtk.Window) -> int:
    surface = window.get_surface()
    if surface is None or not isinstance(surface, GdkX11.X11Surface):
        return 0
    try:
        return int(GdkX11.X11Surface.get_xid(surface))
    except Exception:
        return 0


def _config_stamp(path) -> tuple[int, int, int] | None:
    """Отпечаток файла настроек: mtime в наносекундах, размер и inode.

    Одного `st_mtime` во float недостаточно: две быстрые атомарные
    записи могут дать одинаковое значение, и слой обоев пропустит
    обновление.
    """
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino)


class WallpaperWindow(Gtk.ApplicationWindow):
    def __init__(self, app: Gtk.Application, settings: Settings,
                 click_through: bool = True, config_path=None,
                 show_status: bool | None = None,
                 backend: DesktopBackend | None = None):
        super().__init__(application=app, title=tr("ASCII-обои"))
        self.settings = settings
        self.backend = backend or select_backend()
        self.pipeline = Pipeline(settings)
        self.show_status = show_status
        self._config_path = config_path
        self._cfg_stamp = _config_stamp(config_path) if config_path is not None else None
        self.set_decorated(False)
        self.set_resizable(False)

        self._geo = _target_geometry(self.backend)
        self.set_default_size(max(320, self._geo[2]), max(200, self._geo[3]))
        self.view = Preview(self.pipeline, cover=True)
        self.set_child(self.view)

        self._xid = 0
        self._click_through = click_through
        self._tick_id = 0
        self._tick_ms = 0
        self._guard_id = 0
        self._cfg_id = 0
        self._cover_id = 0
        self._covered = False
        self._user_paused = False
        self._closing = False

    # ------------------------------------------------------------------
    def start(self) -> bool:
        """Создать X-окно, повесить подсказки и показать его."""
        self.realize()
        xid = _surface_xid(self)
        if not xid:
            print("Не удалось получить XID окна", file=sys.stderr)
            return False
        self._xid = xid
        # PID-файл переживает закрытие GUI: по нему окно настроек снова
        # находит фоновые обои и может их обновить или остановить.
        try:
            live.claim()
        except OSError:
            pass

        ok = self.backend.attach(xid)
        x, y, w, h = self._geo
        print(f"desktop-окно: xid=0x{xid:x}  экран={w}x{h}  подсказки={'да' if ok else 'нет'}",
              flush=True)
        print(f"питание: {power.describe(self.settings)}", flush=True)
        self.present()

        GLib.timeout_add(120, self._after_map)
        return True

    def _after_map(self) -> bool:
        xid = _surface_xid(self) or self._xid
        self._xid = xid
        # WM_HINTS GTK выставляет при показе — перекрываем уже после map.
        self.backend.attach(xid)
        self.backend.set_focusable(xid, False)
        self.backend.set_click_through(xid, self._click_through)
        self.backend.move_resize(xid, *self._geo)
        print(f"клики сквозь окно: {'да' if self._click_through else 'нет'}",
              flush=True)
        self._tick_ms = self._tick_interval()
        self._tick_id = GLib.timeout_add(self._tick_ms, self._tick)
        self._guard_id = GLib.timeout_add_seconds(2, self._guard_geometry)
        self._cover_id = GLib.timeout_add_seconds(3, self._check_covered)
        if self._config_path is not None:
            self._cfg_id = GLib.timeout_add(1000, self._watch_config)
        return False

    # ------------------------------------------------------------------
    def _watch_config(self) -> bool:
        """GUI пишет config.json — подхватываем изменения на лету."""
        if self._closing or self._config_path is None:
            return False
        stamp = _config_stamp(self._config_path)
        if stamp is None:
            return True
        if stamp == self._cfg_stamp:
            return True
        try:
            fresh = Settings.try_load(self._config_path)
        except Exception:
            fresh = None
        if fresh is None:
            # Файл мог читаться в момент замены/записи. Не трогаем текущие
            # настройки и повторим на следующем тике.
            return True
        self._cfg_stamp = stamp
        i18n.configure(fresh.language)
        cap_canvas_to_display(fresh)
        # None — не трогаем подпись из config.json: она общая с окном
        # настроек и по умолчанию показывается и на обоях.
        if self.show_status is not None:
            fresh.status = bool(self.show_status)
        self.settings = fresh
        self.pipeline.configure(fresh)
        print("настройки обновлены из config.json", flush=True)
        return True

    def _reload_config(self) -> bool:
        """Принудительное обновление по SIGHUP, даже если mtime не изменился."""
        if self._closing:
            return False
        if self._config_path is not None:
            self._cfg_stamp = None
            self._watch_config()
        print("обои обновлены по запросу", flush=True)
        return True

    # ------------------------------------------------------------------
    def _tick_interval(self) -> int:
        """Обновлять окно с частотой реального рендера, а не 62 раза в секунду."""
        fps = max(1, int(self.pipeline.settings.fps or 24))
        return max(8, int(round(1000.0 / fps)))

    def _tick(self) -> bool:
        if self._closing:
            return False
        self.view.refresh()
        interval = self._tick_interval()
        if interval != self._tick_ms:
            self._tick_ms = interval
            self._tick_id = GLib.timeout_add(interval, self._tick)
            return False
        return True

    def _guard_geometry(self) -> bool:
        """Держим окно в рабочей области: панель/док могут менять её на лету."""
        if self._closing:
            return False
        target = _target_geometry(self.backend)
        if target != self._geo:
            self._geo = target
            self.backend.move_resize(self._xid, *target)
            print(f"рабочая область изменилась: {target[2]}x{target[3]}+{target[0]}+{target[1]}",
                  flush=True)
            return True
        geo = self.backend.get_geometry(self._xid)
        if geo is None:
            return True
        x, y, w, h = geo
        tx, ty, tw, th = target
        if (w, h) != (tw, th) or (x, y) != (tx, ty):
            self.backend.move_resize(self._xid, tx, ty, tw, th)
            print(f"геометрия дотянута: {w}x{h} -> {tw}x{th}", flush=True)
        if os.environ.get("ASCII_WALL_DEBUG"):
            st = self.pipeline.status()
            print(f"render {st['fps']:.1f} fps  {st['cols']}x{st['rows']}  "
                  f"pos {st['position']:.1f}s  {st['error'] or ''}".rstrip(), flush=True)
        return True

    # ------------------------------------------------------------------
    def _toggle_click_through(self) -> bool:
        self._click_through = not self._click_through
        self.backend.set_click_through(self._xid, self._click_through)
        print(f"клики сквозь окно: {'да' if self._click_through else 'нет'}",
              flush=True)
        return True

    def _toggle_pause(self) -> bool:
        self._user_paused = not self._user_paused
        self._sync_playing()
        print("рендер:", "на паузе" if self._user_paused else "продолжен", flush=True)
        return True

    def _sync_playing(self) -> None:
        playing = not self._user_paused and not self._covered
        self.pipeline.set_playing(playing)

    def _check_covered(self) -> bool:
        """Окно на весь экран => обои не видны, рендер можно остановить."""
        if self._closing:
            return False
        covered = (self.settings.pause_when_covered
                   and self.backend.covered_by_window(self._xid))
        if covered != self._covered:
            self._covered = covered
            self._sync_playing()
            print("обои скрыты окном" if covered else "обои снова видны", flush=True)
        return True

    def _quit(self) -> bool:
        self.shutdown()
        app = self.get_application()
        if app is not None:
            app.quit()
        return False

    def shutdown(self) -> None:
        if self._closing:
            return
        self._closing = True
        live.release(os.getpid())
        for sid in (self._tick_id, self._guard_id, self._cfg_id, self._cover_id):
            if sid:
                GLib.source_remove(sid)
        self._tick_id = self._guard_id = self._cfg_id = self._cover_id = 0
        try:
            self.pipeline.close()
        except Exception:
            pass

    def on_close_request(self, *_args) -> bool:
        self.shutdown()
        return False


class DesktopApp(Gtk.Application):
    def __init__(self, settings: Settings, click_through: bool = True,
                 config_path=None, show_status: bool | None = None,
                 backend: DesktopBackend | None = None):
        super().__init__(application_id="io.github.ascii_wall.desktop",
                         flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.settings = settings
        self.click_through = click_through
        self.config_path = config_path
        self.show_status = show_status
        self.backend = backend or select_backend()
        self.win: WallpaperWindow | None = None

    def do_activate(self) -> None:  # noqa: N802
        if self.win is None:
            self.win = WallpaperWindow(
                self, self.settings, self.click_through,
                config_path=self.config_path, show_status=self.show_status,
                backend=self.backend)
            self.win.connect("close-request", self.win.on_close_request)
            if not self.win.start():
                self.quit()
                return
            for sig, cb in ((signal.SIGUSR1, self.win._toggle_click_through),
                            (signal.SIGUSR2, self.win._toggle_pause),
                            (getattr(signal, "SIGHUP", signal.SIGTERM),
                             self.win._reload_config),
                            (signal.SIGTERM, self.win._quit),
                            (signal.SIGINT, self.win._quit)):
                GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, cb)
        else:
            self.win.present()


def run_desktop(settings: Settings, click_through: bool = True,
                show_status: bool | None = None, config_path=None,
                backend: DesktopBackend | None = None) -> int:
    i18n.configure(settings.language)
    backend = backend or select_backend()
    if not backend.is_available():
        print(backend.unsupported_reason, file=sys.stderr)
        return 3
    # Один слой на пользователя: автозапуск и ручной запуск не должны
    # создавать два конкурирующих desktop-окна. Блокировка атомарна и
    # снимается ядром автоматически, даже при аварийном завершении.
    if not live.acquire_lock():
        other = live.running()
        if other is not None:
            print(f"Слой обоев уже запущен (PID {other}).", file=sys.stderr)
        else:
            print("Слой обоев уже запускается.", file=sys.stderr)
        return 0
    try:
        other = live.claim_if_free()
    except OSError as exc:
        print(f"Не удалось записать PID обоев: {exc}", file=sys.stderr)
        other = None
    if other is not None:
        print(f"Слой обоев уже запущен (PID {other}).", file=sys.stderr)
        live.release_lock()
        return 0
    # До установки обработчика GLib сигнал обновления не должен убивать
    # процесс, если GUI попросит перечитать настройки слишком рано.
    try:
        signal.signal(getattr(signal, "SIGHUP", signal.SIGTERM), signal.SIG_IGN)
    except (OSError, ValueError):
        pass
    # Подпись общая с окном настроек: если она включена, её видно и на
    # обоях. Флаги --status/--no-status позволяют переопределить это
    # для конкретного запуска.
    settings.status = should_show_status(settings, show_status)
    cap_canvas_to_display(settings)
    app = DesktopApp(settings, click_through, config_path or CONFIG_FILE,
                     show_status, backend=backend)
    try:
        return app.run([])
    finally:
        live.release(os.getpid())
        live.release_lock()
