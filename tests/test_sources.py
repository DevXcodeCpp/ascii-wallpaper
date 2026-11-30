"""Политика декодера и VAAPI: fallback, таймауты, render node."""

from __future__ import annotations

import os
import unittest
from unittest import mock

from ascii_wall import sources
from ascii_wall.settings import Settings


class DecoderPolicyTests(unittest.TestCase):
    def test_switch_to_software(self):
        self.assertTrue(sources._should_switch_to_software(
            True, False, True, 0, False))
        self.assertTrue(sources._should_switch_to_software(
            True, False, True, 10, False))
        self.assertTrue(sources._should_switch_to_software(
            True, False, False, 10, True))
        self.assertFalse(sources._should_switch_to_software(
            True, False, False, 10, False))
        self.assertFalse(sources._should_switch_to_software(
            False, False, True, 0, False))
        self.assertFalse(sources._should_switch_to_software(
            True, True, True, 0, True))

    def test_retry_delay_is_capped(self):
        self.assertGreater(sources._retry_delay(1), 0)
        self.assertEqual(sources._retry_delay(1), 0.2)
        self.assertEqual(sources._retry_delay(100), 2.0)

    def test_render_node_override_and_read_timeout(self):
        with mock.patch.dict(os.environ, {
                "ASCII_WALL_RENDER_NODE": "/dev/null",
                "ASCII_WALL_READ_TIMEOUT": "2.5"}, clear=False):
            self.assertEqual(sources._render_node(), "/dev/null")
            self.assertEqual(sources._read_timeout(), 2.5)

    def test_video_cmd_uses_render_node_override(self):
        s = Settings(source_kind="video", source="/tmp/x.mp4", fps=12)
        with mock.patch.dict(os.environ,
                             {"ASCII_WALL_RENDER_NODE": "/dev/null"},
                             clear=False):
            cmd = sources._video_cmd(s, 320, 180, 0.0, hw=True)
        self.assertEqual(cmd[cmd.index("-hwaccel_device") + 1], "/dev/null")

    def test_decode_mode_reflects_vaapi(self):
        s = Settings(source_kind="video", source="/tmp/x.mp4")
        with mock.patch.object(sources, "_vaapi_ok", return_value=True), \
                mock.patch.object(sources, "ffprobe_duration", return_value=0.0):
            self.assertEqual(sources.VideoSource(s, 320, 180).decode_mode,
                             "vaapi")
        with mock.patch.object(sources, "_vaapi_ok", return_value=False), \
                mock.patch.object(sources, "ffprobe_duration", return_value=0.0):
            self.assertEqual(sources.VideoSource(s, 320, 180).decode_mode,
                             "software")


if __name__ == "__main__":
    unittest.main()
