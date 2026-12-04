"""Экспорт ASCII-анимации в видео/GIF/PNG и сохранение кадров."""

from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path
from typing import Callable, Iterator, Optional

import numpy as np
from PIL import Image

from .pipeline import build_renderer
from .settings import Settings
from .sources import DemoSource, ffmpeg_bin, ffprobe_duration

ProgressFn = Callable[[int, int], None]


def _playback_speed(settings: Settings) -> float:
    """Скорость воспроизведения; 0 или мусор трактуем как 1x."""
    try:
        return max(0.05, float(settings.speed or 1.0))
    except (TypeError, ValueError):
        return 1.0


def _total_frames(duration: float, start: float, end: Optional[float],
                  fps: int, speed: float) -> int:
    """Сколько кадров даст отрезок [start, end) с учётом скорости."""
    end_at = min(duration, end) if end else duration
    seconds = max(0.0, (end_at - start) / max(0.05, speed))
    return max(1, int(seconds * fps))


# ---------------------------------------------------------------------------
def _frame_iter(settings: Settings, w: int, h: int, fps: int,
                start: float, end: Optional[float]) -> Iterator[tuple[float, np.ndarray]]:
    """Кадры источника в нужном размере, без пейсинга (для офлайн-рендера)."""
    kind = settings.source_kind
    src = settings.source
    speed = _playback_speed(settings)

    if kind == "demo" or not src or not os.path.exists(src):
        demo = DemoSource(settings, w, h)
        total = (end if end is not None else 12.0) - start
        n = max(1, int(total / speed * fps))
        for i in range(n):
            t = start + i / fps * speed
            yield t, demo._make(t)
        return

    if kind == "image":
        img = Image.open(src)
        img = img.convert("RGB")
        ratio = img.width / max(1, img.height)
        if ratio > w / h:
            nw, nh = w, max(1, int(round(w / ratio)))
        else:
            nh, nw = h, max(1, int(round(h * ratio)))
        img = img.resize((nw, nh), Image.LANCZOS)
        canvas = Image.new("RGB", (w, h), (0, 0, 0))
        canvas.paste(img, ((w - nw) // 2, (h - nh) // 2))
        frame = np.asarray(canvas, dtype=np.uint8)
        total = (end if end is not None else 10.0) - start
        n = max(1, int(total * fps))
        for i in range(n):
            yield start + i / fps, frame
        return

    cmd = [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-nostdin"]
    if start > 0.01:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", src]
    if end is not None and end > start:
        cmd += ["-t", f"{end - start:.3f}"]
    cmd += ["-an", "-vf",
            f"setpts=PTS/{speed:.6f},scale={w}:{h}:flags=lanczos,fps={fps}",
            "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    fb = w * h * 3
    try:
        assert proc.stdout is not None
        i = 0
        while True:
            data = proc.stdout.read(fb)
            if not data or len(data) < fb:
                break
            yield start + i / fps * speed, np.frombuffer(data, np.uint8).reshape(h, w, 3).copy()
            i += 1
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except Exception:
                proc.kill()


# ---------------------------------------------------------------------------
def _encoder(path: Path, w: int, h: int, fps: int) -> list[str]:
    suffix = path.suffix.lower()
    base = [ffmpeg_bin(), "-y", "-hide_banner", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{w}x{h}", "-r", str(fps), "-i", "-"]
    if suffix in (".mp4", ".mkv", ".mov"):
        base += ["-c:v", "libx264", "-preset", "medium", "-crf", "18",
                 "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                 "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2"]
    elif suffix == ".webm":
        base += ["-c:v", "libvpx-vp9", "-crf", "32", "-b:v", "0",
                 "-pix_fmt", "yuv420p"]
    elif suffix == ".gif":
        base += ["-vf", "split[a][b];[a]palettegen=stats_mode=diff[p];"
                       "[b][p]paletteuse=dither=bayer:bayer_scale=3", "-loop", "0"]
    else:
        raise ValueError(f"Неизвестный формат: {suffix}")
    base.append(str(path))
    return base


def export_media(settings: Settings, out_path: str | Path,
                 start: float = 0.0, end: Optional[float] = None,
                 fps: Optional[int] = None,
                 progress: ProgressFn | None = None,
                 cancel: threading.Event | None = None) -> tuple[bool, str]:
    """Отрендерить участок видео в файл. Возвращает (успех, сообщение)."""
    out_path = Path(out_path)
    fps = int(fps or settings.fps)
    atlas, engine = build_renderer(settings)
    w, h = engine.out_w, engine.out_h
    suffix = out_path.suffix.lower()

    # PNG-секвенция
    if suffix not in (".mp4", ".mkv", ".mov", ".webm", ".gif", ".png"):
        return False, "Поддерживаются .mp4, .webm, .gif и папка для PNG-секвенции"

    total = None
    if settings.source and settings.source_kind != "demo":
        dur = ffprobe_duration(settings.source)
        if dur > 0:
            speed = 1.0 if settings.source_kind == "image" else _playback_speed(settings)
            total = _total_frames(dur, start, end, fps, speed)
    elif settings.source_kind == "demo":
        demo_len = (end if end is not None else 12.0) - start
        total = max(1, int(demo_len / _playback_speed(settings) * fps))

    png_dir: Path | None = None
    if suffix == ".png":
        png_dir = out_path.with_suffix("")
        if png_dir.exists() and png_dir.is_file():
            return False, "Путь занят файлом"
        png_dir.mkdir(parents=True, exist_ok=True)
        proc = None
    else:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            proc = subprocess.Popen(_encoder(out_path, w, h, fps),
                                    stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        except Exception as exc:
            return False, f"Не удалось запустить ffmpeg: {exc}"

    count = 0
    ok = True
    msg = ""
    try:
        for i, (t, frame) in enumerate(_frame_iter(settings, w, h, fps, start, end)):
            if cancel is not None and cancel.is_set():
                ok, msg = False, "Отменено"
                break
            rgb = engine.render(frame, {"time": t})
            if png_dir is not None:
                Image.fromarray(rgb).save(png_dir / f"frame_{i:05d}.png")
            else:
                assert proc is not None and proc.stdin is not None
                try:
                    proc.stdin.write(rgb.tobytes())
                except (BrokenPipeError, OSError):
                    ok, msg = False, "ffmpeg прервал запись"
                    break
            count += 1
            if progress and (count % 3 == 0 or count == 1):
                try:
                    progress(count, total or 0)
                except Exception:
                    pass
        if progress:
            progress(count, total or count)
    finally:
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass
            # communicate() снова промывает stdin; после close это даёт
            # «flush of closed file», поэтому отвязываем его.
            proc.stdin = None
            if ok:
                _, err = proc.communicate(timeout=120)
                if proc.returncode != 0:
                    ok = False
                    msg = (err or b"").decode("utf-8", "replace").strip()[-400:]
            else:
                proc.kill()
                proc.wait()

    if ok and count == 0:
        return False, "Не удалось прочитать ни одного кадра"
    if ok:
        target = str(png_dir) if png_dir else str(out_path)
        return True, f"Готово: {count} кадров → {target}"
    return False, msg or "Ошибка экспорта"


def save_frame(rgb: np.ndarray, path: str | Path, quality: int = 92) -> Path:
    """Сохранить кадр (png/jpg — по расширению)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.fromarray(rgb)
    if path.suffix.lower() in (".jpg", ".jpeg"):
        img.save(path, quality=quality)
    else:
        img.save(path)
    return path
