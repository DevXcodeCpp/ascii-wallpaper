"""Экспорт: прогресс, скорость и команда ffmpeg."""

from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ascii_wall import export
from ascii_wall.settings import Settings


class TotalFramesTests(unittest.TestCase):
    def test_end_subtracts_start(self):
        self.assertEqual(export._total_frames(10.0, 2.0, 6.0, 10, 1.0), 40)

    def test_without_end_uses_remaining_duration(self):
        self.assertEqual(export._total_frames(10.0, 2.0, None, 10, 1.0), 80)

    def test_speed_scales_duration(self):
        self.assertEqual(export._total_frames(10.0, 2.0, 6.0, 10, 2.0), 20)


class DemoIterationTests(unittest.TestCase):
    def test_demo_frames_follow_speed(self):
        settings = Settings(source_kind="demo", source="", fps=10, speed=2.0)
        with mock.patch.object(export, "DemoSource") as demo_cls:
            demo_cls.return_value._make.side_effect = lambda t: t
            frames = list(export._frame_iter(settings, 8, 8, 10, 0.0, 4.0))
        self.assertEqual(len(frames), 20)
        self.assertAlmostEqual(frames[-1][0], 3.8)

    def test_video_filter_applies_speed_before_fps(self):
        settings = Settings(source_kind="video", source="x.mp4", speed=2.0)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "x.mp4"
            src.write_bytes(b"")
            settings.source = str(src)
            with mock.patch.object(export.subprocess, "Popen") as popen:
                popen.return_value.stdout = io.BytesIO(b"")
                popen.return_value.poll.return_value = 0
                list(export._frame_iter(settings, 8, 8, 10, 0.0, 4.0))
        cmd = popen.call_args.args[0]
        vf = cmd[cmd.index("-vf") + 1]
        self.assertIn("setpts=PTS/2.000000", vf)
        self.assertLess(vf.index("setpts"), vf.index("fps="))


if __name__ == "__main__":
    unittest.main()
