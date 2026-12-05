"""Связка: настройки -> атлас -> движок -> источник -> фоновый рендер."""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Optional

import numpy as np

from . import cache, charsets, power
from .cache import CacheCancelled, CacheSource
from .engine import AsciiEngine
from .glyphs import GlyphAtlas
from .settings import Settings
from .sources import FrameSource, make_source


def build_renderer(settings: Settings) -> tuple[GlyphAtlas, AsciiEngine]:
    """Собрать атлас и движок по настройкам (без источника)."""
    chars = charsets.resolve(settings.charset, settings.custom_charset)
    atlas = GlyphAtlas.build(chars, settings.font_family, settings.font_size,
                             settings.bold)
    engine = AsciiEngine(settings, atlas, settings.canvas_w, settings.canvas_h)
    return atlas, engine


class Pipeline:
    """Владеет всем состоянием воспроизведения.

    Рендер идёт в отдельном потоке; главный поток только забирает готовый
    кадр. Это держит интерфейс отзывчивым даже на 1080p/30fps.
    """

    def __init__(self, settings: Settings):
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self.settings = settings
        self.atlas: Optional[GlyphAtlas] = None
        self.engine: Optional[AsciiEngine] = None
        self.source: Optional[FrameSource] = None
        self.error = ""
        self.playing = True
        self._thread: Optional[threading.Thread] = None
        self._base_settings = settings
        self.power_limited = False

        self.frame: Optional[np.ndarray] = None
        self.version = 0
        self.rendered = 0
        self.render_fps = 0.0
        self._times: deque[float] = deque(maxlen=40)
        self._stamps: deque[float] = deque(maxlen=20)
        self._last_seq = -1
        self._needs_render = False

        self._sig: tuple | None = None
        self._src_sig: tuple | None = None

        # ---- предварительный рендер в кэш ---------------------------
        self._cache_thread: Optional[threading.Thread] = None
        self._cache_cancel = threading.Event()
        self._cache_lock = threading.Lock()
        self._cache_state = ""          # "" | building | ready | error
        self._cache_done = 0
        self._cache_total = 0
        self._cache_error = ""
        self._cache_cache_key = ""
        self._cache_ready_key = ""

        self.configure(settings, force=True)
        try:
            cache.enforce_limit(settings.cache_limit_mb)
        except Exception:
            pass
        self._thread = threading.Thread(target=self._loop, name="ascii-render", daemon=True)
        self._thread.start()

    # ------------------------------------------------------------------
    @property
    def size(self) -> tuple[int, int]:
        with self._lock:
            if self.engine:
                return self.engine.out_w, self.engine.out_h
            return 0, 0

    @property
    def grid(self) -> tuple[int, int]:
        with self._lock:
            if self.engine:
                return self.engine.cols, self.engine.rows
            return 0, 0

    @property
    def duration(self) -> float:
        with self._lock:
            return self.source.duration if self.source else 0.0

    @property
    def position(self) -> float:
        with self._lock:
            return self.source.position if self.source else 0.0

    # ------------------------------------------------------------------
    def _source_signature(self, s: Settings) -> tuple:
        return (s.source, s.source_kind, s.loop, s.speed, s.fps,
                s.canvas_w, s.canvas_h, s.font_family, s.font_size, s.bold,
                s.charset, s.custom_charset, s.use_cache, s.cache_scale)

    def configure(self, settings: Settings, force: bool = False) -> None:
        """Применить настройки. Пересобирает то, что действительно изменилось."""
        with self._lock:
            self._base_settings = settings
            settings, capped = power.limited(settings)
            self.power_limited = capped
            old_sig = self._sig
            sig = settings.derive_signature()
            was_playing = self.playing
            self.settings = settings
            structural = force or old_sig != sig or self.engine is None

            if structural:
                chars = charsets.resolve(settings.charset, settings.custom_charset)
                self.atlas = GlyphAtlas.build(
                    chars, settings.font_family, settings.font_size, settings.bold)
                self.engine = AsciiEngine(
                    settings, self.atlas, settings.canvas_w, settings.canvas_h)
                self._sig = sig
            elif self.engine is not None:
                self.engine.update(settings)

            src_sig = self._source_signature(settings)
            need_source = force or structural or src_sig != self._src_sig
            if need_source:
                self._restart_source_locked(preserve=not force)
                self._src_sig = src_sig
            else:
                self.error = ""
            self.playing = True if force else was_playing
            self._needs_render = True
            if self.source:
                self.source.pause(not self.playing)

    def _restart_source_locked(self, preserve: bool = False) -> None:
        old = self.source
        pos: float | None = None
        if preserve and old is not None:
            try:
                pos = old.position
            except Exception:
                pos = None
        if old is not None:
            old.stop()
        self.source = None
        self.frame = None
        self.version = 0
        self.error = ""
        if self.engine is None:
            return
        try:
            use_cache = bool(self.settings.use_cache)
            key = cache.cache_key(self.settings) if use_cache else None
            loaded = cache.load_cache(self.settings) if key else None
            if loaded is not None:
                self._cancel_cache_build()
                path, meta = loaded
                src = CacheSource(self.settings, meta, path)
                self._cache_ready_key = str(meta.get("key") or key or "")
                self._cache_state = "ready"
                self._cache_error = ""
                self._cache_done = int(meta.get("frame_count") or 0)
                self._cache_total = self._cache_done
            else:
                # Источник нужен только для анализа сетки: гнать кадры
                # 1920×1080, чтобы потом сжать их в 137×38, бессмысленно.
                # Четырёх пикселей на ячейку хватает с запасом.
                aw = min(self.engine.out_w,
                         max(480, self.engine.cols * 4))
                aw = max(2, (aw // 2) * 2)
                ah = max(2, int(round(aw * self.engine.out_h /
                                      max(1, self.engine.out_w))))
                src = make_source(self.settings, aw, ah)
                self._cache_ready_key = ""
                if key:
                    self._start_cache_build(key)
                else:
                    self._cancel_cache_build()
                    self._cache_state = ""
                    self._cache_done = 0
                    self._cache_total = 0
            if pos is not None and pos > 0.01:
                src.seek(pos)
            src.start()
            self.source = src
        except Exception as exc:
            self.error = f"Источник недоступен: {exc}"

    # ------------------------------------------------------------------
    # кэш предварительного рендера
    # ------------------------------------------------------------------
    def _cancel_cache_build(self) -> None:
        if self._cache_thread is not None and self._cache_thread.is_alive():
            self._cache_cancel.set()

    def _start_cache_build(self, key: str) -> None:
        """Запустить фоновый рендер всего видео в кэш (один на ключ)."""
        if (self._cache_thread is not None and self._cache_thread.is_alive()
                and self._cache_cache_key == key
                and self._cache_state == "building"):
            return
        self._cache_cancel.set()
        cancel = threading.Event()
        self._cache_cancel = cancel
        self._cache_cache_key = key
        settings = self.settings.copy()
        self._cache_state = "building"
        self._cache_done = 0
        self._cache_total = 0
        self._cache_error = ""

        def progress(done: int, total: int) -> None:
            if cancel.is_set():
                return
            with self._cache_lock:
                self._cache_done = int(done)
                self._cache_total = int(total)

        def worker() -> None:
            try:
                path, meta = cache.build_cache(
                    settings, progress=progress, cancel=cancel)
            except CacheCancelled:
                return
            except Exception as exc:
                if cancel.is_set():
                    return
                with self._cache_lock:
                    self._cache_state = "error"
                    self._cache_error = str(exc)
                return
            if cancel.is_set():
                return
            self._cache_finished(settings, key, path, meta)

        self._cache_thread = threading.Thread(
            target=worker, name="ascii-cache", daemon=True)
        self._cache_thread.start()

    def _cache_finished(self, build_settings: Settings, key: str,
                        path, meta: dict) -> None:
        """Готовый кэш подменить живой источник без перезапуска приложения."""
        with self._lock:
            current_key = (cache.cache_key(self.settings)
                           if self.settings.use_cache else None)
            if current_key != key or self._cache_cancel.is_set():
                return
            old = self.source
            pos: float | None = None
            if old is not None:
                try:
                    pos = old.position
                except Exception:
                    pos = None
                old.stop()
            self.source = None
            self.frame = None
            self.version = 0
            self.error = ""
            try:
                src = CacheSource(self.settings, meta, path)
                if pos is not None and pos > 0.01:
                    src.seek(pos)
                src.start()
                self.source = src
            except Exception as exc:
                self.error = f"Кэш недоступен: {exc}"
                return
            with self._cache_lock:
                self._cache_state = "ready"
                self._cache_done = int(meta.get("frame_count") or 0)
                self._cache_total = self._cache_done
                self._cache_error = ""
            self._cache_ready_key = key
            self._needs_render = True
            if self.source:
                self.source.pause(not self.playing)

    # ------------------------------------------------------------------
    def restart_source(self) -> None:
        with self._lock:
            self._restart_source_locked(preserve=True)

    def seek(self, seconds: float) -> None:
        with self._lock:
            if self.source:
                self.source.restart(seconds)
                if self.engine:
                    self.engine.reset()
            self.version += 1
            self._needs_render = True

    def set_playing(self, playing: bool) -> None:
        with self._lock:
            self.playing = playing
            if self.source:
                self.source.pause(not playing)

    def snapshot(self) -> tuple[int, Optional[np.ndarray]]:
        """Вернуть (version, последний отрендеренный RGB-кадр)."""
        with self._lock:
            return self.version, self.frame

    def nudge(self) -> None:
        """Попросить перерисовать последний кадр без ожидания источника.

        Нужно предпросмотру и статичным картинкам: если новых кадров нет,
        версия не меняется и виджет может остаться без текстуры.
        """
        with self._lock:
            self._needs_render = True

    def alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def ensure_running(self) -> None:
        """Перезапустить поток рендера, если он неожиданно завершился."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            if self._stop.is_set():
                self._stop.clear()
            self.error = ""
            self._needs_render = True
            self._thread = threading.Thread(
                target=self._loop, name="ascii-render", daemon=True)
            self._thread.start()

    def grab(self) -> Optional[np.ndarray]:
        with self._lock:
            return None if self.frame is None else self.frame.copy()

    def status(self) -> dict:
        with self._lock:
            with self._cache_lock:
                cdone, ctotal = self._cache_done, self._cache_total
                cstate = self._cache_state
                cerror = self._cache_error
            pre = bool(getattr(self.source, "pre_rendered", False))
            return {
                "fps": self.render_fps,
                "cols": self.engine.cols if self.engine else 0,
                "rows": self.engine.rows if self.engine else 0,
                "position": self.source.position if self.source else 0.0,
                "duration": self.source.duration if self.source else 0.0,
                "error": self.error or (self.source.error if self.source else ""),
                "decode": "cache" if pre else getattr(self.source, "decode_mode", ""),
                "detail": getattr(self.source, "detail", ""),
                "cached": pre,
                "cache_state": cstate,
                "cache_done": cdone,
                "cache_total": ctotal,
                "cache_percent": int(100 * cdone / ctotal) if ctotal else 0,
                "cache_error": cerror,
            }

    # ------------------------------------------------------------------
    def _loop(self) -> None:
        ctx: dict = {}
        next_at = time.perf_counter()
        last_power_check = 0.0
        while not self._stop.is_set():
            if time.monotonic() - last_power_check > 5.0:
                last_power_check = time.monotonic()
                try:
                    _, capped = power.limited(self._base_settings)
                except Exception:
                    capped = self.power_limited
                if capped != self.power_limited:
                    self.configure(self._base_settings)
            with self._lock:
                source = self.source
                engine = self.engine
                playing = self.playing
                fps = max(1, min(120, int(self.settings.fps or 24)))
            if source is None or engine is None or not playing:
                self._stop.wait(0.05)
                next_at = time.perf_counter()
                continue

            # Пейсинг: без него демо-источник рендерится «как получится» и
            # съедает все ядра. Целевой FPS — жёсткий потолок.
            target_fps = fps
            if self._times:
                avg = sum(self._times) / len(self._times)
                if avg > 0:
                    # Не пытаемся крутиться быстрее, чем реально успевает
                    # рендер: лишние итерации только жгут CPU на пейсинг.
                    capacity = int(1.0 / avg)
                    if capacity < target_fps:
                        target_fps = max(5, capacity)
            interval = 1.0 / target_fps
            now = time.perf_counter()
            if now < next_at - interval:      # отстали (пауза, смена настроек)
                next_at = now
            if now < next_at:
                self._stop.wait(next_at - now)
                if self._stop.is_set():
                    break
            next_at = max(next_at + interval, time.perf_counter() - interval)

            try:
                seq, frame = source.get(0.2)
            except Exception as exc:  # pragma: no cover - защита от источника
                self.error = f"Ошибка источника: {exc}"
                self._stop.wait(0.2)
                continue
            if frame is None and self._needs_render:
                # Кадр не обновился, но поменялись настройки — перерисуем
                # последний (важно для статичных картинок).
                frame = source.last_frame
            if frame is None or (seq == self._last_seq and not self._needs_render):
                # Кадр ещё не обновился — не крутим холостой цикл.
                self._stop.wait(0.01)
                continue
            if seq != self._last_seq:
                self._last_seq = seq
            self._needs_render = False
            t0 = time.perf_counter()
            ctx.update({
                "time": source.position,
                "duration": source.duration,
                "render_fps": self.render_fps,
                "frame": self.rendered + 1,
                "decode": getattr(source, "decode_mode", ""),
                "detail": getattr(source, "detail", ""),
                "error": self.error or getattr(source, "error", ""),
            })
            try:
                with self._lock:
                    # Пока ждали кадр, configure() мог заменить источник или
                    # движок. Старым engine такой кадр рисовать нельзя.
                    if source is not self.source or engine is not self.engine:
                        self._needs_render = True
                        continue
                    if getattr(source, "pre_rendered", False):
                        # Кадр уже прошёл ASCII-рендер при создании кэша.
                        self.frame = frame
                    else:
                        out = engine.render(frame, ctx)
                        self.frame = out.copy()
                    self.version += 1
                    self.rendered += 1
            except Exception as exc:  # pragma: no cover - защита от падения рендера
                self.error = f"Ошибка рендера: {exc}"
                continue
            self._times.append(time.perf_counter() - t0)
            self._stamps.append(time.perf_counter())
            if len(self._stamps) >= 3:
                span = self._stamps[-1] - self._stamps[0]
                if span > 0:
                    self.render_fps = (len(self._stamps) - 1) / span

    # ------------------------------------------------------------------
    def render_once(self) -> Optional[np.ndarray]:
        """Отрендерить текущий кадр источника синхронно (для скриншота/обоев)."""
        with self._lock:
            if self.engine is None or self.source is None:
                return self.frame
            seq, frame = self.source.get(0.5)
            if frame is None:
                return self.frame
            if getattr(self.source, "pre_rendered", False):
                self.frame = frame
            else:
                self.frame = self.engine.render(frame, {
                    "time": self.source.position,
                    "duration": self.source.duration,
                    "render_fps": self.render_fps,
                    "frame": self.rendered + 1,
                    "decode": getattr(self.source, "decode_mode", ""),
                    "detail": getattr(self.source, "detail", ""),
                    "error": self.error or getattr(self.source, "error", ""),
                }).copy()
            self.version += 1
            return self.frame

    def close(self) -> None:
        self._cache_cancel.set()
        self._stop.set()
        with self._lock:
            if self.source:
                self.source.stop()
                self.source = None
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5.0)
        if self._cache_thread and self._cache_thread.is_alive():
            self._cache_thread.join(timeout=3.0)
        if self._thread and self._thread.is_alive():
            self.error = "Поток рендера не завершился"
