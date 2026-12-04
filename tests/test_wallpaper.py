"""Установка статичных обоев: выбор окружения и необязательные ключи."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ascii_wall import wallpaper


class SetWallpaperTests(unittest.TestCase):
    def _image(self, tmp: str) -> Path:
        path = Path(tmp) / "wall.png"
        path.write_bytes(b"not-a-real-png")
        return path

    def test_kde_is_not_treated_as_gnome(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._image(tmp)

            def which(cmd: str) -> str | None:
                if cmd in {"gsettings", "plasma-apply-wallpaperimage"}:
                    return f"/usr/bin/{cmd}"
                return None

            with mock.patch.object(wallpaper.shutil, "which", side_effect=which), \
                    mock.patch.object(wallpaper, "desktop_is_gnome",
                                      return_value=False), \
                    mock.patch.object(wallpaper, "_run",
                                      return_value=(True, "")) as run, \
                    mock.patch.object(wallpaper, "_gsettings_set") as gset:
                ok, msg = wallpaper.set_wallpaper(path)
        self.assertTrue(ok, msg)
        self.assertIn("KDE", msg)
        gset.assert_not_called()
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0][0],
                         "plasma-apply-wallpaperimage")

    def test_gnome_works_without_dark_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._image(tmp)
            calls: list[str] = []

            def gset(key: str, value: str) -> tuple[bool, str]:
                calls.append(key)
                if key == "picture-uri-dark":
                    return False, "no such key"
                return True, ""

            with mock.patch.object(wallpaper.shutil, "which",
                                   side_effect=lambda c: f"/usr/bin/{c}"
                                   if c == "gsettings" else None), \
                    mock.patch.object(wallpaper, "desktop_is_gnome",
                                      return_value=True), \
                    mock.patch.object(wallpaper, "_gsettings_get",
                                      return_value="file:///old.png"), \
                    mock.patch.object(wallpaper, "_gsettings_set",
                                      side_effect=gset):
                ok, msg = wallpaper.set_wallpaper(path)
        self.assertTrue(ok, msg)
        self.assertIn("GNOME", msg)
        self.assertIn("picture-uri", calls)
        self.assertIn("picture-uri-dark", calls)

    def test_no_supported_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._image(tmp)
            with mock.patch.object(wallpaper.shutil, "which",
                                   return_value=None):
                ok, msg = wallpaper.set_wallpaper(path)
        self.assertFalse(ok)
        self.assertIn("Не удалось", msg)


if __name__ == "__main__":
    unittest.main()
