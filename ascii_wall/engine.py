"""Ядро рендера: RGB-кадр -> цветной ASCII -> RGB-изображение.

Пайплайн одного кадра:
    1. Кадр режется на ячейки (cols x rows).
    2. Для каждой ячейки считаются средний цвет и яркость (mean/max).
    3. Яркость проходит тон-коррекцию, сглаживание и дизеринг.
    4. По яркости выбирается индекс символа в рампе.
    5. Альфа-маски символов умножаются на цвет ячейки и складываются с фоном.
    6. Поверх накладываются bloom, виньетка, скан-линии, зерно и строка статуса.

Горячий путь векторизован на numpy, композитинг распараллелен по строкам.
PIL используется только для blur (на сетке символов) и текста.
"""

from __future__ import annotations

import time
from functools import lru_cache
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .glyphs import GlyphAtlas
from .settings import Settings

LUMA = np.array([0.2126, 0.7152, 0.0722], np.float32)


# ---------------------------------------------------------------------------
# вспомогательное
# ---------------------------------------------------------------------------
@lru_cache(maxsize=128)
def _hex_rgb(value: str) -> np.ndarray:
    """Разобрать #rrggbb один раз: цвета берутся из настроек на каждом кадре."""
    value = (value or "#000000").strip().lstrip("#")
    if len(value) == 3:
        value = "".join(c * 2 for c in value)
    try:
        return np.array([int(value[i:i + 2], 16) for i in (0, 2, 4)], np.float32)
    except Exception:
        return np.zeros(3, np.float32)


@lru_cache(maxsize=8)
def _bayer(size: int = 8) -> np.ndarray:
    """Матрица Байера в диапазоне [0, 1)."""
    if size <= 1:
        return np.zeros((1, 1), np.float32)
    m = np.zeros((1, 1), np.float32)
    while m.shape[0] < size:
        m = np.block([[4 * m, 4 * m + 2], [4 * m + 3, 4 * m + 1]])
    return (m / m.size).astype(np.float32)


def _safe_format(template: str, ctx: dict[str, Any]) -> str:
    class _D(dict):
        def __missing__(self, key):  # noqa: D401
            return "{" + key + "}"

    try:
        return template.format_map(_D(ctx))
    except Exception:
        return template


def _human_time(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


# ---------------------------------------------------------------------------
# движок
# ---------------------------------------------------------------------------
class AsciiEngine:
    """Рендерит кадры заданного размера. Не потокобезопасен сам по себе —
    вызывающий код должен сериализовать доступ (см. Pipeline)."""

    def __init__(self, settings: Settings, atlas: GlyphAtlas,
                 canvas_w: int, canvas_h: int):
        self.s = settings
        self.atlas = atlas
        self.cols = max(1, canvas_w // atlas.cell_w)
        self.rows = max(1, canvas_h // atlas.cell_h)
        self.out_w = self.cols * atlas.cell_w
        self.out_h = self.rows * atlas.cell_h

        self.status_context: dict[str, Any] = {}
        self._status_key: tuple | None = None
        self._status_img: tuple[np.ndarray, int, int] | None = None
        self._vignette_cells: np.ndarray | None = None
        self._bayer = _bayer(8)
        self._bayer_tile: np.ndarray | None = None
        self._dither_noise: np.ndarray | None = None
        self._dither_off = 0
        self._noise: np.ndarray | None = None
        self._noise_off = 0
        self._rng = np.random.default_rng(1234)
        self._noise_amp = 0
        self._grain_buf: np.ndarray | None = None

        self._buf16: np.ndarray | None = None
        self._out8: np.ndarray | None = None
        self._out_lut: np.ndarray | None = None
        self._out_lut_key: tuple[float, float, float] | None = None
        self.profile = False
        self.timings: dict[str, float] = {}
        self.reset()

    # ------------------------------------------------------------------
    def reset(self) -> None:
        self._lvl: np.ndarray | None = None
        self._colors: np.ndarray | None = None
        self._last_rgb: np.ndarray | None = None

    def update(self, settings: Settings) -> None:
        """Обновить «мягкие» параметры без пересборки атласа."""
        self.s = settings
        self._status_key = None
        self._vignette_cells = None

    # ------------------------------------------------------------------
    def _t(self, name: str, t0: float) -> None:
        if self.profile:
            self.timings[name] = self.timings.get(name, 0.0) + (time.perf_counter() - t0)

    def _ensure_vignette(self) -> None:
        if self._vignette_cells is not None:
            return
        s = self.s
        rows, cols = self.rows, self.cols
        mask = np.ones((rows, cols, 1), np.float32)
        if s.vignette > 0:
            x = np.linspace(-1.0, 1.0, cols, dtype=np.float32)
            y = np.linspace(-1.0, 1.0, rows, dtype=np.float32)
            r2 = (x[None, :] ** 2 + y[:, None] ** 2) / 2.0
            mask *= np.clip(1.0 - s.vignette * r2, 0.0, 1.0)[..., None]
        if s.scanlines > 0:
            row = np.ones((rows, 1, 1), np.float32)
            row[1::2, 0, 0] = max(0.0, 1.0 - s.scanlines)
            mask *= row
        self._vignette_cells = mask

    def _ensure_noise(self, amp: int) -> None:
        """Шумовой буфер чуть больше кадра: берём окно со сдвигом — без копий.

        Значения int8 интерпретируются как uint8, поэтому сложение с out8
        даёт знаковый сдвиг по модулю 256 (перенос визуально неотличим от шума).
        """
        if self._noise is not None and self._noise_amp == amp:
            return
        h, w = self.out_h, self.out_w
        self._noise = self._rng.integers(-amp, amp + 1, (h + 64, w + 64, 3),
                                         dtype=np.int8)
        self._noise_amp = amp
        self._noise_off = 0
        self._grain_buf = np.empty((h, w, 3), np.int16)

    # ------------------------------------------------------------------
    def _analyze(self, frame: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Кадр -> (индексы символов, яркость 0..1, цвета ячеек 0..255)."""
        s = self.s
        rows, cols = self.rows, self.cols

        if frame.ndim == 2:
            frame = np.repeat(frame[..., None], 3, axis=2)
        if frame.dtype != np.uint8:
            frame = frame.astype(np.uint8)
        if frame.shape[0] < 2 or frame.shape[1] < 2:
            frame = np.zeros((max(2, frame.shape[0]), max(2, frame.shape[1]), 3),
                             np.uint8)

        img = Image.fromarray(frame)

        # BOX-ресайз сразу в сетку символов: промежуточный кадр размером
        # с полотно не нужен (это была самая дорогая операция рендера).
        colors = np.asarray(img.resize((cols, rows), Image.BOX), np.float32)
        # Средняя яркость = яркость среднего цвета (яркость линейна).
        lvl = (colors @ LUMA) * (1.0 / 255.0)
        if s.sparkle > 0:
            gray = np.asarray(img.convert("L"), np.uint8)
            fh, fw = gray.shape
            if fh >= rows and fw >= cols:
                ys = (np.arange(rows) * fh // rows).astype(np.intp)
                xs = (np.arange(cols) * fw // cols).astype(np.intp)
                lmax = np.maximum.reduceat(
                    np.maximum.reduceat(gray, ys, axis=0), xs, axis=1)
            else:
                lmax = np.asarray(
                    Image.fromarray(gray).resize((cols, rows), Image.NEAREST))
            lvl = lvl * (1.0 - s.sparkle) + (lmax.astype(np.float32) / 255.0) * s.sparkle

        # --- тон ---------------------------------------------------------
        if abs(s.gamma - 1.0) > 1e-3:
            lvl = np.power(np.clip(lvl, 0.0, 1.0), max(0.05, s.gamma))
        lvl = (lvl - 0.5) * s.contrast + 0.5
        lvl *= s.brightness
        if s.invert:
            lvl = 1.0 - lvl

        # --- сглаживание во времени --------------------------------------
        a = float(np.clip(s.smoothing, 0.0, 0.95))
        if self._lvl is None or self._lvl.shape != lvl.shape:
            self._lvl = lvl.astype(np.float32)
            self._colors = colors.astype(np.float32)
        elif a > 0:
            lvl = self._lvl = self._lvl * a + lvl * (1.0 - a)
            colors = self._colors = self._colors * a + colors * (1.0 - a)
        else:
            self._lvl = lvl.astype(np.float32, copy=True)
            self._colors = colors.astype(np.float32, copy=True)
        colors = self._colors

        # --- виньетка и скан-линии (на сетке — визуально то же, но дешевле)
        if s.vignette > 0 or s.scanlines > 0:
            self._ensure_vignette()
            colors = colors * self._vignette_cells

        # --- «мягкое свечение» на сетке ----------------------------------
        if s.bloom > 0:
            colors = self._cell_bloom(colors)

        # --- дизеринг и выбор символа ------------------------------------
        lvl_color = np.clip(lvl, 0.0, 1.0)
        n = self.atlas.n
        if n > 1:
            step = 1.0 / (n - 1)
            if s.dither == "bayer" and s.dither_strength > 0:
                if self._bayer_tile is None:
                    b = self._bayer
                    ty = rows // b.shape[0] + 1
                    tx = cols // b.shape[1] + 1
                    self._bayer_tile = np.tile(b, (ty, tx))[:rows, :cols]
                lvl = lvl + (self._bayer_tile - 0.5) * (s.dither_strength * step)
            elif s.dither == "noise" and s.dither_strength > 0:
                if self._dither_noise is None:
                    # Один раз готовим шум с запасом, дальше берём окно со
                    # сдвигом — без создания RNG на каждом кадре.
                    self._dither_noise = self._rng.random(
                        (rows + 64, cols + 64), dtype=np.float32)
                oy = (self._dither_off * 7) % 64
                ox = (self._dither_off * 13) % 64
                self._dither_off = (self._dither_off + 1) % 64
                noise = self._dither_noise[oy:oy + rows, ox:ox + cols]
                lvl = lvl + (noise - 0.5) * (s.dither_strength * step)
            idx = np.clip((np.clip(lvl, 0.0, 1.0) * (n - 1)).astype(np.int32), 0, n - 1)
        else:
            idx = np.zeros((rows, cols), np.int32)

        return idx, lvl_color, colors

    # ------------------------------------------------------------------
    def render(self, frame: np.ndarray, ctx: dict[str, Any] | None = None) -> np.ndarray:
        """frame: (H, W, 3) uint8. Возвращает RGB uint8 размера out_h x out_w."""
        s = self.s
        h, w = self.out_h, self.out_w

        _t0 = time.perf_counter()
        idx, lvl_color, colors = self._analyze(frame)
        self._t('analyze', _t0)
        _t0 = time.perf_counter()

        # --- цвет и сборка -----------------------------------------------
        cols_rgb = self._apply_color(colors, lvl_color)
        c8 = np.clip(cols_rgb, 0, 255).astype(np.uint8)
        alpha = self.atlas.alpha[idx]                     # (rows, cols, ch, cw)
        alpha = alpha.transpose(0, 2, 1, 3).reshape(h, w)
        out8 = self._compose(alpha, c8)
        out8 = self._apply_output(out8)
        self._t('compose', _t0)
        _t0 = time.perf_counter()

        # --- зерно (опционально) -----------------------------------------
        if s.grain > 0:
            self._ensure_noise(max(1, int(s.grain * 40)))
            oy = (self._noise_off * 7) % 64
            ox = (self._noise_off * 13) % 64
            self._noise_off = (self._noise_off + 1) % 64
            tmp = self._grain_buf
            np.copyto(tmp, out8)
            tmp += self._noise[oy:oy + h, ox:ox + w]
            np.clip(tmp, 0, 255, out=tmp)
            out8[...] = tmp

        self._t('grain', _t0)
        _t0 = time.perf_counter()

        # --- строка статуса ----------------------------------------------
        if s.status:
            text = _safe_format(s.status_text, {
                "title": s.title,
                "cols": self.cols,
                "rows": self.rows,
                "fps": s.fps,
                "preset": s.preset_name,
                "time": _human_time((ctx or {}).get("time", 0.0)),
                **{k: v for k, v in (ctx or {}).items() if k != "time"},
            })
            out8 = self._draw_status(out8, text)

        self._t('status', _t0)
        self._last_rgb = out8
        return out8

    # ------------------------------------------------------------------
    def _apply_output(self, rgb: np.ndarray) -> np.ndarray:
        """Яркость/контраст/гамма готового изображения, а не выбора символов.

        Раньше `brightness` умножала только уровень, по которому выбирается
        глиф: картинка почти не светлела, менялось лишь распределение
        символов. Здесь параметры применяются к пикселям через LUT — это
        дёшево и предсказуемо.
        """
        s = self.s
        b = float(np.clip(s.output_brightness, 0.05, 4.0))
        c = float(np.clip(s.output_contrast, 0.05, 4.0))
        g = float(np.clip(s.output_gamma, 0.05, 4.0))
        key = (round(b, 3), round(c, 3), round(g, 3))
        if key != self._out_lut_key or self._out_lut is None:
            x = np.arange(256, dtype=np.float32) * (1.0 / 255.0)
            y = (x - 0.5) * c + 0.5
            y = np.clip(y, 0.0, 1.0)
            if abs(g - 1.0) > 1e-3:
                # gamma > 1 поднимает средние тона, < 1 — опускает.
                y = np.power(y, 1.0 / g)
            y = np.clip(y * b, 0.0, 1.0)
            self._out_lut = np.clip(y * 255.0 + 0.5, 0, 255).astype(np.uint8)
            self._out_lut_key = key
        if key == (1.0, 1.0, 1.0):
            return rgb
        return self._out_lut[rgb]

    # ------------------------------------------------------------------
    def _cell_bloom(self, colors: np.ndarray) -> np.ndarray:
        """Свечение на уровне ячеек: дёшево и без артефактов полного кадра."""
        s = self.s
        small = np.clip(colors, 0, 255).astype(np.uint8)
        img = Image.fromarray(small)
        radius = max(0.5, s.bloom_radius / max(1.0, (self.atlas.cell_w + self.atlas.cell_h) / 2))
        glow = np.asarray(img.filter(ImageFilter.GaussianBlur(radius)), np.float32)
        return colors + glow * (s.bloom * 1.1)

    def _apply_color(self, colors: np.ndarray, lvl: np.ndarray) -> np.ndarray:
        s = self.s
        c = colors
        mode = s.color_mode
        if mode in ("truecolor", "ansi256"):
            if abs(s.saturation - 1.0) > 1e-3:
                lum = (c @ LUMA)[..., None]
                c = lum + (c - lum) * s.saturation
            if abs(s.color_gain - 1.0) > 1e-3:
                c = c * s.color_gain
            if s.posterize and s.posterize >= 2:
                steps = float(s.posterize - 1)
                c = np.round(c / 255.0 * steps) / steps * 255.0
            tint = _hex_rgb(s.tint)
            if float(tint.min()) < 254:
                peak = max(1.0, float(tint.max()))
                c = c * (tint / peak)
            if mode == "ansi256":
                c = np.round(c / 51.0) * 51.0
            return np.clip(c, 0, 255)
        if mode == "duotone":
            dark = _hex_rgb(s.fg)[None, None, :]
            light = _hex_rgb(s.fg2)[None, None, :]
            t = np.clip(lvl, 0.0, 1.0)[..., None].astype(np.float32)
            return dark + (light - dark) * t
        return np.broadcast_to(_hex_rgb(s.fg), c.shape).astype(np.float32)

    # ------------------------------------------------------------------
    def _compose(self, alpha8: np.ndarray, c8: np.ndarray) -> np.ndarray:
        """alpha * color (+ фон). Планарная uint16-арифметика, без float."""
        h, w = self.out_h, self.out_w
        ch, cw = self.atlas.cell_h, self.atlas.cell_w
        if self._buf16 is None or self._buf16.shape[1:] != (h, w):
            self._buf16 = np.empty((3, h, w), np.uint16)
            self._out8 = np.empty((h, w, 3), np.uint8)
        buf, out = self._buf16, self._out8

        bg = _hex_rgb(self.s.bg)
        colors = np.repeat(np.repeat(
            np.ascontiguousarray(c8.transpose(2, 0, 1)), ch, axis=1), cw, axis=2)

        if bg.max() > 0:
            # colors планарный (3, h, w), поэтому и alpha/bg должны быть
            # планарными: иначе широковещание (3,h,w) x (h,w,1) падает.
            af = alpha8.astype(np.float32)[None] * (1.0 / 255.0)
            rgb = colors.astype(np.float32) * af
            rgb += bg[:, None, None] * (1.0 - af)
            out[:] = np.clip(rgb, 0, 255).astype(np.uint8).transpose(1, 2, 0)
            return out

        a16 = alpha8.astype(np.uint16)
        for k in range(3):
            np.multiply(a16, colors[k], out=buf[k])
        np.right_shift(buf, 8, out=buf)
        out[..., 0] = buf[0]
        out[..., 1] = buf[1]
        out[..., 2] = buf[2]
        return out

    # ------------------------------------------------------------------
    def _draw_status(self, rgb: np.ndarray, text: str) -> np.ndarray:
        key = (text, self.out_w, self.out_h, self.atlas.font_path,
               self.atlas.font_px, self.s.bg)
        if key != self._status_key:
            px = max(10, int(round(self.atlas.font_px * 0.8)))
            font = self.atlas.font(px)
            tmp = Image.new("RGBA", (1, 1))
            d = ImageDraw.Draw(tmp)
            box = d.textbbox((0, 0), text or " ", font=font)
            tw, th = max(1, box[2] - box[0]), max(1, box[3] - box[1])
            pad = max(4, px // 2)
            img = Image.new("RGBA", (tw + pad * 2, th + pad * 2), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            d.rounded_rectangle((0, 0, img.width - 1, img.height - 1), radius=pad,
                                fill=(0, 0, 0, 120))
            d.text((pad - box[0], pad - box[1]), text, font=font,
                   fill=(214, 232, 210, 230))
            arr = np.asarray(img, dtype=np.uint8)
            margin = max(8, px // 2)
            self._status_img = (arr, margin, max(0, self.out_h - margin - arr.shape[0]))
            self._status_key = key
        if not self._status_img:
            return rgb
        arr, x0, y0 = self._status_img
        ah, aw = arr.shape[:2]
        x1 = min(self.out_w, x0 + aw)
        y1 = min(self.out_h, y0 + ah)
        if x1 <= x0 or y1 <= y0:
            return rgb
        a = arr[:y1 - y0, :x1 - x0, 3:4].astype(np.float32) / 255.0
        if a.max() == 0:
            return rgb
        region = rgb[y0:y1, x0:x1].astype(np.float32)
        region = region * (1.0 - a) + arr[:y1 - y0, :x1 - x0, :3].astype(np.float32) * a
        rgb[y0:y1, x0:x1] = np.clip(region, 0, 255).astype(np.uint8)
        return rgb

    # ------------------------------------------------------------------
    @property
    def last_frame(self) -> np.ndarray | None:
        return self._last_rgb


# ---------------------------------------------------------------------------
def rgb_to_bgra(rgb: np.ndarray, out: np.ndarray | None = None) -> np.ndarray:
    """RGB -> BGRA для cairo.ImageSurface (FORMAT_RGB24)."""
    h, w = rgb.shape[:2]
    if out is None or out.shape[0] != h or out.shape[1] != w:
        out = np.empty((h, w, 4), np.uint8)
    out[..., 0] = rgb[..., 2]
    out[..., 1] = rgb[..., 1]
    out[..., 2] = rgb[..., 0]
    out[..., 3] = 255
    return out
