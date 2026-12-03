"""Предпросмотр: обновление при сбросе версии и потере текстуры."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from ascii_wall.ui.preview import Preview  # noqa: E402
except ImportError:  # в чистом окружении без PyGObject тесты UI пропускаем
    Preview = None

HAS_GTK = Preview is not None


def fake_preview(rgb=None, version=0, paintable=object(), needs=False):
    view = SimpleNamespace()
    view.pipeline = mock.Mock()
    view._rgb = rgb
    view._version = version
    view._needs_repaint = needs
    view.get_paintable = mock.Mock(return_value=paintable)
    view._paint = mock.Mock()
    return view


@unittest.skipUnless(HAS_GTK, "GTK4/PyGObject is not installed")
class PreviewRefreshTests(unittest.TestCase):
    def test_paints_new_frame(self):
        rgb = np.zeros((4, 4, 3), dtype=np.uint8)
        view = fake_preview()
        view.pipeline.snapshot.return_value = (1, rgb)
        self.assertTrue(Preview.refresh(view))
        view._paint.assert_called_once()
        self.assertEqual(view._version, 1)

    def test_repaints_after_pipeline_version_reset(self):
        rgb = np.zeros((4, 4, 3), dtype=np.uint8)
        view = fake_preview(rgb=rgb, version=31)
        # Источник перезапущен — версия снова стала маленькой.
        view.pipeline.snapshot.return_value = (0, rgb)
        self.assertTrue(Preview.refresh(view))
        view._paint.assert_called_once()

    def test_repaints_when_texture_was_lost(self):
        rgb = np.zeros((4, 4, 3), dtype=np.uint8)
        view = fake_preview(rgb=rgb, version=7, paintable=None)
        view.pipeline.snapshot.return_value = (7, None)
        self.assertTrue(Preview.refresh(view))
        view._paint.assert_called_once_with(rgb)

    def test_does_not_repaint_unchanged_frame(self):
        rgb = np.zeros((4, 4, 3), dtype=np.uint8)
        view = fake_preview(rgb=rgb, version=7)
        view.pipeline.snapshot.return_value = (7, rgb)
        self.assertFalse(Preview.refresh(view))
        view._paint.assert_not_called()


if __name__ == "__main__":
    unittest.main()
