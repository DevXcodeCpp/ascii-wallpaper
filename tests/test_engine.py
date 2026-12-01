"""Быстрые проверки ядра, настроек и пайплайна (без GUI).

Запуск:  python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ascii_wall import charsets  # noqa: E402
from ascii_wall.engine import rgb_to_bgra  # noqa: E402
from ascii_wall.pipeline import Pipeline, build_renderer  # noqa: E402
from ascii_wall.sources import _video_cmd  # noqa: E402
from ascii_wall.settings import (  # noqa: E402
    BUILTIN_PRESETS,
    Settings,
    apply_preset,
    builtin_preset,
)


def small_settings(**kwargs) -> Settings:
    base = dict(
        canvas_w=640, canvas_h=360, font_size=12, fps=12,
        source_kind="demo", source="", smoothing=0.0, bloom=0.0,
        vignette=0.0, scanlines=0.0, grain=0.0, status=False,
    )
    base.update(kwargs)
    return Settings(**base)


class EngineTests(unittest.TestCase):
    def test_render_shape_and_content(self):
        s = small_settings()
        _, engine = build_renderer(s)
        frame = np.zeros((engine.out_h, engine.out_w, 3), np.uint8)
        frame[:, :, 1] = 200
        out = engine.render(frame, {"time": 1.0})
        self.assertEqual(out.shape, (engine.out_h, engine.out_w, 3))
        self.assertEqual(out.dtype, np.uint8)
        self.assertGreater(float(out.mean()), 1.0, "кадр не должен быть пустым")
        self.assertGreater(int(out[..., 1].mean()), int(out[..., 0].mean()))

    def test_status_overlay_draws(self):
        s = small_settings(status=True, status_text="{title} | {cols}x{rows}",
                           title="TEST")
        _, engine = build_renderer(s)
        frame = np.zeros((engine.out_h, engine.out_w, 3), np.uint8)
        plain = engine.render(frame, {"time": 0.0}).copy()
        self.assertGreater(int(plain.sum()), 0, "строка статуса не нарисована")
        s.status = False
        engine.update(s)
        clean = engine.render(frame, {"time": 0.0})
        self.assertEqual(int(clean.sum()), 0, "без статуса кадр должен быть пустым")
        self.assertGreater(int(plain.sum()), int(clean.sum()))

    def test_analyze_shapes(self):
        s = small_settings()
        _, engine = build_renderer(s)
        frame = np.full((engine.out_h, engine.out_w, 3), 128, np.uint8)
        idx, lvl, colors = engine._analyze(frame)
        self.assertEqual(idx.shape, (engine.rows, engine.cols))
        self.assertEqual(colors.shape, (engine.rows, engine.cols, 3))
        self.assertEqual(lvl.shape, (engine.rows, engine.cols))
        self.assertGreaterEqual(int(idx.min()), 0)
        self.assertLess(int(idx.max()), engine.atlas.n)

    def test_modes_render(self):
        frame = np.random.default_rng(3).integers(
            0, 255, (360, 640, 3), dtype=np.uint8)
        for mode in ("truecolor", "ansi256", "duotone", "mono"):
            s = small_settings(color_mode=mode)
            _, engine = build_renderer(s)
            out = engine.render(frame, {"time": 0.0})
            self.assertEqual(out.shape[2], 3, mode)
            self.assertGreater(int(out.max()), 0, mode)

    def test_bgra(self):
        rgb = np.array([[[1, 2, 3]]], np.uint8)
        bgra = rgb_to_bgra(rgb)
        self.assertEqual(tuple(int(v) for v in bgra[0, 0]), (3, 2, 1, 255))


class OutputStageTests(unittest.TestCase):
    def _render(self, **kwargs):
        s = small_settings(**kwargs)
        _, engine = build_renderer(s)
        frame = np.full((engine.out_h, engine.out_w, 3), 90, np.uint8)
        return engine.render(frame, {"time": 0.0})

    def test_output_brightness_raises_pixel_values(self):
        base = self._render(output_brightness=1.0)
        bright = self._render(output_brightness=1.6)
        self.assertGreater(float(bright.mean()), float(base.mean()) * 1.25,
                           "яркость вывода должна поднимать яркость пикселей")

    def test_output_contrast_widens_range(self):
        s = small_settings(output_brightness=1.0, output_contrast=1.6,
                           output_gamma=1.0)
        _, engine = build_renderer(s)
        arr = np.array([[[64, 64, 64], [192, 192, 192]]], np.uint8)
        out = engine._apply_output(arr)
        self.assertGreater(int(out[0, 1, 0]) - int(out[0, 0, 0]), 128)

    def test_output_gamma_lifts_midtones(self):
        normal = self._render(output_brightness=1.0, output_gamma=1.0)
        lifted = self._render(output_brightness=1.0, output_gamma=2.0)
        self.assertGreater(float(lifted.mean()), float(normal.mean()))

    def test_identity_lut_does_not_touch_frame(self):
        s = small_settings(output_brightness=1.0, output_contrast=1.0,
                           output_gamma=1.0)
        _, engine = build_renderer(s)
        arr = np.array([[[10, 120, 250]]], np.uint8)
        self.assertIs(engine._apply_output(arr), arr)


class SettingsTests(unittest.TestCase):
    def test_roundtrip(self):
        s = small_settings(title="Привет", brightness=1.3)
        again = Settings.from_dict(s.to_dict())
        self.assertEqual(again.title, "Привет")
        self.assertAlmostEqual(again.brightness, 1.3)

    def test_bad_config_falls_back(self):
        s = Settings.from_dict({"canvas_w": "oops", "unknown": 1})
        self.assertEqual(s.canvas_w, 1280)

    def test_presets_apply_and_keep_canvas(self):
        for name in BUILTIN_PRESETS:
            s = apply_preset(small_settings(), name)
            self.assertEqual(s.preset_name, name)
            self.assertEqual(s.canvas_w, 640)
            self.assertTrue(s.title)

    def test_builtin_preset(self):
        s = builtin_preset("Зимняя ночь")
        self.assertEqual(s.title, "WINTER NIGHT")
        self.assertGreater(s.bloom, 0)

    def test_charset_resolve(self):
        self.assertTrue(len(charsets.resolve("dense", "")) > 10)
        custom = charsets.resolve("custom", "ab")
        self.assertEqual(custom, " ab")  # пробел добавляется как самый тёмный
        self.assertEqual(charsets.resolve("custom", " aab a"), " ab")
        self.assertTrue(len(charsets.resolve("nope", "")) > 1)


class SourcesTests(unittest.TestCase):
    def test_video_cmd_tuning(self):
        s = small_settings(source_kind="video", source="/tmp/movie.mp4", fps=15)
        cmd = _video_cmd(s, 640, 360, 0.0)
        self.assertEqual(cmd[cmd.index("-filter_threads") + 1], "1")
        self.assertTrue(any("scale=640:360" in part for part in cmd))

        cam = small_settings(source_kind="camera", source="/dev/video0")
        cmd = _video_cmd(cam, 640, 360, 0.0, camera_mjpeg=True)
        self.assertEqual(cmd[cmd.index("-input_format") + 1], "mjpeg")
        self.assertEqual(cmd[cmd.index("-framerate") + 1], "12")
        cmd = _video_cmd(cam, 640, 360, 0.0, camera_mjpeg=False)
        self.assertNotIn("-input_format", cmd)


class PipelineTests(unittest.TestCase):
    def test_demo_pipeline_produces_frames(self):
        s = small_settings(canvas_w=480, canvas_h=270, font_size=10)
        pipe = Pipeline(s)
        try:
            deadline = time.monotonic() + 6.0
            frame = None
            while time.monotonic() < deadline:
                version, frame = pipe.snapshot()
                if frame is not None and version > 0:
                    break
                time.sleep(0.05)
            self.assertIsNotNone(frame, "пайплайн не выдал кадр")
            self.assertEqual(frame.shape, (pipe.size[1], pipe.size[0], 3))
            status = pipe.status()
            self.assertGreaterEqual(status["cols"], 1)
            self.assertGreaterEqual(status["rows"], 1)
            self.assertFalse(status["error"], status["error"])
        finally:
            pipe.close()

    def test_reconfigure_keeps_running(self):
        s = small_settings(canvas_w=480, canvas_h=270, font_size=10)
        pipe = Pipeline(s)
        try:
            time.sleep(0.5)
            s.brightness = 1.4
            pipe.configure(s)
            time.sleep(0.4)
            version, frame = pipe.snapshot()
            self.assertIsNotNone(frame)
            self.assertGreater(version, 0)
        finally:
            pipe.close()


if __name__ == "__main__":
    unittest.main()
