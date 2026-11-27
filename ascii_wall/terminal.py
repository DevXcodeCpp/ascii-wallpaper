"""Проигрывание ASCII-арта прямо в терминале (ANSI truecolor)."""

from __future__ import annotations

import shutil
import sys
import time
from typing import Optional

import numpy as np

from . import charsets
from .engine import AsciiEngine
from .glyphs import GlyphAtlas
from .settings import Settings
from .sources import DemoSource, make_source


def _ansi_frame(idx: np.ndarray, colors: np.ndarray, chars: str,
                bg: tuple[int, int, int] = (0, 0, 0)) -> str:
    rows, cols = idx.shape
    out: list[str] = ["\x1b[H"]
    rgb = np.clip(colors, 0, 255).astype(np.uint8)
    for r in range(rows):
        last = None
        parts: list[str] = []
        row_idx = idx[r]
        row_col = rgb[r]
        for c in range(cols):
            ch = chars[row_idx[c]]
            if ch == " ":
                if last is not None:
                    parts.append("\x1b[0m")
                    last = None
                parts.append(" ")
                continue
            cur = (int(row_col[c, 0]), int(row_col[c, 1]), int(row_col[c, 2]))
            if cur != last:
                parts.append(f"\x1b[38;2;{cur[0]};{cur[1]};{cur[2]}m")
                last = cur
            parts.append(ch)
        out.append("".join(parts) + "\x1b[0m")
    return "\n".join(out)


def play_terminal(settings: Settings, fps: int = 15,
                  duration: Optional[float] = None) -> int:
    """Запустить плеер. Возвращает код выхода."""
    size = shutil.get_terminal_size((100, 32))
    cols = max(20, size.columns)
    rows = max(8, size.lines - 1)
    settings = settings.copy()
    settings.fps = max(1, int(fps))

    chars = charsets.resolve(settings.charset, settings.custom_charset)
    atlas = GlyphAtlas.build(chars, settings.font_family, 16, settings.bold)
    canvas_w = cols * atlas.cell_w
    canvas_h = rows * atlas.cell_h
    engine = AsciiEngine(settings, atlas, canvas_w, canvas_h)

    source = make_source(settings, engine.out_w, engine.out_h)
    source.start()

    sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[2J")
    sys.stdout.flush()
    started = time.monotonic()
    interval = 1.0 / max(1, fps)
    last_status = 0.0
    try:
        while True:
            frame_start = time.monotonic()
            if duration and frame_start - started > duration:
                break
            seq, frame = source.get(0.25)
            if frame is None:
                continue
            idx, lvl, colors = engine._analyze(frame)
            text = _ansi_frame(idx, colors, chars)
            src = source
            pos = src.position if src else 0.0
            dur = src.duration if src else 0.0
            status = (f"\x1b[0m\x1b[7m {settings.title[:24]:<24} "
                      f"| {settings.fps} fps | {engine.cols}x{engine.rows} "
                      f"| {int(pos)//60:02d}:{int(pos)%60:02d}"
                      + (f" / {int(dur)//60:02d}:{int(dur)%60:02d}" if dur else "")
                      + " | Ctrl+C \x1b[0m")
            sys.stdout.write(text + "\n" + status[: max(0, size.columns)])
            sys.stdout.flush()
            last_status = time.monotonic()
            delay = interval - (last_status - frame_start)
            if delay > 0:
                time.sleep(delay)
    except KeyboardInterrupt:
        pass
    finally:
        source.stop()
        sys.stdout.write("\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()
    return 0
