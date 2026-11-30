"""Ограничения питания: батарея режет полотно и частоту, сеть — нет."""

import os
import unittest
from unittest import mock

from ascii_wall import power
from ascii_wall.settings import Settings


class PowerPolicyTest(unittest.TestCase):
    def test_battery_caps_canvas_and_fps(self):
        s = Settings(fps=30, canvas_w=1920, canvas_h=1080)
        with mock.patch.object(power, "on_battery", return_value=True), \
                mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ASCII_WALL_NO_POWER_LIMIT", None)
            effective, capped = power.limited(s)
        self.assertTrue(capped)
        self.assertEqual(effective.fps, power.BATTERY_FPS)
        self.assertLessEqual(effective.canvas_w, power.BATTERY_CANVAS_W)
        self.assertLessEqual(effective.canvas_h, power.BATTERY_CANVAS_H)
        # Дорогие эффекты на батарее выключены.
        self.assertEqual(effective.sparkle, 0.0)
        self.assertEqual(effective.bloom, 0.0)
        self.assertEqual(effective.grain, 0.0)
        # Исходные настройки пользователя не портятся.
        self.assertEqual(s.canvas_w, 1920)
        self.assertEqual(s.fps, 30)

    def test_small_settings_untouched(self):
        s = Settings(fps=8, canvas_w=960, canvas_h=540)
        with mock.patch.object(power, "on_battery", return_value=True):
            effective, capped = power.limited(s)
        self.assertFalse(capped)
        self.assertEqual(effective.fps, 8)
        self.assertEqual(effective.canvas_w, 960)
        self.assertEqual(effective.sparkle, 0.0)
        self.assertEqual(effective.bloom, 0.0)

    def test_ac_has_no_limits(self):
        s = Settings(fps=30, canvas_w=2560, canvas_h=1440)
        with mock.patch.object(power, "on_battery", return_value=False):
            effective, capped = power.limited(s)
        self.assertFalse(capped)
        self.assertIs(effective, s)
        self.assertEqual(effective.canvas_w, 2560)

    def test_opt_out(self):
        s = Settings(fps=30, canvas_w=1920, canvas_h=1080)
        with mock.patch.object(power, "on_battery", return_value=True), \
                mock.patch.dict(os.environ, {"ASCII_WALL_NO_POWER_LIMIT": "1"}):
            effective, capped = power.limited(s)
        self.assertFalse(capped)
        self.assertIs(effective, s)

    def test_disabled_in_settings(self):
        s = Settings(fps=30, canvas_w=1920, canvas_h=1080,
                     battery_saver=False)
        with mock.patch.object(power, "on_battery", return_value=True), \
                mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ASCII_WALL_NO_POWER_LIMIT", None)
            effective, capped = power.limited(s)
        self.assertFalse(capped)
        self.assertIs(effective, s)
        self.assertEqual(effective.canvas_w, 1920)
        self.assertEqual(effective.fps, 30)
        self.assertIn("выключена", power.describe(s))

    def test_power_state_cached(self):
        power.clear_cache()
        with mock.patch.object(power, "_read_power_state",
                               side_effect=[True, False]) as read:
            self.assertTrue(power.on_battery())
            self.assertTrue(power.on_battery())   # из кэша
            self.assertEqual(read.call_count, 1)
            power.clear_cache()
            self.assertFalse(power.on_battery())  # перечитали
            self.assertEqual(read.call_count, 2)


if __name__ == "__main__":
    unittest.main()
