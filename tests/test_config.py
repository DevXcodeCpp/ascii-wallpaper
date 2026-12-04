"""Атомарная запись и чтение config.json."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path

from ascii_wall.settings import Settings


class AtomicConfigTests(unittest.TestCase):
    def test_save_leaves_no_tmp_and_loads_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            s = Settings(title="Проверка", brightness=1.3)
            s.save(path)
            self.assertTrue(path.exists())
            self.assertEqual(list(path.parent.glob(".*.tmp")), [])
            self.assertEqual(Settings.load(path).title, "Проверка")

    def test_two_concurrent_writers_do_not_share_tmp_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            errors: list[str] = []
            start = threading.Barrier(2)

            def writer(tag: str) -> None:
                s = Settings(title=tag)
                try:
                    start.wait(timeout=5)
                    for i in range(100):
                        s.brightness = 0.8 + i / 1000
                        s.save(path)
                except Exception as exc:  # pragma: no cover - диагностика
                    errors.append(repr(exc))

            workers = [threading.Thread(target=writer, args=(tag,))
                       for tag in ("a", "b")]
            for w in workers:
                w.start()
            for w in workers:
                w.join(timeout=10)
            self.assertEqual(errors, [])
            self.assertEqual(list(path.parent.glob(".*.tmp")), [])
            loaded = Settings.try_load(path)
            self.assertIsNotNone(loaded)
            self.assertIn(loaded.title, ("a", "b"))

    def test_try_load_does_not_fall_back_on_broken_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text('{"title": "недописан', encoding="utf-8")
            self.assertIsNone(Settings.try_load(path))
            # load() для обратной совместимости по-прежнему даёт defaults.
            self.assertEqual(Settings.load(path).title, Settings().title)

    def test_concurrent_save_and_read_never_sees_partial_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            s = Settings(title="start")
            s.save(path)
            done = threading.Event()
            errors: list[str] = []

            def writer() -> None:
                try:
                    for i in range(300):
                        s.title = f"t{i}"
                        s.save(path)
                except Exception as exc:  # pragma: no cover - диагностика
                    errors.append(repr(exc))
                finally:
                    done.set()

            def reader() -> None:
                while not done.is_set():
                    loaded = Settings.try_load(path)
                    if loaded is None:
                        errors.append("частичное чтение config.json")

            workers = [threading.Thread(target=writer),
                       threading.Thread(target=reader)]
            for w in workers:
                w.start()
            for w in workers:
                w.join(timeout=10)
            self.assertEqual(errors, [])
            self.assertTrue(json.loads(path.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
