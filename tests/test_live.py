"""Фоновый слой обоев: PID-файл, перезагрузка и автозапуск."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from ascii_wall import live


class LiveProcessTests(unittest.TestCase):
    def test_pid_roundtrip_and_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "desktop.pid"
            self.assertIsNone(live.read_pid(path))
            live.claim(path=path)
            self.assertEqual(live.read_pid(path), os.getpid())
            live.release(path=path)
            self.assertIsNone(live.read_pid(path))
            self.assertFalse(path.exists())

    def test_stale_pid_is_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "desktop.pid"
            path.write_text("999999999", encoding="ascii")
            self.assertIsNone(live.read_pid(path))
            self.assertFalse(path.exists())

    def test_reload_and_stop_unknown_pid(self):
        self.assertFalse(live.request_reload(999999999))
        self.assertFalse(live.stop(999999999, timeout=0.1))

    def test_claim_if_free_rejects_second_instance(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "desktop.pid"
            with mock.patch.object(live, "_looks_like_wallpaper",
                                   return_value=True):
                self.assertIsNone(live.claim_if_free(os.getpid(), path))
                self.assertEqual(live.read_pid(path), os.getpid())
                self.assertEqual(live.claim_if_free(999999999, path),
                                 os.getpid())
                self.assertEqual(live.read_pid(path), os.getpid())
            live.release(os.getpid(), path)

    def test_looks_like_wallpaper_accepts_packaged_command(self):
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)",
             "ascii-wall", "--desktop-proto"])
        try:
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if live._looks_like_wallpaper(proc.pid):
                    break
                time.sleep(0.02)
            self.assertTrue(live._looks_like_wallpaper(proc.pid))
        finally:
            proc.terminate()
            proc.wait(timeout=2.0)

    def test_release_keeps_file_for_other_pid(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "desktop.pid"
            live.claim(os.getpid(), path)
            live.release(999999999, path)
            self.assertEqual(live.read_pid(path), os.getpid())
            live.release(os.getpid(), path)
            self.assertIsNone(live.read_pid(path))

    def test_lock_excludes_another_process_until_it_exits(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "desktop.lock"
            repo = Path(__file__).resolve().parents[1]
            env = dict(os.environ)
            env["PYTHONPATH"] = str(repo) + os.pathsep + env.get("PYTHONPATH", "")
            child = subprocess.Popen(
                [sys.executable, "-c",
                 "import sys, time\n"
                 "from ascii_wall import live\n"
                 "ok = live.acquire_lock(__import__('pathlib').Path(sys.argv[1]))\n"
                 "print('locked' if ok else 'busy', flush=True)\n"
                 "time.sleep(30)\n", str(lock)],
                stdout=subprocess.PIPE, env=env, text=True)
            try:
                self.assertEqual(child.stdout.readline().strip(), "locked")
                try:
                    self.assertFalse(live.acquire_lock(lock))
                finally:
                    live.release_lock()
            finally:
                child.terminate()
                child.wait(timeout=5)
                if child.stdout:
                    child.stdout.close()
            # Процесс-держатель завершился — блокировка снимается сама.
            try:
                self.assertTrue(live.acquire_lock(lock))
            finally:
                live.release_lock()

    def test_stop_terminates_real_background_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "desktop.pid"
            proc = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(30)",
                 "ascii_wall", "--desktop-proto"])
            try:
                live.claim(proc.pid, path)
                self.assertEqual(live.running(path), proc.pid)
                self.assertTrue(live.stop(proc.pid, timeout=2.0, path=path))
                self.assertIsNone(live.read_pid(path))
                self.assertEqual(proc.wait(timeout=2.0), -15)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2.0)


class AutostartTests(unittest.TestCase):
    def test_entry_starts_desktop_layer_not_fullscreen(self):
        text = live.autostart_text(
            "/usr/bin/python3", Path("/opt/ascii-wall"),
            Path("/home/u/.config/ascii-wall/config.json"))
        self.assertIn("--desktop-proto", text)
        self.assertNotIn("--live", text)
        self.assertIn("--config", text)
        self.assertIn("Path=/opt/ascii-wall", text)

    def test_write_and_remove(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "autostart" / "ascii-wall.desktop"
            self.assertFalse(live.autostart_enabled(path))
            live.write_autostart("/usr/bin/python3", Path(tmp), path=path)
            self.assertTrue(live.autostart_enabled(path))
            self.assertIn("--desktop-proto", path.read_text(encoding="utf-8"))
            live.remove_autostart(path)
            self.assertFalse(live.autostart_enabled(path))


if __name__ == "__main__":
    unittest.main()
