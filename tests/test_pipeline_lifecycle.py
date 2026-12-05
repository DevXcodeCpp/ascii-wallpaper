"""Жизненный цикл Pipeline: закрытие, быстрые смены настроек, гонки."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ascii_wall import pipeline as pipeline_mod  # noqa: E402
from ascii_wall.pipeline import Pipeline  # noqa: E402
from ascii_wall.settings import Settings  # noqa: E402


def small_settings(**kwargs) -> Settings:
    base = dict(
        canvas_w=480, canvas_h=270, font_size=10, fps=12,
        source_kind="demo", source="", smoothing=0.0, bloom=0.0,
        vignette=0.0, scanlines=0.0, grain=0.0, status=False,
    )
    base.update(kwargs)
    return Settings(**base)


def ffmpeg_children() -> list[int]:
    """PID-ы дочерних процессов ffmpeg/ffprobe текущего процесса."""
    result: list[int] = []
    proc = Path("/proc")
    if not proc.is_dir():
        return result
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text()
            close = stat.rfind(")")
            ppid = int(stat[close + 2:].split()[1])
            if ppid != os.getpid():
                continue
            cmd = (entry / "cmdline").read_bytes().replace(b"\0", b" ")
        except (OSError, ValueError, IndexError):
            continue
        if b"ffmpeg" in cmd or b"ffprobe" in cmd:
            result.append(int(entry.name))
    return result


def wait_frame(pipe: Pipeline, timeout: float = 5.0) -> np.ndarray:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        version, frame = pipe.snapshot()
        if frame is not None and version > 0:
            return frame
        time.sleep(0.02)
    raise AssertionError("пайплайн не выдал кадр")


class PreviewRecoveryTests(unittest.TestCase):
    def test_nudge_repaints_static_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "still.png"
            Image.new("RGB", (64, 36), (30, 90, 30)).save(path)
            pipe = Pipeline(small_settings(source_kind="image",
                                           source=str(path)))
            try:
                wait_frame(pipe)
                version, _frame = pipe.snapshot()
                pipe.nudge()
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    if pipe.snapshot()[0] > version:
                        break
                    time.sleep(0.02)
                self.assertGreater(pipe.snapshot()[0], version)
                self.assertTrue(pipe.alive())
                pipe.ensure_running()
                self.assertTrue(pipe.alive())
            finally:
                pipe.close()


class PipelineLifecycleTests(unittest.TestCase):
    def test_close_stops_render_thread_and_source(self):
        pipe = Pipeline(small_settings())
        wait_frame(pipe)
        thread = pipe._thread
        source = pipe.source
        pipe.close()
        self.assertIsNotNone(thread)
        self.assertFalse(thread.is_alive(), "render thread остался жив")
        self.assertIsNone(pipe.source)
        self.assertFalse(source._thread and source._thread.is_alive(),
                         "поток источника остался жив")
        self.assertNotEqual(pipe.error, "Поток рендера не завершился")

    def test_rapid_reconfigure_stops_all_created_sources(self):
        created = []
        original = pipeline_mod.make_source

        def tracking(*args, **kwargs):
            source = original(*args, **kwargs)
            created.append(source)
            return source

        with mock.patch.object(pipeline_mod, "make_source", side_effect=tracking):
            settings = small_settings()
            pipe = Pipeline(settings)
            try:
                wait_frame(pipe)
                for i in range(20):
                    settings.canvas_w = 480 if i % 2 else 500
                    settings.fps = 10 + (i % 5)
                    pipe.configure(settings)
                    time.sleep(0.01)
                wait_frame(pipe, timeout=3.0)
            finally:
                pipe.close()
        self.assertGreater(len(created), 1)
        for source in created:
            self.assertFalse(source._thread and source._thread.is_alive(),
                             "после переключений остался живой поток источника")

    def test_frame_from_old_engine_is_not_rendered_after_reconfigure(self):
        settings = small_settings()
        pipe = Pipeline(settings)
        try:
            wait_frame(pipe)
            old_engine = pipe.engine
            old_source = pipe.source
            stale_calls = 0
            original_render = old_engine.render

            def guarded_render(frame, ctx=None):
                nonlocal stale_calls
                if pipe.engine is not old_engine:
                    stale_calls += 1
                return original_render(frame, ctx)

            old_engine.render = guarded_render
            original_get = old_source.get
            switched = False

            def get_then_switch(timeout: float = 0.25):
                nonlocal switched
                seq, frame = original_get(timeout)
                if not switched:
                    switched = True
                    fresh = settings.copy()
                    fresh.canvas_w = 520
                    pipe.configure(fresh)
                return seq, frame

            old_source.get = get_then_switch
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline and not switched:
                time.sleep(0.02)
            time.sleep(0.3)
            self.assertTrue(switched)
            self.assertEqual(stale_calls, 0,
                             "кадр старого источника отрендерен новым/старым движком")
        finally:
            pipe.close()

    def test_reconfigure_under_load_keeps_consistent_frame(self):
        settings = small_settings()
        pipe = Pipeline(settings)
        errors: list[str] = []
        try:
            wait_frame(pipe)

            def churn() -> None:
                try:
                    for i in range(30):
                        settings.canvas_w = 480 if i % 2 else 512
                        settings.fps = 10 + (i % 6)
                        pipe.configure(settings)
                        time.sleep(0.01)
                except Exception as exc:  # pragma: no cover - диагностика
                    errors.append(repr(exc))

            worker = threading.Thread(target=churn)
            worker.start()
            worker.join(timeout=10)
            wait_frame(pipe, timeout=3.0)
            version, frame = pipe.snapshot()
            self.assertFalse(errors, errors)
            self.assertEqual(frame.shape,
                             (pipe.size[1], pipe.size[0], 3))
        finally:
            pipe.close()


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                     "нужен ffmpeg для проверки жизненного цикла процессов")
class VideoProcessLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.video = Path(cls._tmp.name) / "clip.mp4"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi",
             "-i", "testsrc=size=320x180:rate=12", "-t", "1",
             "-pix_fmt", "yuv420p", str(cls.video)],
            check=True, timeout=60,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _settings(self) -> Settings:
        return small_settings(source_kind="video", source=str(self.video),
                              loop=True, use_cache=False)

    def test_close_stops_video_ffmpeg(self):
        pipe = Pipeline(self._settings())
        try:
            wait_frame(pipe, timeout=10.0)
            self.assertTrue(ffmpeg_children(), "ffmpeg не запустился")
        finally:
            pipe.close()
        deadline = time.monotonic() + 3.0
        while ffmpeg_children() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(ffmpeg_children(), [],
                         "после close() остались живые ffmpeg")

    def test_seek_restarts_ffmpeg_at_new_position(self):
        pipe = Pipeline(self._settings())
        try:
            wait_frame(pipe, timeout=10.0)
            before = set(ffmpeg_children())
            self.assertTrue(before, "ffmpeg не запустился")
            pipe.seek(0.6)
            deadline = time.monotonic() + 5.0
            fresh: set[int] = set()
            while time.monotonic() < deadline:
                fresh = set(ffmpeg_children()) - before
                if fresh:
                    break
                time.sleep(0.05)
            self.assertTrue(fresh, "seek() не перезапустил ffmpeg")
            source = pipe.source
            self.assertIsNotNone(source)
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and source._frames == 0:
                time.sleep(0.02)
            self.assertGreater(source._frames, 0, "после seek нет новых кадров")
            self.assertGreater(pipe.position, 0.45,
                               "позиция не перескочила к цели")
        finally:
            pipe.close()

    def test_rapid_reconfigure_leaves_no_ffmpeg(self):
        pipe = Pipeline(self._settings())
        try:
            wait_frame(pipe, timeout=10.0)
            for i in range(8):
                settings = self._settings()
                settings.fps = 10 + (i % 4)
                settings.canvas_w = 480 if i % 2 else 512
                pipe.configure(settings)
                time.sleep(0.05)
            wait_frame(pipe, timeout=5.0)
        finally:
            pipe.close()
        deadline = time.monotonic() + 3.0
        while ffmpeg_children() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(ffmpeg_children(), [],
                         "после смен настроек остались живые ffmpeg")

    def test_repeated_open_close_does_not_leak_fds(self):
        fd_dir = Path("/proc/self/fd")
        if not fd_dir.is_dir():
            self.skipTest("нет /proc для подсчёта дескрипторов")

        def open_fds() -> int:
            return len(list(fd_dir.iterdir()))

        pipe = Pipeline(self._settings())
        wait_frame(pipe, timeout=10.0)
        pipe.close()
        baseline = open_fds()
        for _ in range(5):
            pipe = Pipeline(self._settings())
            wait_frame(pipe, timeout=10.0)
            pipe.close()
        time.sleep(0.3)
        self.assertLessEqual(open_fds(), baseline + 3,
                             "каждое открытие видео оставляет пайпы ffmpeg")

    def test_configure_does_not_deadlock_while_rendering(self):
        pipe = Pipeline(self._settings())
        try:
            wait_frame(pipe, timeout=10.0)
            done = threading.Event()

            def reconfigure() -> None:
                settings = self._settings()
                settings.brightness = 1.1
                settings.fps = 12
                pipe.configure(settings)
                done.set()

            worker = threading.Thread(target=reconfigure)
            worker.start()
            worker.join(timeout=5.0)
            self.assertTrue(done.is_set(),
                            "configure() завис, пока рендерился кадр")
        finally:
            pipe.close()


if __name__ == "__main__":
    unittest.main()
