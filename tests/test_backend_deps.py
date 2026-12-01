"""Backend рабочего стола и проверка зависимостей."""

from __future__ import annotations

import unittest
from unittest import mock

from ascii_wall import deps, x11desk
from ascii_wall.desktop_backend import (
    WaylandBackend,
    X11Backend,
    select_backend,
)


class BackendSelectionTests(unittest.TestCase):
    def test_session_type_selects_backend(self):
        self.assertIsInstance(select_backend("x11"), X11Backend)
        self.assertIsInstance(select_backend("wayland"), WaylandBackend)
        self.assertIsInstance(select_backend(""), X11Backend)

    def test_wayland_is_unavailable_with_clear_reason(self):
        backend = select_backend("wayland")
        self.assertFalse(backend.is_available())
        self.assertFalse(backend.attach(1))
        self.assertIn("X11", backend.unsupported_reason)

    def test_x11_backend_delegates_to_x11desk(self):
        backend = X11Backend()
        with mock.patch.object(x11desk, "available", return_value=True), \
                mock.patch.object(x11desk, "set_desktop_window", return_value=True) as attach, \
                mock.patch.object(x11desk, "set_click_through", return_value=True) as click, \
                mock.patch.object(x11desk, "move_resize", return_value=True) as move, \
                mock.patch.object(x11desk, "get_geometry", return_value=(1, 2, 3, 4)), \
                mock.patch.object(x11desk, "work_area", return_value=(5, 6, 7, 8)), \
                mock.patch.object(x11desk, "covered_by_window", return_value=True):
            self.assertTrue(backend.is_available())
            self.assertTrue(backend.attach(42))
            self.assertTrue(backend.set_click_through(42, True))
            self.assertTrue(backend.move_resize(42, 0, 0, 100, 50))
            self.assertEqual(backend.get_geometry(42), (1, 2, 3, 4))
            self.assertEqual(backend.work_area(), (5, 6, 7, 8))
            self.assertTrue(backend.covered_by_window(42))
        attach.assert_called_once_with(42)
        click.assert_called_once_with(42, True)
        move.assert_called_once_with(42, 0, 0, 100, 50)


class DependencyReportTests(unittest.TestCase):
    def test_report_marks_missing_and_prints_hint(self):
        items = [
            deps.Dependency("ffmpeg", True, ""),
            deps.Dependency("GTK4", False, "apt install python3-gi"),
        ]
        text = deps.format_report(items)
        self.assertIn("[OK  ] ffmpeg", text)
        self.assertIn("[НЕТ ] GTK4", text)
        self.assertIn("python3-gi", text)

    def test_check_dependencies_returns_known_items(self):
        names = {d.name for d in deps.check_dependencies()}
        self.assertIn("ffmpeg", names)
        self.assertIn("GTK4 / PyGObject", names)
        self.assertIn("numpy", names)


if __name__ == "__main__":
    unittest.main()
