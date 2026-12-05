"""Дисковый кэш готовых ASCII-кадров.

Кэш создаётся один раз на связку «источник + настройки рендера» и хранит
уже отрендеренные RGB-кадры. При воспроизведении ffmpeg и AsciiEngine
больше не нужны: CacheSource читает кадры с SSD порциями в RAM и отдаёт
их по исходному FPS.

Структура:

    <CACHE_DIR>/frames/<key>/frames.bin   — подряд идущие RGB-кадры
    <CACHE_DIR>/frames/<key>/meta.json    — параметры и контроль целостности
    <CACHE_DIR>/library.json              — сохранённые пользователем обои

Ключ считается по stat источника и всем настройкам, влияющим на картинку.
Изменили источник, FPS, шрифт или эффект — получаем новый каталог, а старый
удаляется при превышении лимита (записи библиотеки не трогаем).
"""

from __future__ import annotations

import collections
import fcntl
import hashlib
import json
import math
import os
import shutil
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterable

import numpy as np
from PIL import Image, ImageOps

from .settings import CACHE_DIR, Settings
from .sources import FrameSource, ffprobe_duration

META_VERSION = 1
META_NAME = "meta.json"
FRAMES_NAME = "frames.bin"
LIBRARY_NAME = "library.json"
PREVIEW_NAME = "preview.jpg"
PREVIEW_GIF = "preview.gif"
PREVIEW_MARKER = "preview.version"
PREVIEW_VERSION = "2"
PREVIEW_W = 320
PREVIEW_H = 180
# Показываем только начало ролика: несколько секунд в обычной скорости.
PREVIEW_SECONDS = 3.0
PREVIEW_MAX_FPS = 12

#: FPS и скорость уже учтены в количестве кадров, поэтому входят в ключ.
#: Цвета/эффекты/подпись меняют пиксели — тоже входят.
RENDER_FIELDS = (
    "canvas_w", "canvas_h", "font_family", "font_size", "bold",
    "charset", "custom_charset", "invert",
    "brightness", "contrast", "gamma", "sparkle", "smoothing",
    "dither", "dither_strength",
    "color_mode", "saturation", "color_gain", "posterize",
    "tint", "fg", "fg2", "bg",
    "output_brightness", "output_contrast", "output_gamma",
    "bloom", "bloom_radius", "scanlines", "vignette", "grain",
    "status", "status_text", "title", "fps", "speed", "cache_scale",
)

#: Сколько кадров читать с диска за один раз. Достаточно, чтобы не дёргать
#: файл на каждом кадре, но мало даже для 4K: память остаётся ограниченной.
RAM_BATCH = 10


class CacheCancelled(Exception):
    """Предварительный рендер отменён (сменились настройки или источник)."""


# ---------------------------------------------------------------------------
# пути и ключи
# ---------------------------------------------------------------------------
def _base(base: Path | None = None) -> Path:
    return Path(base) if base is not None else CACHE_DIR


def frames_root(base: Path | None = None) -> Path:
    return _base(base) / "frames"


def library_file(base: Path | None = None) -> Path:
    return _base(base) / LIBRARY_NAME


def _cacheable(settings: Settings) -> bool:
    src = str(settings.source or "")
    return (settings.source_kind == "video" and bool(src)
            and os.path.isfile(src))


def _source_identity(settings: Settings) -> dict:
    path = Path(settings.source).expanduser().resolve()
    st = path.stat()
    return {
        "path": str(path),
        "size": int(st.st_size),
        "mtime_ns": int(st.st_mtime_ns),
    }


def _key_payload(settings: Settings) -> dict:
    payload = {
        "version": META_VERSION,
        "source": _source_identity(settings),
        "render": {name: getattr(settings, name) for name in RENDER_FIELDS},
    }
    return payload


def cache_key(settings: Settings) -> str | None:
    """Стабильный ключ кэша или None, если источник не кэшируется."""
    if not _cacheable(settings):
        return None
    try:
        payload = _key_payload(settings)
    except OSError:
        return None
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def cache_dir(settings: Settings, base: Path | None = None) -> Path | None:
    key = cache_key(settings)
    return frames_root(base) / key if key else None


def build_settings(settings: Settings) -> Settings:
    """Настройки для кадра кэша: canvas_scale уменьшает сетку символов."""
    s = settings.copy()
    try:
        scale = float(s.cache_scale)
    except (TypeError, ValueError):
        scale = 1.0
    scale = max(0.25, min(1.0, scale))
    s.canvas_w = max(320, int(s.canvas_w * scale) // 2 * 2)
    s.canvas_h = max(180, int(s.canvas_h * scale) // 2 * 2)
    return s


# ---------------------------------------------------------------------------
# метаданные
# ---------------------------------------------------------------------------
def _write_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp",
                               dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception:
        try:
            Path(tmp).unlink(missing_ok=True)
        except OSError:
            pass
        raise


def read_meta(path: Path | str) -> dict | None:
    try:
        data = json.loads((Path(path) / META_NAME).read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _meta_valid(meta: dict | None, settings: Settings, path: Path,
                key: str) -> bool:
    if not meta:
        return False
    if meta.get("meta_version") != META_VERSION or meta.get("key") != key:
        return False
    try:
        count = int(meta["frame_count"])
        width = int(meta["width"])
        height = int(meta["height"])
        frame_bytes = int(meta["frame_bytes"])
    except (KeyError, TypeError, ValueError):
        return False
    if count <= 0 or width <= 0 or height <= 0:
        return False
    if frame_bytes != width * height * 3:
        return False
    try:
        size = (path / FRAMES_NAME).stat().st_size
    except OSError:
        return False
    return size == count * frame_bytes


def load_cache(settings: Settings, base: Path | None = None
               ) -> tuple[Path, dict] | None:
    """Вернуть (каталог, метаданные), если кэш существует и цел."""
    key = cache_key(settings)
    if not key:
        return None
    path = frames_root(base) / key
    meta = read_meta(path)
    if not _meta_valid(meta, settings, path, key):
        return None
    return path, meta


def cache_stats(base: Path | None = None) -> tuple[int, int]:
    """(число кэшей, занятые байты) — без временных каталогов."""
    root = frames_root(base)
    count = 0
    size = 0
    try:
        entries = list(root.iterdir())
    except OSError:
        return 0, 0
    for path in entries:
        if not path.is_dir() or path.name.startswith("."):
            continue
        count += 1
        for item in path.rglob("*"):
            try:
                if item.is_file():
                    size += item.stat().st_size
            except OSError:
                pass
    return count, size


# ---------------------------------------------------------------------------
# миниатюры для библиотеки
# ---------------------------------------------------------------------------
def _save_image_atomic(img: Image.Image, path: Path, **kwargs) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=path.suffix,
                               dir=str(path.parent))
    os.close(fd)
    try:
        img.save(tmp, **kwargs)
        os.replace(tmp, path)
    except Exception:
        try:
            Path(tmp).unlink(missing_ok=True)
        except OSError:
            pass
        raise


def ensure_preview(key: str, meta: dict | None,
                   base: Path | None = None) -> dict[str, str]:
    """Сделать статичную и анимированную миниатюру из кадров кэша.

    Возвращает имена файлов внутри каталога кэша. Ошибки не должны ломать
    библиотеку: при любой проблеме просто не будет предпросмотра.
    """
    path = frames_root(base) / key
    jpg = path / PREVIEW_NAME
    gif = path / PREVIEW_GIF
    marker = path / PREVIEW_MARKER
    try:
        current = marker.read_text(encoding="utf-8").strip()
    except OSError:
        current = ""
    if (current == PREVIEW_VERSION and jpg.is_file() and gif.is_file()):
        return {"preview": PREVIEW_NAME, "animated": PREVIEW_GIF}
    if not meta:
        meta = read_meta(path)
    if not meta:
        return {}
    try:
        count = int(meta["frame_count"])
        width = int(meta["width"])
        height = int(meta["height"])
        frame_bytes = int(meta["frame_bytes"])
        fps = max(1, int(meta.get("fps") or 15))
        if count <= 0 or width <= 0 or height <= 0:
            return {}
        # Первые несколько секунд при исходном FPS. Если видео очень
        # частое, прореживаем кадры, но увеличиваем их длительность —
        # скорость остаётся обычной, 1x.
        span = min(count, max(1, int(round(PREVIEW_SECONDS * fps))))
        step = max(1, -(-fps // PREVIEW_MAX_FPS))
        indexes = list(range(0, span, step)) or [0]
        duration_ms = max(20, int(round(1000.0 * step / fps)))
        middle = indexes[len(indexes) // 2]
        frames: dict[int, Image.Image] = {}
        with open(path / FRAMES_NAME, "rb") as fh:
            for index in indexes:
                fh.seek(index * frame_bytes)
                data = fh.read(frame_bytes)
                if len(data) < frame_bytes:
                    continue
                rgb = np.frombuffer(data, np.uint8).reshape(height, width, 3)
                img = ImageOps.fit(Image.fromarray(rgb), (PREVIEW_W, PREVIEW_H),
                                   Image.LANCZOS)
                frames[index] = img
        if middle not in frames:
            return {}
        _save_image_atomic(frames[middle], jpg, format="JPEG", quality=85,
                           optimize=True)
        animated = [frames[i] for i in indexes if i in frames]
        if animated:
            first = animated[0]
            rest = animated[1:]
            _save_image_atomic(first, gif, format="GIF", save_all=True,
                               append_images=rest, duration=duration_ms,
                               loop=0, optimize=True)
        if not jpg.is_file() or not gif.is_file():
            return {}
        try:
            marker.write_text(PREVIEW_VERSION, encoding="utf-8")
        except OSError:
            pass
        return {"preview": PREVIEW_NAME, "animated": PREVIEW_GIF}
    except Exception:
        return {}


def entry_preview(entry: dict, base: Path | None = None) -> tuple[Path | None,
                                                                  Path | None]:
    """Пути к статичной и анимированной миниатюрам записи библиотеки."""
    key = str(entry.get("key") or "")
    if not key:
        return None, None
    files = ensure_preview(key, None, base)
    path = frames_root(base) / key
    jpg = path / files.get("preview", PREVIEW_NAME)
    gif = path / files.get("animated", PREVIEW_GIF)
    return (jpg if jpg.is_file() else None,
            gif if gif.is_file() else None)


# ---------------------------------------------------------------------------
# библиотека сохранённых обоев
# ---------------------------------------------------------------------------
def load_library(base: Path | None = None) -> dict[str, dict]:
    try:
        data = json.loads(library_file(base).read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, dict)}


def save_library(entries: dict[str, dict], base: Path | None = None) -> None:
    _write_json_atomic(library_file(base), entries)


def add_to_library(name: str, settings: Settings, meta: dict,
                   base: Path | None = None) -> dict:
    """Добавить текущий кэш в библиотеку. Повторное имя обновляет запись."""
    key = str(meta.get("key") or cache_key(settings) or "")
    if not key:
        raise ValueError("Нет готового кэша для этой записи")
    entry_id = hashlib.sha1(name.strip().encode("utf-8")).hexdigest()[:16]
    previews = ensure_preview(key, meta, base)
    entry = {
        "id": entry_id,
        "name": name.strip() or "ASCII",
        "key": key,
        "source": str(meta.get("source", "")),
        "source_kind": str(meta.get("source_kind", "video")),
        "created_at": time.time(),
        "duration": float(meta.get("duration") or 0.0),
        "width": int(meta.get("width") or 0),
        "height": int(meta.get("height") or 0),
        "fps": int(meta.get("fps") or 0),
        "preview": previews.get("preview", ""),
        "animated": previews.get("animated", ""),
        "library": meta.get("settings") or settings.to_dict(),
    }
    entries = load_library(base)
    entries[entry_id] = entry
    save_library(entries, base)
    return entry


def rename_library_entry(entry_id: str, name: str,
                         base: Path | None = None) -> dict | None:
    entries = load_library(base)
    entry = entries.get(entry_id)
    if entry is None:
        return None
    entry["name"] = name.strip() or entry.get("name", "ASCII")
    save_library(entries, base)
    return entry


def remove_from_library(entry_id: str, base: Path | None = None) -> bool:
    entries = load_library(base)
    if entry_id not in entries:
        return False
    entries.pop(entry_id, None)
    save_library(entries, base)
    return True


def library_keys(base: Path | None = None) -> set[str]:
    return {str(e.get("key")) for e in load_library(base).values() if e.get("key")}


# ---------------------------------------------------------------------------
# лимит и очистка
# ---------------------------------------------------------------------------
def _dir_size(path: Path) -> int:
    total = 0
    for item in path.rglob("*"):
        try:
            if item.is_file():
                total += item.stat().st_size
        except OSError:
            pass
    return total


def enforce_limit(limit_mb: int, protect: Iterable[str] = (),
                  base: Path | None = None) -> list[str]:
    """Удалить самые старые кэши, пока суммарный размер не влезет в лимит."""
    try:
        limit = max(0, int(limit_mb)) * 1024 * 1024
    except (TypeError, ValueError):
        return []
    if limit <= 0:
        return []
    root = frames_root(base)
    try:
        entries = list(root.iterdir())
    except OSError:
        return []
    # Недописанные каталоги после аварийного завершения не должны копиться.
    now = time.time()
    for path in entries:
        if not path.name.startswith("."):
            continue
        try:
            if path.is_dir() and now - path.stat().st_mtime > 86400:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass
    dirs = [p for p in entries if p.is_dir() and not p.name.startswith(".")]
    keep = set(protect) | library_keys(base)
    items = []
    total = 0
    for path in dirs:
        size = _dir_size(path)
        total += size
        items.append((path, size))
    if total <= limit:
        return []
    removed: list[str] = []
    items.sort(key=lambda item: item[0].stat().st_mtime)
    for path, size in items:
        if total <= limit:
            break
        if path.name in keep:
            continue
        try:
            shutil.rmtree(path)
        except OSError:
            continue
        total -= size
        removed.append(path.name)
    return removed


# ---------------------------------------------------------------------------
# предварительный рендер
# ---------------------------------------------------------------------------
def _playback_speed(settings: Settings) -> float:
    try:
        return max(0.05, float(settings.speed or 1.0))
    except (TypeError, ValueError):
        return 1.0


def _planned_frames(duration: float, fps: int, speed: float) -> int:
    return max(1, int(math.ceil(max(0.0, duration) / speed * fps)))


def _iter_video_frames(settings: Settings, width: int, height: int, fps: int):
    """Потоковые кадры источника без пейсинга (ffmpeg живёт только здесь)."""
    # Локальный импорт: export сам импортирует pipeline, а pipeline — cache.
    from .export import _frame_iter

    return _frame_iter(settings, width, height, fps, 0.0, None)


@contextmanager
def _build_lock(key: str, base: Path | None = None):
    lock_dir = _base(base) / ".locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    path = lock_dir / f"{key}.lock"
    with open(path, "w", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def build_cache(settings: Settings,
                progress: Callable[[int, int], None] | None = None,
                cancel: threading.Event | None = None,
                force: bool = False,
                base: Path | None = None) -> tuple[Path, dict]:
    """Отрендерить весь источник в кэш и вернуть (каталог, метаданные).

    Функция синхронная и рассчитана на фоновый поток. Если готовый кэш уже
    есть, сразу возвращает его. ffmpeg и AsciiEngine используются только тут.
    """
    key = cache_key(settings)
    if not key:
        raise ValueError("Источник не поддерживает кэширование")
    root = frames_root(base)
    root.mkdir(parents=True, exist_ok=True)
    final = root / key
    with _build_lock(key, base):
        existing = load_cache(settings, base)
        if existing is not None and not force:
            return existing
        if cancel is not None and cancel.is_set():
            raise CacheCancelled("Отменено")

        # build_renderer импортируется здесь, чтобы не было цикла модулей.
        from .pipeline import build_renderer

        render_settings = build_settings(settings)
        _atlas, engine = build_renderer(render_settings)
        width, height = engine.out_w, engine.out_h
        fps = max(1, min(120, int(settings.fps or 15)))
        speed = _playback_speed(settings)
        source_duration = ffprobe_duration(settings.source)
        total = _planned_frames(source_duration, fps, speed) if source_duration else 0

        tmp = Path(tempfile.mkdtemp(prefix=f".{key}-", dir=str(root)))
        frames_path = tmp / FRAMES_NAME
        count = 0
        frames_iter = _iter_video_frames(render_settings, width, height, fps)
        try:
            try:
                with open(frames_path, "wb") as fh:
                    for i, (t, frame) in enumerate(frames_iter):
                        if cancel is not None and cancel.is_set():
                            raise CacheCancelled("Отменено")
                        rgb = engine.render(frame, {
                            "time": t,
                            "duration": source_duration,
                            "render_fps": fps,
                            "frame": i + 1,
                        })
                        fh.write(rgb.tobytes())
                        count += 1
                        if progress is not None and (count == 1 or count % 2 == 0):
                            try:
                                progress(count, total or count)
                            except Exception:
                                pass
                    fh.flush()
                    os.fsync(fh.fileno())
            finally:
                try:
                    frames_iter.close()
                except Exception:
                    pass
            if count == 0:
                raise RuntimeError("Не удалось прочитать ни одного кадра")
            if progress is not None:
                try:
                    progress(count, total or count)
                except Exception:
                    pass
            meta = {
                "meta_version": META_VERSION,
                "key": key,
                "source": str(Path(settings.source).expanduser().resolve()),
                "source_kind": settings.source_kind,
                "source_size": _source_identity(settings)["size"],
                "source_mtime_ns": _source_identity(settings)["mtime_ns"],
                "source_duration": float(source_duration),
                "duration": float(count / fps),
                "fps": fps,
                "speed": speed,
                "width": int(width),
                "height": int(height),
                "frame_count": int(count),
                "frame_bytes": int(width * height * 3),
                "cols": int(engine.cols),
                "rows": int(engine.rows),
                "cache_scale": float(render_settings.cache_scale),
                "created_at": time.time(),
                "title": settings.title,
                "settings": settings.to_dict(),
            }
            _write_json_atomic(tmp / META_NAME, meta)
            if final.exists():
                shutil.rmtree(final)
            os.replace(tmp, final)
        except Exception:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
    enforce_limit(settings.cache_limit_mb, protect=[key], base=base)
    return final, meta


# ---------------------------------------------------------------------------
# воспроизведение
# ---------------------------------------------------------------------------
class CacheSource(FrameSource):
    """Читает готовые RGB-кадры с диска и пейсит их под FPS кэша.

    Кадры читаются пачками: один seek/read на RAM_BATCH кадров. Память не
    растёт с длиной видео — в буфере всегда не больше одной пачки.
    """

    pre_rendered = True

    def __init__(self, settings: Settings, meta: dict, path: Path | str):
        width = int(meta.get("width") or 1)
        height = int(meta.get("height") or 1)
        super().__init__(settings, width, height)
        self.path = Path(path)
        self.meta = dict(meta)
        self.frames_path = self.path / FRAMES_NAME
        self.frame_count = int(meta.get("frame_count") or 0)
        self.frame_bytes = int(meta.get("frame_bytes") or width * height * 3)
        # Держим в RAM примерно 64 МБ независимо от разрешения: на 480p
        # это десяток кадров, на 4K — два-три, но не всё видео.
        self._batch = max(2, min(RAM_BATCH, (64 * 1024 * 1024) // max(1, self.frame_bytes)))
        self.fps = max(1, int(meta.get("fps") or settings.fps or 15))
        self.duration = float(meta.get("duration") or 0.0)
        self.cols = int(meta.get("cols") or 0)
        self.rows = int(meta.get("rows") or 0)
        self.cache_key = str(meta.get("key") or "")
        self.is_live = False
        self.decode_mode = "cache"
        self.detail = f"кэш: {self.frame_count} кадров, {width}×{height}"
        self._seek_requested = False
        try:
            start = max(0.0, float(settings.start or 0.0))
        except (TypeError, ValueError):
            start = 0.0
        self._index = (int(round(start * self.fps)) % self.frame_count
                       if self.frame_count else 0)
        self._file = None

    # -- позиция --------------------------------------------------------
    @property
    def position(self) -> float:
        if self.duration <= 0:
            return self._position
        pos = self._position + self._frames / self.fps
        if self.s.loop:
            return pos % self.duration
        return min(pos, self.duration)

    def seek(self, seconds: float) -> None:
        super().seek(seconds)
        index = int(round(max(0.0, float(seconds)) * self.fps))
        if self.frame_count:
            index = index % self.frame_count if self.s.loop else min(
                index, self.frame_count - 1)
        else:
            index = 0
        self._index = index
        self._frames = 0
        self._seek_requested = True
        with self._cond:
            self._cond.notify_all()

    def restart(self, start: float | None = None) -> None:
        if start is None:
            start = self.s.start
        self.seek(start)

    # -- поток ----------------------------------------------------------
    def _fill(self, index: int, buffer: collections.deque) -> int:
        if self._file is None:
            self._file = open(self.frames_path, "rb")
        self._file.seek(index * self.frame_bytes)
        want = min(self._batch, self.frame_count - index)
        for _ in range(want):
            data = self._file.read(self.frame_bytes)
            if len(data) < self.frame_bytes:
                break
            frame = np.frombuffer(data, np.uint8).reshape(
                self.height, self.width, 3)
            buffer.append(frame)
        return len(buffer)

    def _run(self) -> None:
        interval = 1.0 / self.fps
        buffer: collections.deque = collections.deque()
        index = self._index
        try:
            while not self._stop.is_set():
                with self._cond:
                    while self._paused and not self._stop.is_set():
                        self._cond.wait(0.2)
                    if self._seek_requested:
                        index = self._index
                        buffer.clear()
                        if self._file is not None:
                            self._file.close()
                            self._file = None
                        self._seek_requested = False
                    if self._stop.is_set():
                        break
                if not self.frame_count:
                    self.error = "Кэш пуст"
                    break
                if index >= self.frame_count:
                    if not self.s.loop:
                        self.error = "Поток завершён"
                        break
                    index = 0
                    buffer.clear()
                    if self._file is not None:
                        self._file.seek(0)
                if not buffer:
                    try:
                        self._fill(index, buffer)
                    except OSError as exc:
                        self.error = f"Не удалось прочитать кэш: {exc}"
                        break
                    if not buffer:
                        self.error = "Кэш повреждён: кадров меньше ожидаемого"
                        break
                frame = buffer.popleft()
                index += 1
                with self._cond:
                    if self._seek_requested:
                        continue
                    self._frame = frame
                    self._seq += 1
                    self._frames += 1
                    self._cond.notify_all()
                deadline = time.monotonic() + interval
                while not self._stop.is_set():
                    left = deadline - time.monotonic()
                    if left <= 0:
                        break
                    self._stop.wait(min(left, 0.05))
        finally:
            if self._file is not None:
                try:
                    self._file.close()
                except OSError:
                    pass
                self._file = None


# ---------------------------------------------------------------------------
# удобные обёртки для GUI
# ---------------------------------------------------------------------------
def has_cache(settings: Settings, base: Path | None = None) -> bool:
    return load_cache(settings, base) is not None
