"""Кэш готовых кадров: ключи, целостность, воспроизведение и библиотека."""

from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

from ascii_wall import cache
from ascii_wall.pipeline import Pipeline
from ascii_wall.settings import Settings


def make_settings(video: Path, **kwargs) -> Settings:
    base = dict(
        source_kind="video", source=str(video), canvas_w=480, canvas_h=270,
        font_size=10, fps=10, smoothing=0.0, bloom=0.0, vignette=0.0,
        scanlines=0.0, grain=0.0, status=False, use_cache=True,
        cache_limit_mb=4096, battery_saver=False,
    )
    base.update(kwargs)
    return Settings(**base)


def fake_frames(count: int = 6):
    def gen(_settings, _w, _h, _fps):
        for i in range(count):
            frame = np.zeros((90, 160, 3), np.uint8)
            frame[..., 0] = (i * 37) % 255
            yield i / 10.0, frame
    return gen


class CacheKeyTests(unittest.TestCase):
    def test_key_depends_on_source_and_render_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "clip.mp4"
            video.write_bytes(b"not a real video")
            s = make_settings(video)
            first = cache.cache_key(s)
            self.assertTrue(first)

            s.brightness += 0.2
            self.assertNotEqual(cache.cache_key(s), first)

            s = make_settings(video)
            video.write_bytes(b"changed source bytes")
            self.assertNotEqual(cache.cache_key(s), first)

    def test_non_video_is_not_cacheable(self):
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "still.png"
            image.write_bytes(b"png")
            s = make_settings(image, source_kind="image")
            self.assertIsNone(cache.cache_key(s))


class CacheBuildTests(unittest.TestCase):
    def test_build_metadata_and_integrity(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "cache"
            video = Path(tmp) / "clip.mp4"
            video.write_bytes(b"fake video")
            s = make_settings(video)
            progress: list[tuple[int, int]] = []
            with mock.patch.object(cache, "ffprobe_duration", return_value=1.0), \
                    mock.patch.object(cache, "_iter_video_frames", fake_frames()):
                path, meta = cache.build_cache(
                    s, progress=lambda d, t: progress.append((d, t)), base=base)
            self.assertTrue(path.is_dir())
            self.assertEqual(meta["frame_count"], 6)
            self.assertEqual(meta["fps"], 10)
            self.assertEqual(meta["duration"], 0.6)
            self.assertGreater(meta["width"], 0)
            self.assertGreater(meta["height"], 0)
            self.assertEqual(progress[-1][0], 6)
            self.assertTrue(cache.load_cache(s, base=base))

            frames = path / cache.FRAMES_NAME
            data = frames.read_bytes()
            frames.write_bytes(data[:-1])
            self.assertIsNone(cache.load_cache(s, base=base))


class CacheSourceTests(unittest.TestCase):
    def _build(self, tmp: Path, loop: bool = True):
        base = Path(tmp) / "cache"
        video = Path(tmp) / "clip.mp4"
        video.write_bytes(b"fake video")
        s = make_settings(video, loop=loop)
        with mock.patch.object(cache, "ffprobe_duration", return_value=1.0), \
                mock.patch.object(cache, "_iter_video_frames", fake_frames()):
            path, meta = cache.build_cache(s, base=base)
        return s, path, meta

    def test_reads_frames_and_seeks(self):
        with tempfile.TemporaryDirectory() as tmp:
            s, path, meta = self._build(tmp)
            src = cache.CacheSource(s, meta, path)
            self.assertTrue(src.pre_rendered)
            src.start()
            try:
                deadline = time.monotonic() + 3.0
                while src.last_frame is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertIsNotNone(src.last_frame)
                self.assertEqual(src.last_frame.shape,
                                 (meta["height"], meta["width"], 3))
                src.seek(0.3)
                deadline = time.monotonic() + 2.0
                while src._frames == 0 and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertGreater(src.position, 0.25)
                self.assertEqual(src.decode_mode, "cache")
            finally:
                src.stop()

    def test_loops_after_last_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            s, path, meta = self._build(tmp, loop=True)
            src = cache.CacheSource(s, meta, path)
            src.seek(meta["duration"] - 0.05)
            src.start()
            try:
                deadline = time.monotonic() + 3.0
                while src._frames < 3 and time.monotonic() < deadline:
                    time.sleep(0.01)
                # После конца кэша позиция завернулась и кадры продолжаются.
                self.assertGreaterEqual(src._frames, 3)
                self.assertFalse(src.error)
            finally:
                src.stop()


class PipelineCacheTests(unittest.TestCase):
    def test_pipeline_plays_prebuilt_cache_without_engine(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "cache"
            video = Path(tmp) / "clip.mp4"
            video.write_bytes(b"fake video")
            s = make_settings(video)
            with mock.patch.object(cache, "ffprobe_duration", return_value=1.0), \
                    mock.patch.object(cache, "_iter_video_frames", fake_frames()):
                _path, meta = cache.build_cache(s, base=base)
            with mock.patch.object(cache, "CACHE_DIR", base):
                pipe = Pipeline(s)
                try:
                    deadline = time.monotonic() + 3.0
                    while pipe.frame is None and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertIsInstance(pipe.source, cache.CacheSource)
                    self.assertEqual(pipe.frame.shape,
                                     (meta["height"], meta["width"], 3))
                    self.assertTrue(pipe.status()["cached"])
                    self.assertAlmostEqual(pipe.duration, meta["duration"],
                                           places=3)
                finally:
                    pipe.close()

    def test_turning_cache_off_returns_live_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "cache"
            video = Path(tmp) / "clip.mp4"
            video.write_bytes(b"fake video")
            s = make_settings(video)
            with mock.patch.object(cache, "ffprobe_duration", return_value=1.0), \
                    mock.patch.object(cache, "_iter_video_frames", fake_frames()):
                cache.build_cache(s, base=base)
            with mock.patch.object(cache, "CACHE_DIR", base):
                pipe = Pipeline(s)
                try:
                    deadline = time.monotonic() + 3.0
                    while pipe.frame is None and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertIsInstance(pipe.source, cache.CacheSource)
                    s2 = s.copy()
                    s2.use_cache = False
                    pipe.configure(s2)
                    time.sleep(0.1)
                    self.assertNotIsInstance(pipe.source, cache.CacheSource)
                finally:
                    pipe.close()


class LibraryAndLimitTests(unittest.TestCase):
    def test_library_entry_protects_cache_from_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "cache"
            video = Path(tmp) / "clip.mp4"
            video.write_bytes(b"fake video")
            s1 = make_settings(video)
            s2 = make_settings(video, brightness=1.6)
            with mock.patch.object(cache, "ffprobe_duration", return_value=1.0), \
                    mock.patch.object(cache, "_iter_video_frames", fake_frames(30)):
                path1, meta1 = cache.build_cache(s1, base=base)
                path2, meta2 = cache.build_cache(s2, base=base)
            entry = cache.add_to_library("Мои обои", s1, meta1, base=base)
            self.assertIn(entry["id"], cache.load_library(base))

            removed = cache.enforce_limit(1, base=base)
            self.assertTrue(removed)
            self.assertTrue(path1.exists(), "обои из библиотеки удалять нельзя")
            self.assertFalse(path2.exists(), "обычный старый кэш должен удалиться")

            self.assertTrue(cache.remove_from_library(entry["id"], base=base))
            self.assertEqual(cache.load_library(base), {})

    def test_preview_and_rename_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "cache"
            video = Path(tmp) / "clip.mp4"
            video.write_bytes(b"fake video")
            s = make_settings(video)
            with mock.patch.object(cache, "ffprobe_duration", return_value=1.0), \
                    mock.patch.object(cache, "_iter_video_frames", fake_frames()):
                _path, meta = cache.build_cache(s, base=base)
            entry = cache.add_to_library("Старое имя", s, meta, base=base)
            self.assertTrue(entry["preview"])
            self.assertTrue(entry["animated"])
            jpg, gif = cache.entry_preview(entry, base=base)
            self.assertIsNotNone(jpg)
            self.assertIsNotNone(gif)
            self.assertGreater(jpg.stat().st_size, 0)

            renamed = cache.rename_library_entry(entry["id"], "Новое имя",
                                                 base=base)
            self.assertEqual(renamed["name"], "Новое имя")

    def test_preview_shows_first_seconds_at_normal_speed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "cache"
            video = Path(tmp) / "clip.mp4"
            video.write_bytes(b"fake video")
            s = make_settings(video)
            with mock.patch.object(cache, "ffprobe_duration", return_value=6.0), \
                    mock.patch.object(cache, "_iter_video_frames", fake_frames(60)):
                path, meta = cache.build_cache(s, base=base)
            cache.ensure_preview(meta["key"], meta, base=base)

            total = 0
            frames = 0
            with Image.open(path / cache.PREVIEW_GIF) as gif:
                try:
                    while True:
                        total += int(gif.info.get("duration") or 0)
                        frames += 1
                        gif.seek(gif.tell() + 1)
                except EOFError:
                    pass
            # Первые 3 секунды при 10 fps. PIL может склеить одинаковые
            # кадры, поэтому проверяем суммарную длительность, а не число.
            self.assertLessEqual(frames, 30)
            self.assertEqual(total, 3000)


if __name__ == "__main__":
    unittest.main()
