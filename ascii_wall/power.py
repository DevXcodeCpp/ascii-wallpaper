"""Ограничения под питание от батареи.

На батарее приложение не должно съедать больше, чем нужно для «живой»
картинки: полотно ужимается до 1280×720, частота — до 12 кадров/с,
а дорогие эффекты (искры, bloom, зерно) отключаются.
На сети ограничений нет — работают настройки пользователя как есть.

Правила применяются к *эффективным* настройкам (копии), поэтому в
конфиге и в GUI остаются значения пользователя: вернули заряд — всё
снова работает в полном качестве без ручной правки.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from .settings import Settings

BATTERY_CANVAS_W = 1280
BATTERY_CANVAS_H = 720
BATTERY_FPS = 12

_SUPPLY = Path("/sys/class/power_supply")

# /sys читается несколько раз в секунду (GUI + слой обоев), а состояние
# питания меняется гораздо реже. Двух секунд достаточно, чтобы реакция
# на смену источника оставалась мгновенной.
_CACHE_TTL = 2.0
_cache_at = 0.0
_cache_value: bool | None = None


def enabled(settings: Settings | None = None) -> bool:
    """Пользователь может отключить ограничения в настройках или env."""
    if os.environ.get("ASCII_WALL_NO_POWER_LIMIT"):
        return False
    if settings is not None and not settings.battery_saver:
        return False
    return True


def _read_power_state() -> bool | None:
    try:
        supplies = list(_SUPPLY.iterdir())
    except OSError:
        return None
    seen = False
    for path in supplies:
        if not path.name.startswith("AC"):
            continue
        try:
            online = (path / "online").read_text().strip()
        except OSError:
            continue
        seen = True
        if online == "1":
            return False
    if seen:
        return True
    for path in supplies:
        if not path.name.startswith("BAT"):
            continue
        try:
            status = (path / "status").read_text().strip().lower()
        except OSError:
            continue
        if status.startswith("discharg"):
            return True
        if status.startswith("charg"):
            return False
    return None


def clear_cache() -> None:
    """Сбросить кэш (тесты, ручное переключение источника)."""
    global _cache_at, _cache_value
    _cache_at = 0.0
    _cache_value = None


def on_battery() -> bool | None:
    """True — батарея, False — сеть, None — не понять (с кэшем на 2 с)."""
    global _cache_at, _cache_value
    now = time.monotonic()
    if _cache_at and now - _cache_at < _CACHE_TTL:
        return _cache_value
    _cache_value = _read_power_state()
    _cache_at = now
    return _cache_value


def limited(settings: Settings) -> tuple[Settings, bool]:
    """Настройки с учётом питания и признак «ограничения включены»."""
    if not enabled(settings) or on_battery() is not True:
        return settings, False
    s = settings.copy()
    capped = False
    if s.fps > BATTERY_FPS:
        s.fps = BATTERY_FPS
        capped = True
    if s.canvas_w > BATTERY_CANVAS_W or s.canvas_h > BATTERY_CANVAS_H:
        scale = min(BATTERY_CANVAS_W / max(1, s.canvas_w),
                    BATTERY_CANVAS_H / max(1, s.canvas_h))
        s.canvas_w = max(320, int(s.canvas_w * scale) // 2 * 2)
        s.canvas_h = max(180, int(s.canvas_h * scale) // 2 * 2)
        capped = True
    # Дорогие эффекты на батарее выключаем: они заметно влияют на CPU,
    # но не на читаемость ASCII. Флаг `capped` относится только к полотну
    # и частоте, чтобы GUI не показывал «снижено качество» из-за эффектов.
    if s.sparkle > 0:
        s.sparkle = 0.0
    if s.bloom > 0:
        s.bloom = 0.0
    if s.grain > 0:
        s.grain = 0.0
    return s, capped


def describe(settings: Settings | None = None) -> str:
    """Короткая строка для интерфейса."""
    state = on_battery()
    if settings is not None and not settings.battery_saver:
        return "Оптимизация от батареи выключена"
    if state is True:
        return f"Батарея: до {BATTERY_CANVAS_W}×{BATTERY_CANVAS_H}, {BATTERY_FPS} fps"
    if state is False:
        return "Сеть: ограничений нет"
    return "Питание: не определено"
