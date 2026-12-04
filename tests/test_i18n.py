"""Локализация интерфейса и новые настройки приложения."""

from __future__ import annotations

import os
import unittest
from unittest import mock

from ascii_wall import i18n
from ascii_wall.settings import Settings


class TranslationTests(unittest.TestCase):
    def tearDown(self) -> None:
        i18n.configure("ru")

    def test_english_translation_and_formatting(self):
        i18n.configure("en")
        self.assertEqual(i18n.tr("Открыть"), "Open")
        self.assertEqual(i18n.tr("Видео: {name}", name="clip.mp4"),
                         "Video: clip.mp4")

    def test_russian_keeps_source_strings(self):
        i18n.configure("ru")
        self.assertEqual(i18n.tr("Открыть"), "Открыть")
        self.assertEqual(i18n.tr("Нет перевода"), "Нет перевода")

    def test_auto_detects_locale(self):
        with mock.patch.dict(os.environ, {"LANG": "en_US.UTF-8"}, clear=False):
            self.assertEqual(i18n.configure("auto"), "en")
        with mock.patch.dict(os.environ, {"LANG": "ru_RU.UTF-8"}, clear=False):
            self.assertEqual(i18n.configure("auto"), "ru")

    def test_unknown_language_falls_back_to_auto(self):
        i18n.configure("de")
        self.assertIn(i18n.language(), ("ru", "en"))


    def test_remaining_ui_strings_are_translated(self):
        import re

        i18n.configure("en")
        for source in (
            "Пресет удалён",
            "Включить живые обои",
            "Остановить живые обои",
            "Декодер: {mode}",
            "Перетащите видео или картинку в окно — или нажмите «Открыть»",
            "Обои установлены (GNOME)",
            "Не удалось установить обои: нет поддерживаемого окружения",
        ):
            translated = i18n.tr(source, mode="software")
            self.assertFalse(re.search("[А-Яа-я]", translated),
                             f"нет перевода: {source} -> {translated}")


class CliLanguageTests(unittest.TestCase):
    def tearDown(self) -> None:
        i18n.configure("ru")

    def test_export_configures_language_from_settings(self):
        from ascii_wall import __main__ as main_mod

        settings = Settings(language="en")
        with mock.patch.object(main_mod.Settings, "load",
                               return_value=settings), \
                mock.patch.object(main_mod.i18n, "configure") as configure, \
                mock.patch("ascii_wall.export.export_media",
                           return_value=(True, "ok")), \
                mock.patch("builtins.print"):
            code = main_mod.main(
                ["--export", "/tmp/ascii-wall-test.mp4", "--input", "demo"])
        self.assertEqual(code, 0)
        configure.assert_called_once_with("en")


class AppSettingsTests(unittest.TestCase):
    def test_new_fields_roundtrip(self):
        s = Settings(language="en", remember_window=False,
                     pause_when_covered=False)
        again = Settings.from_dict(s.to_dict())
        self.assertEqual(again.language, "en")
        self.assertFalse(again.remember_window)
        self.assertFalse(again.pause_when_covered)

    def test_default_language_is_english(self):
        self.assertEqual(Settings().language, "en")
        self.assertEqual(Settings.from_dict({}).language, "en")

    def test_invalid_language_is_normalized(self):
        self.assertEqual(Settings(language="klingon").language, "en")
        self.assertEqual(Settings.from_dict({"language": "xx"}).language, "en")


if __name__ == "__main__":
    unittest.main()
