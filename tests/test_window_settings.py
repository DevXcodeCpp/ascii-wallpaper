"""Поведение окна настроек без создания GTK-виджетов.

Проверяем то, из-за чего настройки «применялись через раз»: структурные
правки (разрешение, шрифт, символы) должны сохраняться в config.json, а
предпросмотр должен продолжать рендериться при запущенных обоях.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from ascii_wall.ui.controls import SettingsPanel  # noqa: E402
    from ascii_wall.ui.window import MainWindow  # noqa: E402
except ImportError:  # в чистом окружении без PyGObject тесты UI пропускаем
    SettingsPanel = None
    MainWindow = None

HAS_GTK = MainWindow is not None


def bare_window():
    """«Окно» с нужными полями: методы MainWindow вызываются как функции.

    Экземпляр Gtk.ApplicationWindow без инициализации создать нельзя,
    а для проверки логики достаточно обычного объекта-заглушки.
    """
    win = SimpleNamespace()
    win.settings = mock.Mock()
    win.pipeline = mock.Mock()
    win._closing = False
    win._user_paused = False
    win._autosave_id = 0
    win._cfg_id = 0
    win._save_and_push = mock.Mock()
    win._sync_play_icon = mock.Mock()
    win._schedule_autosave = mock.Mock()
    win._schedule_reconfigure = mock.Mock()
    return win


@unittest.skipUnless(HAS_GTK, "GTK4/PyGObject is not installed")
class SettingsChangeTests(unittest.TestCase):
    def test_structural_change_is_saved_and_reconfigured(self):
        win = bare_window()
        MainWindow._on_setting_change(win, "canvas")
        win._schedule_autosave.assert_called_once_with()
        win._schedule_reconfigure.assert_called_once_with()
        win.pipeline.configure.assert_not_called()

    def test_source_change_is_saved_and_reconfigured(self):
        win = bare_window()
        MainWindow._on_setting_change(win, "fps")
        win._schedule_autosave.assert_called_once_with()
        win._schedule_reconfigure.assert_called_once_with()

    def test_plain_change_is_applied_and_saved(self):
        win = bare_window()
        MainWindow._on_setting_change(win, "brightness")
        win._schedule_autosave.assert_called_once_with()
        win._schedule_reconfigure.assert_not_called()
        win.pipeline.configure.assert_called_once_with(win.settings)

    def test_flush_saves_without_waiting_for_autosave(self):
        win = bare_window()
        win._duration = 1.0
        MainWindow._flush_reconfigure(win)
        win.pipeline.configure.assert_called_once_with(win.settings)
        win._save_and_push.assert_called_once_with()
        self.assertEqual(win._cfg_id, 0)


@unittest.skipUnless(HAS_GTK, "GTK4/PyGObject is not installed")
class PreviewKeepsRunningTests(unittest.TestCase):
    def test_preview_renders_while_desktop_layer_runs(self):
        win = bare_window()
        win.get_visible = mock.Mock(return_value=True)
        MainWindow._apply_playing(win)
        win.pipeline.set_playing.assert_called_once_with(True)

    def test_hidden_window_pauses_preview(self):
        win = bare_window()
        win.get_visible = mock.Mock(return_value=False)
        MainWindow._apply_playing(win)
        win.pipeline.set_playing.assert_called_once_with(False)

    def test_user_pause_wins_over_visibility(self):
        win = bare_window()
        win._user_paused = True
        win.get_visible = mock.Mock(return_value=True)
        MainWindow._apply_playing(win)
        win.pipeline.set_playing.assert_called_once_with(False)


@unittest.skipUnless(HAS_GTK, "GTK4/PyGObject is not installed")
class SaveAndPushTests(unittest.TestCase):
    def test_saves_and_reloads_running_wallpaper(self):
        win = bare_window()
        win._save_settings = mock.Mock()
        win._desk_pid = mock.Mock(return_value=4242)
        from ascii_wall import live
        # request_reload дергает os.kill; подменяем на безопасный мок.
        with mock.patch.object(live, "request_reload", return_value=True) as reload:
            MainWindow._save_and_push(win)
            win._save_settings.assert_called_once_with()
            reload.assert_called_once_with(4242)

    def test_does_not_signal_when_wallpaper_is_stopped(self):
        win = bare_window()
        win._save_settings = mock.Mock()
        win._desk_pid = mock.Mock(return_value=None)
        from ascii_wall import live
        with mock.patch.object(live, "request_reload") as reload:
            MainWindow._save_and_push(win)
            reload.assert_not_called()


@unittest.skipUnless(HAS_GTK, "GTK4/PyGObject is not installed")
class CanvasHintTests(unittest.TestCase):
    def test_hint_is_shown_and_hidden(self):
        panel = SimpleNamespace(_canvas_hint=mock.Mock())
        SettingsPanel.set_canvas_hint(panel, "limited")
        panel._canvas_hint.set_text.assert_called_once_with("limited")
        panel._canvas_hint.set_visible.assert_called_once_with(True)

        SettingsPanel.set_canvas_hint(panel, "")
        panel._canvas_hint.set_visible.assert_called_with(False)

    def test_power_limit_explains_capped_resolution(self):
        win = bare_window()
        win.pipeline.power_limited = True
        win.panel = mock.Mock()
        MainWindow._update_power_hint(win)
        text = win.panel.set_canvas_hint.call_args.args[0]
        self.assertTrue(text)

    def test_no_hint_without_power_limit(self):
        win = bare_window()
        win.pipeline.power_limited = False
        win.panel = mock.Mock()
        MainWindow._update_power_hint(win)
        win.panel.set_canvas_hint.assert_called_once_with("")


if __name__ == "__main__":
    unittest.main()
