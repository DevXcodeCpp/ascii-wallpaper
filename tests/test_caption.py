"""Параметры подписи и её показ на живых обоях."""

from __future__ import annotations

import unittest

import numpy as np

from ascii_wall import caption, i18n
from ascii_wall.pipeline import build_renderer
from ascii_wall.settings import Settings


def settings(**kwargs) -> Settings:
    base = dict(canvas_w=320, canvas_h=180, font_size=10, fps=12,
                source_kind="video", source="/tmp/clip.mp4",
                status=True, title="TEST")
    base.update(kwargs)
    return Settings(**base)


class CaptionValueTests(unittest.TestCase):
    def tearDown(self) -> None:
        i18n.configure("ru")

    def test_many_parameters_are_available(self):
        _, engine = build_renderer(settings())
        values = caption.build_values(settings(), engine,
                                      {"time": 65.0, "duration": 600.0,
                                       "render_fps": 11.5, "frame": 42})
        self.assertGreaterEqual(len(values), 50)
        for name in ("title", "cols", "rows", "cells", "fps", "render_fps",
                     "frame", "time", "duration", "clock", "date", "weekday",
                     "source_kind", "source_name", "filename", "extension",
                     "out_w", "out_h", "cell_w", "cell_h", "charset",
                     "output_brightness", "color_mode", "version"):
            self.assertIn(name, values, name)

    def test_values_are_human_readable(self):
        _, engine = build_renderer(settings())
        values = caption.build_values(settings(), engine,
                                      {"time": 65.0, "duration": 600.0,
                                       "render_fps": 11.53, "frame": 42})
        self.assertEqual(values["time"], "01:05")
        self.assertEqual(values["duration"], "10:00")
        self.assertEqual(values["render_fps"], "11.5")
        self.assertEqual(values["frame"], "42")
        self.assertEqual(values["filename"], "clip.mp4")
        self.assertEqual(values["extension"], "mp4")
        self.assertEqual(values["source_name"], "clip.mp4")

    def test_all_settings_fields_can_be_used(self):
        s = settings(output_brightness=1.37, color_mode="duotone")
        values = caption.build_values(s)
        self.assertEqual(values["output_brightness"], "1.37")
        self.assertEqual(values["color_mode"], "duotone")

    def test_booleans_are_localized(self):
        i18n.configure("en")
        values = caption.build_values(settings(invert=True, loop=False))
        self.assertEqual(values["invert"], "on")
        self.assertEqual(values["loop"], "off")

    def test_unknown_placeholder_is_kept(self):
        text = caption.safe_format("{title} {nope}", {"title": "A"})
        self.assertEqual(text, "A {nope}")

    def test_help_lists_curated_and_settings_fields(self):
        text = caption.help_text(settings())
        for name in ("{clock}", "{duration}", "{render_fps}", "{output_gamma}",
                     "{scanlines}"):
            self.assertIn(name, text, name)

    def test_engine_substitutes_new_parameters(self):
        s = settings(status_text="{title}|{clock}|{cells}|{render_fps}|{frame}")
        _, engine = build_renderer(s)
        frame = np.full((engine.out_h, engine.out_w, 3), 80, np.uint8)
        out = engine.render(frame, {"time": 1.0, "render_fps": 9.0,
                                    "frame": 3})
        self.assertEqual(out.shape[:2], (engine.out_h, engine.out_w))
        self.assertIsNotNone(engine.last_frame)


class DesktopStatusTests(unittest.TestCase):
    def test_status_follows_settings_by_default(self):
        self.assertTrue(caption.should_show_status(settings(status=True)))
        self.assertFalse(caption.should_show_status(settings(status=False)))

    def test_cli_override_wins(self):
        self.assertFalse(caption.should_show_status(settings(status=True), False))
        self.assertTrue(caption.should_show_status(settings(status=False), True))


if __name__ == "__main__":
    unittest.main()
