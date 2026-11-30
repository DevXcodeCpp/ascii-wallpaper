"""Фоновый слой обоев: PID-файл, перезагрузка и автозапуск."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from ascii_wall import live


class LiveProcessTests(unittest.TestCase):
    def test_pid_roundtrip_and_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "desktop.pid"
            self.assertIsNone(live.read_pid(path))
            live.claim(path=path)
            self.assertEqual(live.read_pid(path), os.getpid())
            live.release(path=path)
            self.assertIsNone(live.read_pid(path))
            self.assertFalse(path.exists())

    def test_stale_pid_is_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "desktop.pid"
            path.write_text("999999999", encoding="ascii")
            self.assertIsNone(live.read_pid(path))
            self.assertFalse(path.exists())

    def test_reload_and_stop_unknown_pid(self):
        self.assertFalse(live.request_reload(999999999))
        self.assertFalse(live.stop(999999999, timeout=0.1))


class AutostartTests(unittest.TestCase):
    def test_entry_starts_desktop_layer_not_fullscreen(self):
        text = live.autostart_text(
            "/usr/bin/python3", Path("/opt/ascii-wall"),
            Path("/home/u/.config/ascii-wall/config.json"))
        self.assertIn("--desktop-proto", text)
        self.assertNotIn("--live", text)
        self.assertIn("--config", text)
        self.assertIn("Path=/opt/ascii-wall", text)

    def test_write_and_remove(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "autostart" / "ascii-wall.desktop"
            self.assertFalse(live.autostart_enabled(path))
            live.write_autostart("/usr/bin/python3", Path(tmp), path=path)
            self.assertTrue(live.autostart_enabled(path))
            self.assertIn("--desktop-proto", path.read_text(encoding="utf-8"))
            live.remove_autostart(path)
            self.assertFalse(live.autostart_enabled(path))


if __name__ == "__main__":
    unittest.main()
