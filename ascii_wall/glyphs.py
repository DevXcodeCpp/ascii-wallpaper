"""Атлас глифов.

Один раз рендерим все символы набора в монохромные альфа-маски нужного
размера ячейки. Движок затем «собирает» кадр быстрой перестановкой (gather)
этих масок и умножением на цвет ячейки. Это на порядок быстрее, чем рисовать
текст посимвольно на каждом кадре.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import fonts

# Символы, которые лучше рисовать прямоугольниками/паттернами: так они
# стыкуются без щелей между строками.
_BLOCK_CHARS = set("█▓▒░▀▄▌▐▁▂▃▄▅▆▇")


@lru_cache(maxsize=32)
def _load_font(path: str, px: int) -> ImageFont.FreeTypeFont:
    """Загрузить шрифт с базовым раскладчиком.

    После импорта GTK/Pango глобально подхватывается RAQM/HarfBuzz, и
    PIL в этом процессе начинает считать ширину глифов в единицах шрифта
    (ячейка раздувается в сотни раз). Нам не нужен complex shaping —
    только моноширинные глифы, поэтому BASIC надёжнее и быстрее.
    """
    basic = getattr(ImageFont.Layout, "BASIC", None)
    if basic is not None:
        try:
            return ImageFont.truetype(path, int(px), layout_engine=basic)
        except Exception:
            pass
    return ImageFont.truetype(path, int(px))


def _block_mask(ch: str, w: int, h: int) -> np.ndarray | None:
    """Гарантированно бесшовные маски для псевдографики."""
    if ch not in _BLOCK_CHARS:
        return None
    if h < 2 or w < 1:
        return np.full((h, w), 255, np.uint8)
    yy, xx = np.mgrid[0:h, 0:w]
    if ch == "█":
        m = np.full((h, w), 255, np.uint8)
    elif ch == "▀":
        m = np.where(yy < h // 2, 255, 0).astype(np.uint8)
    elif ch == "▄":
        m = np.where(yy >= h // 2, 255, 0).astype(np.uint8)
    elif ch == "▌":
        m = np.where(xx < w // 2, 255, 0).astype(np.uint8)
    elif ch == "▐":
        m = np.where(xx >= w // 2, 255, 0).astype(np.uint8)
    elif ch == "░":
        m = np.where((yy % 3 != 0) & (xx % 3 != 0), 90, 0).astype(np.uint8)
    elif ch == "▒":
        m = np.where((yy % 2 == 0) ^ (xx % 2 == 0), 170, 60).astype(np.uint8)
    elif ch == "▓":
        m = np.where((yy % 4 == 0) & (xx % 4 == 0), 120, 235).astype(np.uint8)
    elif ch == "▁":
        m = np.where(yy >= h * 7 // 8, 255, 0).astype(np.uint8)
    elif ch == "▂":
        m = np.where(yy >= h * 6 // 8, 255, 0).astype(np.uint8)
    elif ch == "▃":
        m = np.where(yy >= h * 5 // 8, 255, 0).astype(np.uint8)
    elif ch == "▅":
        m = np.where(yy >= h * 3 // 8, 255, 0).astype(np.uint8)
    elif ch == "▆":
        m = np.where(yy >= h * 2 // 8, 255, 0).astype(np.uint8)
    elif ch == "▇":
        m = np.where(yy >= h * 1 // 8, 255, 0).astype(np.uint8)
    else:  # ▄ уже обработан
        m = np.full((h, w), 255, np.uint8)
    return m


class GlyphAtlas:
    """Неизменяемый набор альфа-масок: (n, cell_h, cell_w) uint8."""

    __slots__ = ("chars", "cell_w", "cell_h", "alpha", "font_path", "font_px")

    def __init__(self, chars: str, cell_w: int, cell_h: int,
                 alpha: np.ndarray, font_path: str, font_px: int):
        self.chars = chars
        self.cell_w = max(1, int(cell_w))
        self.cell_h = max(1, int(cell_h))
        self.alpha = alpha
        self.font_path = font_path
        self.font_px = font_px

    @property
    def n(self) -> int:
        return len(self.chars)

    # ------------------------------------------------------------------
    @classmethod
    def build(cls, chars: str, family: str, font_px: int, bold: bool = False,
              supersample: int = 3) -> "GlyphAtlas":
        font_px = max(6, int(font_px))
        path = fonts.find_font(family, bold)
        ss = max(1, int(supersample))
        font = _load_font(path, font_px * ss)
        ascent, descent = font.getmetrics()

        # Ширина ячейки — максимальный шаг среди символов (моноширинный шрифт
        # даёт одинаковый, но на всякий случай берём максимум).
        advance = 0.0
        boxes = []
        for ch in chars:
            try:
                adv = font.getlength(ch)
                box = font.getbbox(ch)
            except Exception:
                adv, box = font_px * 0.6, (0, 0, 1, 1)
            advance = max(advance, adv)
            if ch.strip():
                boxes.append(box)
        if boxes:
            top = min(b[1] for b in boxes)
            bottom = max(b[3] for b in boxes)
            # Иногда глифы выходят за метрики — расширяем ячейку.
            top = min(top, 0)
            bottom = max(bottom, ascent + descent)
        else:
            top, bottom = 0, ascent + descent

        cell_h_ss = max(bottom - top, 1)
        cell_w_ss = max(int(round(advance)), 1)
        cell_w = max(1, int(round(cell_w_ss / ss)))
        cell_h = max(1, int(round(cell_h_ss / ss)))

        masks = np.zeros((len(chars), cell_h, cell_w), np.uint8)
        for i, ch in enumerate(chars):
            special = _block_mask(ch, cell_w, cell_h)
            if special is not None:
                masks[i] = special
                continue
            if ch == " ":
                continue
            img = Image.new("L", (cell_w_ss, cell_h_ss), 0)
            draw = ImageDraw.Draw(img)
            # Центрируем глиф по горизонтали, по вертикали — по общей рамке.
            try:
                bbox = font.getbbox(ch)
                width = bbox[2] - bbox[0]
            except Exception:
                width = cell_w_ss
            x = (cell_w_ss - width) / 2.0 - (bbox[0] if bbox else 0)
            draw.text((x, -top), ch, font=font, fill=255)
            img = img.resize((cell_w, cell_h), Image.LANCZOS)
            masks[i] = np.asarray(img, dtype=np.uint8)

        return cls(chars, cell_w, cell_h, masks, path, font_px)

    # ------------------------------------------------------------------
    def cell_size(self) -> tuple[int, int]:
        return self.cell_w, self.cell_h

    def measure(self, text: str, size: int | None = None,
                bold: bool = False) -> tuple[int, int]:
        """Размер строки в пикселях тем же шрифтом."""
        px = int(size or self.font_px)
        font = _load_font(self.font_path, px)
        box = font.getbbox(text or " ")
        ascent, descent = font.getmetrics()
        w = int(round(font.getlength(text))) if text else 0
        return w, max(ascent + descent, box[3] - min(0, box[1]))

    def font(self, size: int | None = None, bold: bool = False) -> ImageFont.FreeTypeFont:
        return _load_font(self.font_path, int(size or self.font_px))
