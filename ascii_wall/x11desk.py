"""X11-подсказки для слоя обоев: desktop-окно и «сквозные» клики.

GTK4 не умеет выставлять `_NET_WM_WINDOW_TYPE_DESKTOP`, поэтому атомы
ставим напрямую через libX11/libXext (ctypes). Внешних утилит вроде
`xprop` или `wmctrl` не требуется.

Модуль безопасен: все вызовы необязательные, ошибки X11 перехватываются
и не роняют приложение. Если сессия не X11, `available()` вернёт False.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import sys

Window = ctypes.c_ulong
Atom = ctypes.c_ulong

XA_ATOM = 4
XA_CARDINAL = 6
XA_WINDOW = 33
PROP_MODE_REPLACE = 0
SHAPE_INPUT = 2
SHAPE_SET = 0
UNSORTED = 0
ALL_DESKTOPS = 0xFFFFFFFF


class XRectangle(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_short),
        ("y", ctypes.c_short),
        ("width", ctypes.c_ushort),
        ("height", ctypes.c_ushort),
    ]


XErrorHandler = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)


def _silent_handler(_display, _event):
    """Глушим нефатальные ошибки X11 (BadMatch и т.п.)."""
    return 0


_SILENT = XErrorHandler(_silent_handler)


class _X11:
    def __init__(self) -> None:
        self.x11 = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
        self.xext = ctypes.CDLL(ctypes.util.find_library("Xext") or "libXext.so.6")
        self.dpy: int | None = None
        self._shape_ok: bool | None = None

        x11 = self.x11
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x11.XCloseDisplay.restype = ctypes.c_int
        x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x11.XInternAtom.restype = Atom
        x11.XChangeProperty.argtypes = [
            ctypes.c_void_p, Window, Atom, Atom, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_int,
        ]
        x11.XChangeProperty.restype = ctypes.c_int
        x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x11.XSync.restype = ctypes.c_int
        x11.XFlush.argtypes = [ctypes.c_void_p]
        x11.XFlush.restype = ctypes.c_int
        x11.XMoveResizeWindow.argtypes = [
            ctypes.c_void_p, Window, ctypes.c_int, ctypes.c_int,
            ctypes.c_uint, ctypes.c_uint,
        ]
        x11.XMoveResizeWindow.restype = ctypes.c_int
        x11.XGetGeometry.argtypes = [
            ctypes.c_void_p, Window, ctypes.POINTER(Window),
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint),
        ]
        x11.XGetGeometry.restype = ctypes.c_int
        x11.XGetWindowProperty.argtypes = [
            ctypes.c_void_p, Window, Atom, ctypes.c_long, ctypes.c_long,
            ctypes.c_int, Atom, ctypes.POINTER(Atom),
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)),
        ]
        x11.XGetWindowProperty.restype = ctypes.c_int
        x11.XFree.argtypes = [ctypes.c_void_p]
        x11.XFree.restype = ctypes.c_int
        x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x11.XDefaultRootWindow.restype = Window
        x11.XSetErrorHandler.argtypes = [XErrorHandler]
        x11.XSetErrorHandler.restype = ctypes.c_void_p

        xext = self.xext
        xext.XShapeQueryExtension.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
        ]
        xext.XShapeQueryExtension.restype = ctypes.c_int
        xext.XShapeCombineRectangles.argtypes = [
            ctypes.c_void_p, Window, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.POINTER(XRectangle), ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ]
        xext.XShapeCombineRectangles.restype = None

    # ------------------------------------------------------------------
    def open(self) -> bool:
        if self.dpy is not None:
            return True
        self.dpy = self.x11.XOpenDisplay(None)
        if not self.dpy:
            return False
        # Базовый обработчик: не даём Xlib завершить процесс из-за гонки
        # свойств (GDK при этом ставит свои временные обработчики сверху).
        try:
            self.x11.XSetErrorHandler(_SILENT)
        except Exception:
            pass
        return True

    def atom(self, name: str) -> Atom:
        return self.x11.XInternAtom(self.dpy, name.encode("ascii"), False)

    def set_atoms(self, win: int, prop: str, values: list[Atom]) -> None:
        arr = (Atom * len(values))(*values)
        self.x11.XChangeProperty(
            self.dpy, Window(win), self.atom(prop), XA_ATOM, 32,
            PROP_MODE_REPLACE, ctypes.cast(arr, ctypes.c_void_p), len(values))
        self.x11.XSync(self.dpy, False)

    def set_cardinal(self, win: int, prop: str, value: int) -> None:
        val = ctypes.c_ulong(value)
        self.x11.XChangeProperty(
            self.dpy, Window(win), self.atom(prop), XA_CARDINAL, 32,
            PROP_MODE_REPLACE, ctypes.byref(val), 1)
        self.x11.XSync(self.dpy, False)

    def shape_available(self) -> bool:
        if self._shape_ok is not None:
            return self._shape_ok
        try:
            ev = ctypes.c_int()
            err = ctypes.c_int()
            self._shape_ok = bool(
                self.xext.XShapeQueryExtension(self.dpy, ctypes.byref(ev), ctypes.byref(err)))
        except Exception:
            self._shape_ok = False
        return bool(self._shape_ok)


_x: _X11 | None = None


def _session_allows_x11() -> bool:
    """Можно ли пытаться открыть X-дисплей в текущей сессии.

    XDG_SESSION_TYPE иногда не выставлен (ручной запуск, старые дистрибутивы),
    но при рабочем DISPLAY X11-слой всё равно доступен. Wayland блокируем
    явно: там нужен другой backend.
    """
    session = os.environ.get("XDG_SESSION_TYPE", "").lower()
    if session == "wayland":
        return False
    if session == "x11":
        return True
    return bool(os.environ.get("DISPLAY"))


def _get() -> _X11 | None:
    global _x
    if not _session_allows_x11():
        return None
    if _x is None:
        try:
            _x = _X11()
        except OSError:
            return None
        if not _x.open():
            return None
    return _x


def available() -> bool:
    """Есть ли живое соединение с X-сервером (сессия X11)."""
    x = _get()
    return bool(x and x.dpy)


def set_desktop_window(xid: int, *, below: bool = True, sticky: bool = True,
                       skip_taskbar: bool = True, skip_pager: bool = True,
                       all_desktops: bool = True) -> bool:
    """Пометить окно как слой рабочего стола.

    * DESKTOP  — Mutter держит его под всеми обычными окнами;
    * BELOW    — на всякий случай, если тип не сработает;
    * STICKY   — окно не пересоздаётся при смене рабочего стола;
    * SKIP_*   — не попадает в Alt+Tab, панель задач, обзор пейджеров.
    """
    x = _get()
    if x is None or not x.dpy:
        return False
    try:
        x.set_atoms(xid, "_NET_WM_WINDOW_TYPE",
                    [x.atom("_NET_WM_WINDOW_TYPE_DESKTOP")])
        states: list[int] = []
        if below:
            states.append(x.atom("_NET_WM_STATE_BELOW"))
        if sticky:
            states.append(x.atom("_NET_WM_STATE_STICKY"))
        if skip_taskbar:
            states.append(x.atom("_NET_WM_STATE_SKIP_TASKBAR"))
        if skip_pager:
            states.append(x.atom("_NET_WM_STATE_SKIP_PAGER"))
        if states:
            x.set_atoms(xid, "_NET_WM_STATE", states)
        if all_desktops:
            x.set_cardinal(xid, "_NET_WM_DESKTOP", ALL_DESKTOPS)
        return True
    except Exception as exc:
        print(f"x11desk: не удалось поставить подсказки: {exc}", file=sys.stderr)
        return False


def set_click_through(xid: int, enabled: bool = True) -> bool:
    """Пустая input-форма: клики проходят мимо окна к иконкам и столу."""
    x = _get()
    if x is None or not x.dpy or not x.shape_available():
        return False
    try:
        if enabled:
            # Ноль прямоугольников = пустая область ввода.
            x.xext.XShapeCombineRectangles(
                x.dpy, Window(xid), SHAPE_INPUT, 0, 0, None, 0, SHAPE_SET, UNSORTED)
        else:
            # Один огромный прямоугольник: X обрежет его по границам окна.
            rect = XRectangle(0, 0, 32767, 32767)
            x.xext.XShapeCombineRectangles(
                x.dpy, Window(xid), SHAPE_INPUT, 0, 0,
                ctypes.byref(rect), 1, SHAPE_SET, UNSORTED)
        x.x11.XSync(x.dpy, False)
        return True
    except Exception:
        return False


def move_resize(xid: int, x0: int, y0: int, width: int, height: int) -> bool:
    """Принудительно задать геометрию.

    Mutter ужимает desktop-окно до рабочей области (полоса панели сверху),
    поэтому после показа окно дотягиваем до полного размера экрана.
    """
    x = _get()
    if x is None or not x.dpy:
        return False
    try:
        x.x11.XMoveResizeWindow(
            x.dpy, Window(xid), int(x0), int(y0), int(width), int(height))
        x.x11.XSync(x.dpy, False)
        return True
    except Exception:
        return False


def get_geometry(xid: int) -> tuple[int, int, int, int] | None:
    """Текущие (x, y, w, h) окна; координаты относительно родителя."""
    x = _get()
    if x is None or not x.dpy:
        return None
    try:
        root = Window()
        gx, gy = ctypes.c_int(), ctypes.c_int()
        w, h = ctypes.c_uint(), ctypes.c_uint()
        border, depth = ctypes.c_uint(), ctypes.c_uint()
        ok = x.x11.XGetGeometry(
            x.dpy, Window(xid), ctypes.byref(root), ctypes.byref(gx),
            ctypes.byref(gy), ctypes.byref(w), ctypes.byref(h),
            ctypes.byref(border), ctypes.byref(depth))
        if not ok:
            return None
        return gx.value, gy.value, w.value, h.value
    except Exception:
        return None


def uint_list(xid: int, prop: str, req_type: int = XA_WINDOW,
              max_items: int = 256) -> list[int]:
    """Прочитать свойство-список (WINDOW/CARDINAL)."""
    x = _get()
    if x is None or not x.dpy:
        return []
    try:
        actual_type = Atom()
        actual_format = ctypes.c_int()
        nitems = ctypes.c_ulong()
        bytes_after = ctypes.c_ulong()
        data = ctypes.POINTER(ctypes.c_ulong)()
        status = x.x11.XGetWindowProperty(
            x.dpy, Window(xid), x.atom(prop), 0, max_items, False, req_type,
            ctypes.byref(actual_type), ctypes.byref(actual_format),
            ctypes.byref(nitems), ctypes.byref(bytes_after), ctypes.byref(data))
        if status != 0 or not data:
            return []
        values = [int(data[i]) for i in range(min(nitems.value, max_items))]
        x.x11.XFree(data)
        return values
    except Exception:
        return []


def covered_by_window(own_xid: int) -> bool:
    """Полностью ли закрыт слой обоев: развёрнутое или полноэкранное окно.

    Пока обои не видно, рендер и декодирование можно остановить — на
    ноутбуке это главная экономия.
    """
    x = _get()
    if x is None or not x.dpy:
        return False
    try:
        root = x.x11.XDefaultRootWindow(x.dpy)
        windows = uint_list(root, "_NET_CLIENT_LIST_STACKING") or \
            uint_list(root, "_NET_CLIENT_LIST")
        full = x.atom("_NET_WM_STATE_FULLSCREEN")
        max_v = x.atom("_NET_WM_STATE_MAXIMIZED_VERT")
        max_h = x.atom("_NET_WM_STATE_MAXIMIZED_HORZ")
        desktop = x.atom("_NET_WM_WINDOW_TYPE_DESKTOP")
        for win in reversed(windows):        # сверху вниз
            if win == own_xid:
                continue
            types = uint_list(win, "_NET_WM_WINDOW_TYPE", req_type=XA_ATOM)
            if types and types[0] == desktop:
                continue
            states = uint_list(win, "_NET_WM_STATE", req_type=XA_ATOM)
            if full in states or (max_v in states and max_h in states):
                return True
        return False
    except Exception:
        return False


def work_area() -> tuple[int, int, int, int] | None:
    """Рабочая область экрана по EWMH: (x, y, w, h).

    Mutter ставит desktop-окно ровно в рабочую область (панель сверху
    вычитается), поэтому целимся туда же — без борьбы с WM.
    """
    x = _get()
    if x is None or not x.dpy:
        return None
    try:
        root = x.x11.XDefaultRootWindow(x.dpy)
        if not root:
            return None
        actual_type = Atom()
        actual_format = ctypes.c_int()
        nitems = ctypes.c_ulong()
        bytes_after = ctypes.c_ulong()
        data = ctypes.POINTER(ctypes.c_ulong)()
        status = x.x11.XGetWindowProperty(
            x.dpy, Window(root), x.atom("_NET_WORKAREA"), 0, 4, False,
            XA_CARDINAL, ctypes.byref(actual_type), ctypes.byref(actual_format),
            ctypes.byref(nitems), ctypes.byref(bytes_after), ctypes.byref(data))
        if status != 0 or nitems.value < 4 or not data:
            return None
        vals = [int(data[i]) for i in range(4)]
        x.x11.XFree(data)
        wx, wy, ww, wh = vals
        if ww <= 0 or wh <= 0:
            return None
        return wx, wy, ww, wh
    except Exception:
        return None


def set_focusable(xid: int, focusable: bool) -> bool:
    """WM_HINTS: окно не должно перехватывать фокус клавиатуры."""
    x = _get()
    if x is None or not x.dpy:
        return False
    try:
        # XWMHints: flags (InputHint=1), input, initial_state, icon_pixmap,
        # icon_window, icon_x, icon_y, icon_mask, window_group
        hints = (ctypes.c_long * 9)(
            1, 1 if focusable else 0, 0, 0, 0, 0, 0, 0, 0)
        x.x11.XChangeProperty(
            x.dpy, Window(xid), x.atom("WM_HINTS"), x.atom("WM_HINTS"), 32,
            PROP_MODE_REPLACE, ctypes.cast(hints, ctypes.c_void_p), 9)
        x.x11.XSync(x.dpy, False)
        return True
    except Exception:
        return False
