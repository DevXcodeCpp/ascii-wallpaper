"""Модель настроек приложения.

Все параметры хранятся в одном плоском dataclass — так их удобно
сериализовать в JSON, сравнивать и привязывать к виджетам GUI.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

APP_DIR = Path(os.environ.get("XDG_CONFIG_HOME", "~/.config")).expanduser() / "ascii-wall"
CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME", "~/.cache")).expanduser() / "ascii-wall"
PRESET_DIR = APP_DIR / "presets"
CONFIG_FILE = APP_DIR / "config.json"


@dataclass
class Settings:
    # ---- источник -------------------------------------------------------
    source: str = ""                 # путь к файлу / устройству
    source_kind: str = "video"       # video | camera | image | demo
    loop: bool = True
    speed: float = 1.0
    start: float = 0.0
    fps: int = 15                    # целевой FPS воспроизведения

    # ---- полотно и глифы -------------------------------------------------
    canvas_w: int = 1280
    canvas_h: int = 720
    font_family: str = "DejaVu Sans Mono"
    font_size: int = 16              # высота символа в пикселях
    bold: bool = False
    charset: str = "dense"           # см. charsets.CHARSETS
    custom_charset: str = ""
    invert: bool = False

    # ---- тон (яркость -> символ) ----------------------------------------
    brightness: float = 1.10         # 0.2 .. 2.0
    contrast: float = 1.10           # 0.5 .. 2.0
    gamma: float = 0.95              # 0.3 .. 3.0
    sparkle: float = 0.45            # 0 .. 1, подмешивание максимума (снег, искры)
    smoothing: float = 0.35          # 0 .. 0.9, сглаживание во времени
    dither: str = "bayer"            # none | bayer | noise
    dither_strength: float = 0.50    # 0 .. 1

    # ---- цвет ------------------------------------------------------------
    color_mode: str = "truecolor"    # truecolor | ansi256 | duotone | mono
    saturation: float = 1.25         # 0 .. 3
    color_gain: float = 1.05         # 0.2 .. 2.5
    posterize: int = 0               # 0 = выкл, 2 .. 16 уровней
    tint: str = "#ffffff"            # цветовой фильтр (белый = без изменений)
    fg: str = "#2b1a05"              # duotone: тёмный / mono: цвет символов
    fg2: str = "#ffc46b"             # duotone: светлый
    bg: str = "#000000"              # фон

    # ---- вывод (после рендера движка) -----------------------------------
    # Эти параметры применяются к готовому изображению, а не к выбору
    # символов: яркость реально меняет яркость пикселей.
    output_brightness: float = 1.15  # 0.2 .. 2.0
    output_contrast: float = 1.0     # 0.5 .. 2.0
    output_gamma: float = 1.0        # 0.3 .. 3.0

    # ---- эффекты ---------------------------------------------------------
    bloom: float = 0.40              # 0 .. 2
    bloom_radius: int = 14           # 1 .. 40
    scanlines: float = 0.0           # 0 .. 1
    vignette: float = 0.35           # 0 .. 1
    grain: float = 0.0               # 0 .. 1

    # ---- питание и поведение ---------------------------------------------
    battery_saver: bool = True       # на батарее резать полотно и частоту
    pause_when_covered: bool = True  # не рендерить, если обои закрыты окном
    remember_window: bool = True     # сохранять размер окна настроек

    # ---- интерфейс --------------------------------------------------------
    language: str = "en"             # en | ru | auto

    # ---- оверлей ---------------------------------------------------------
    status: bool = True
    status_text: str = "{title}  |  {cols}x{rows}  |  {fps} fps"
    title: str = "WINTER NIGHT"

    # ---- служебное (не пользовательское) --------------------------------
    preset_name: str = field(default="Зимняя ночь", compare=False)
    window_w: int = field(default=1500, compare=False)
    window_h: int = field(default=900, compare=False)

    # ---- кэш предварительного рендера -----------------------------------
    use_cache: bool = True           # видео играет из готового ASCII-кэша
    cache_scale: float = 1.0         # 0.25 .. 1.0 от выбранного разрешения
    cache_limit_mb: int = 4096       # сколько старых кэшей держать на диске

    # ---------------------------------------------------------------------
    def __post_init__(self) -> None:
        # Старый конфиг или ручная правка могли дать неизвестный язык.
        if self.language not in ("auto", "ru", "en"):
            self.language = "en"        # по умолчанию интерфейс английский
        try:
            self.cache_scale = max(0.25, min(1.0, float(self.cache_scale)))
        except (TypeError, ValueError):
            self.cache_scale = 1.0
        try:
            self.cache_limit_mb = max(0, int(self.cache_limit_mb))
        except (TypeError, ValueError):
            self.cache_limit_mb = 4096

    def copy(self) -> "Settings":
        return copy.deepcopy(self)

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Settings":
        """Аккуратно собрать настройки из JSON, игнорируя мусор.

        Битый конфиг не должен ронять приложение: каждое значение
        приводится к типу поля, а несовместимые ключи пропускаются.
        """
        fields = {f.name: f for f in dataclasses.fields(cls)}
        clean: dict[str, Any] = {}
        for key, value in data.items():
            f = fields.get(key)
            if f is None:
                continue
            target = f.type
            try:
                if target in (int, "int"):
                    value = int(value)
                elif target in (float, "float"):
                    value = float(value)
                elif target in (bool, "bool"):
                    if isinstance(value, str):
                        value = value.strip().lower() in ("1", "true", "yes", "on")
                    else:
                        value = bool(value)
                elif target in (str, "str"):
                    value = str(value)
            except (TypeError, ValueError):
                continue
            clean[key] = value
        try:
            s = cls(**clean)
        except (TypeError, ValueError):
            return cls()
        s.fps = max(1, min(120, int(s.fps)))
        s.font_size = max(6, min(64, int(s.font_size)))
        s.canvas_w = max(320, min(3840, int(s.canvas_w)))
        s.canvas_h = max(180, min(2160, int(s.canvas_h)))
        return s

    # ---- файлы -----------------------------------------------------------
    def save(self, path: Path | None = None) -> Path:
        """Атомарно сохранить настройки.

        Фоновый слой читает config.json раз в секунду. Прямая запись могла
        дать ему недописанный JSON и сбросить обои на defaults, поэтому
        пишем во временный файл и подменяем его через os.replace.
        """
        path = Path(path) if path else CONFIG_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        # Уникальный файл на каждую запись: два потока/процесса не должны
        # делить один tmp и мешать друг другу делать os.replace.
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(self.to_json())
            os.replace(tmp, path)
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return path

    @classmethod
    def try_load(cls, path: Path | None = None) -> "Settings | None":
        """Прочитать настройки или вернуть None, не подменяя их defaults."""
        path = Path(path) if path else CONFIG_FILE
        try:
            return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except Exception:
            return None

    @classmethod
    def load(cls, path: Path | None = None, retries: int = 0,
             delay: float = 0.05) -> "Settings":
        path = Path(path) if path else CONFIG_FILE
        for attempt in range(max(1, retries + 1)):
            loaded = cls.try_load(path)
            if loaded is not None:
                return loaded
            if attempt < retries:
                time.sleep(delay)
        return cls()

    # ---- удобные производные --------------------------------------------
    @property
    def frame_interval(self) -> float:
        return 1.0 / max(1, self.fps)

    def derive_signature(self) -> tuple:
        """Параметры, требующие пересборки атласа/сетки."""
        return (
            self.canvas_w, self.canvas_h, self.font_family, self.font_size,
            self.bold, self.charset, self.custom_charset,
        )


# ---------------------------------------------------------------------------
# Встроенные пресеты
# ---------------------------------------------------------------------------
BUILTIN_PRESETS: dict[str, dict[str, Any]] = {
    "Зимняя ночь": {
        "color_mode": "truecolor", "charset": "dense", "font_size": 16,
        "saturation": 1.25, "color_gain": 1.05, "sparkle": 0.45,
        "smoothing": 0.4, "dither": "bayer", "dither_strength": 0.5,
        "bloom": 0.4, "bloom_radius": 14, "vignette": 0.4, "scanlines": 0.0,
        "grain": 0.0, "brightness": 1.05, "contrast": 1.1, "gamma": 0.95,
        "status": True, "status_text": "{title}  |  {cols}x{rows}  |  {fps} fps",
        "title": "WINTER NIGHT", "preset_name": "Зимняя ночь",
    },
    "Зелёный терминал": {
        "color_mode": "duotone", "charset": "shades", "font_size": 18,
        "fg": "#001b00", "fg2": "#7dff7d", "saturation": 1.0,
        "sparkle": 0.3, "dither": "bayer", "dither_strength": 0.7,
        "bloom": 0.55, "bloom_radius": 10, "vignette": 0.5,
        "scanlines": 0.18, "grain": 0.05, "contrast": 1.15,
        "status": True, "status_text": "{title}  //  {cols}x{rows}  //  {fps} fps",
        "title": "TERMINAL", "preset_name": "Зелёный терминал",
    },
    "Неон": {
        "color_mode": "truecolor", "charset": "dense", "font_size": 15,
        "saturation": 1.7, "color_gain": 1.2, "sparkle": 0.5,
        "bloom": 0.8, "bloom_radius": 18, "vignette": 0.35,
        "scanlines": 0.12, "dither": "bayer", "dither_strength": 0.35,
        "status": True, "title": "NEON", "preset_name": "Неон",
    },
    "Матрица": {
        "color_mode": "duotone", "charset": "code", "font_size": 16,
        "fg": "#001100", "fg2": "#39ff6a", "sparkle": 0.6,
        "bloom": 0.45, "bloom_radius": 8, "vignette": 0.6,
        "scanlines": 0.25, "dither": "none", "contrast": 1.25,
        "status": False, "title": "MATRIX", "preset_name": "Матрица",
    },
    "Газета": {
        "color_mode": "mono", "charset": "shades", "font_size": 18,
        "fg": "#e9e4d8", "bg": "#0d0d0b", "sparkle": 0.3,
        "bloom": 0.1, "vignette": 0.5, "dither": "noise", "dither_strength": 0.35,
        "status": True, "title": "NEWSPRINT", "preset_name": "Газета",
    },
    "Точки": {
        "color_mode": "truecolor", "charset": "dots", "font_size": 18,
        "sparkle": 0.7, "bloom": 0.6, "bloom_radius": 16, "vignette": 0.3,
        "saturation": 1.4, "dither": "none", "status": False,
        "title": "DOTS", "preset_name": "Точки",
    },
    "Без эффектов": {
        "color_mode": "truecolor", "charset": "dense", "font_size": 16,
        "bloom": 0.0, "vignette": 0.0, "scanlines": 0.0, "grain": 0.0,
        "smoothing": 0.2, "sparkle": 0.35, "dither": "bayer",
        "status": False, "title": "RAW", "preset_name": "Без эффектов",
    },
}


def builtin_preset(name: str) -> Settings:
    data = dict(BUILTIN_PRESETS[name])
    s = Settings.from_dict(data)
    s.preset_name = name
    return s


def apply_preset(base: Settings, name: str) -> Settings:
    """Preset поверх текущего источника/канваса (источник сохраняем)."""
    data = dict(BUILTIN_PRESETS[name])
    data.pop("canvas_w", None)
    data.pop("canvas_h", None)
    merged = base.copy()
    for key, value in data.items():
        if hasattr(merged, key):
            setattr(merged, key, value)
    merged.preset_name = name
    return merged


def user_presets() -> dict[str, Path]:
    PRESET_DIR.mkdir(parents=True, exist_ok=True)
    return {p.stem: p for p in sorted(PRESET_DIR.glob("*.json"))}


def save_user_preset(settings: Settings, name: str) -> Path:
    PRESET_DIR.mkdir(parents=True, exist_ok=True)
    safe = "".join(c for c in name if c not in '/\\:*?"<>|').strip() or "preset"
    path = PRESET_DIR / f"{safe}.json"
    settings.save(path)
    return path


def load_user_preset(path: Path) -> Settings:
    return Settings.load(path)
