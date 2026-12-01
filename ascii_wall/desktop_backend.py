"""Абстракция рабочего стола: X11 сегодня, Wayland — точка расширения.

UI и рендерер не должны знать про libX11 и EWMH. Всё, что нужно слою обоев,
описано в `DesktopBackend`; `X11Backend` — тонкая обёртка над `x11desk`.
Когда появится Wayland-бэкенд, его можно будет добавить без правок окна.
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from typing import Optional

from . import x11desk

Geometry = tuple[int, int, int, int]
Point = Geometry


class DesktopBackend(ABC):
    """Операции, которые слой обоев просит у оконной системы."""

    name = "abstract"

    @abstractmethod
    def is_available(self) -> bool:
        """Можно ли использовать этот backend в текущей сессии."""

    @abstractmethod
    def attach(self, xid: int) -> bool:
        """Сделать окно слоем рабочего стола (desktop-тип, ниже окон)."""

    def detach(self) -> None:
        """Отпустить ресурсы backend при выходе. По умолчанию ничего."""

    @abstractmethod
    def set_focusable(self, xid: int, focusable: bool) -> bool:
        """Не перехватывать фокус клавиатуры."""

    @abstractmethod
    def set_click_through(self, xid: int, enabled: bool) -> bool:
        """Пропускать клики сквозь окно к иконкам и столу."""

    @abstractmethod
    def move_resize(self, xid: int, x: int, y: int, w: int, h: int) -> bool:
        """Принудительно задать геометрию окна."""

    @abstractmethod
    def get_geometry(self, xid: int) -> Optional[Geometry]:
        """Текущая геометрия окна или None."""

    @abstractmethod
    def covered_by_window(self, xid: int) -> bool:
        """Полностью ли окно закрыто развёрнутым/полноэкранным окном."""

    @abstractmethod
    def work_area(self) -> Optional[Geometry]:
        """Рабочая область экрана без панелей/доков."""

    @property
    def unsupported_reason(self) -> str:
        return f"Рабочий стол {self.name} не поддерживается"


class X11Backend(DesktopBackend):
    name = "X11"

    def is_available(self) -> bool:
        return x11desk.available()

    def attach(self, xid: int) -> bool:
        return x11desk.set_desktop_window(xid)

    def set_focusable(self, xid: int, focusable: bool) -> bool:
        return x11desk.set_focusable(xid, focusable)

    def set_click_through(self, xid: int, enabled: bool) -> bool:
        return x11desk.set_click_through(xid, enabled)

    def move_resize(self, xid: int, x: int, y: int, w: int, h: int) -> bool:
        return x11desk.move_resize(xid, x, y, w, h)

    def get_geometry(self, xid: int) -> Optional[Geometry]:
        return x11desk.get_geometry(xid)

    def covered_by_window(self, xid: int) -> bool:
        return x11desk.covered_by_window(xid)

    def work_area(self) -> Optional[Geometry]:
        return x11desk.work_area()


class WaylandBackend(DesktopBackend):
    """Заглушка: единого способа лечь под окна в Wayland пока нет.

    Композиторы (GNOME, KDE, wlroots) решают это по-разному и часто только
    через собственные расширения. Backend существует, чтобы UI мог показать
    понятную причину вместо падения на libX11.
    """

    name = "Wayland"

    def is_available(self) -> bool:
        return False

    @property
    def unsupported_reason(self) -> str:
        return ("Wayland пока не поддерживает слой обоев под окнами. "
                "Запустите сессию X11 (Xorg) или используйте окно предпросмотра.")

    def attach(self, xid: int) -> bool:
        return False

    def set_focusable(self, xid: int, focusable: bool) -> bool:
        return False

    def set_click_through(self, xid: int, enabled: bool) -> bool:
        return False

    def move_resize(self, xid: int, x: int, y: int, w: int, h: int) -> bool:
        return False

    def get_geometry(self, xid: int) -> Optional[Geometry]:
        return None

    def covered_by_window(self, xid: int) -> bool:
        return False

    def work_area(self) -> Optional[Geometry]:
        return None


def session_type() -> str:
    """Тип сессии из окружения (x11 / wayland / пусто)."""
    return os.environ.get("XDG_SESSION_TYPE", "").strip().lower()


def select_backend(session: str | None = None) -> DesktopBackend:
    """Выбрать backend по типу сессии, не трогая реальный X-сервер."""
    kind = (session if session is not None else session_type()).lower()
    if kind == "wayland":
        return WaylandBackend()
    return X11Backend()
