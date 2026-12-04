"""Названия форматов экспорта переводятся при создании диалога."""

from __future__ import annotations

import importlib
import unittest
from types import SimpleNamespace
from unittest import mock

from ascii_wall import i18n

try:
    from ascii_wall.ui import export_dialog
except ImportError:  # в чистом окружении без PyGObject тесты UI пропускаем
    export_dialog = None

HAS_GTK = export_dialog is not None


@unittest.skipUnless(HAS_GTK, "GTK4/PyGObject is not installed")
class ExportFormatLocalizationTests(unittest.TestCase):
    def tearDown(self) -> None:
        i18n.configure("ru")
        importlib.reload(export_dialog)

    def test_png_label_is_not_translated_at_import(self):
        i18n.configure("en")
        module = importlib.reload(export_dialog)
        self.assertEqual(module.FORMATS[3][0], "PNG-секвенция")
        self.assertEqual(i18n.tr(module.FORMATS[3][0]), "PNG sequence")

    def test_blank_path_is_rejected_before_export(self):
        module = importlib.reload(export_dialog)
        fake = SimpleNamespace(
            _busy=False,
            path_entry=mock.Mock(get_text=mock.Mock(return_value="   ")),
            info=mock.Mock(),
        )
        module.ExportDialog._start(fake, None)
        fake.info.set_text.assert_called_once()


if __name__ == "__main__":
    unittest.main()
