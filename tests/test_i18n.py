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
