"""Источники кадров: видео/камера через ffmpeg, картинка и процедурное демо."""

from __future__ import annotations

import collections
import os
import select
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageOps

from .settings import Settings


# ---------------------------------------------------------------------------
# ffmpeg
# ---------------------------------------------------------------------------
def ffmpeg_bin() -> str:
    return shutil.which("ffmpeg") or "ffmpeg"


def ffprobe_duration(path: str) -> float:
    if not shutil.which("ffprobe"):
        return 0.0
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, timeout=10,
        ).stdout.strip()
        return float(out)
    except Exception:
        return 0.0


def _base_cmd() -> list[str]:
    # Один поток для фильтров (fps/scale): на 12–15 fps декодеру не нужно
    # размазывать кадр по всем ядрам, а лишние потоки только мешают рендеру.
    return [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-nostdin",
            "-filter_threads", "1"]


RENDER_NODE = "/dev/dri/renderD128"


def _render_node() -> str:
    """Узел VAAPI: env override, первый renderD*, затем исторический default."""
    override = os.environ.get("ASCII_WALL_RENDER_NODE")
    if override:
        return override
    try:
        nodes = sorted(Path("/dev/dri").glob("renderD*"))
    except OSError:
        nodes = []
    return str(nodes[0]) if nodes else RENDER_NODE


def _read_timeout() -> float:
    try:
        return max(1.0, float(os.environ.get("ASCII_WALL_READ_TIMEOUT", "5")))
    except ValueError:
        return 5.0


def _should_switch_to_software(hw: bool, is_live: bool, loop: bool,
                               produced: int, stalled: bool) -> bool:
    """Пора ли уходить с VAAPI на программный декод."""
    return bool(hw and not is_live and
                (stalled or produced == 0 or loop))


def _retry_delay(fail_streak: int) -> float:
    return min(2.0, 0.2 * max(1, fail_streak))


def _vaapi_ok() -> bool:
    """Есть ли аппаратный декодер, который нам по силам использовать.

    Обычный софтверный декод 1080p60 занимает несколько ядер; VAAPI тратит
    ~10 % одного ядра. Если узла нет или включена переменная окружения —
    спокойно остаёмся на софте.
    """
    if os.environ.get("ASCII_WALL_NO_HW"):
        return False
    return os.path.exists(_render_node())


def _video_cmd(settings: Settings, w: int, h: int, start: float,
               hw: bool = False, camera_mjpeg: bool = False) -> list[str]:
    """Команда ffmpeg.

    * `fps` стоит ДО масштабирования: масштабируем только нужные кадры.
    * в софтверном режиме ограничиваем число потоков декодера — иначе
      ffmpeg честно занимает все ядра ради 10 кадров в секунду.
    * в аппаратном режиме кадр остаётся на GPU до последнего шага.
    * для камеры просим MJPEG и нужную частоту на входе: декодировать
      сжатый поток заметно дешевле, чем сырой YUYV с камеры.
    """
    fps = max(1, int(settings.fps or 15))
    cmd = _base_cmd()
    hw = hw and settings.source_kind != "camera"
    if hw:
        cmd += ["-hwaccel", "vaapi", "-hwaccel_device", _render_node(),
                "-hwaccel_output_format", "vaapi"]
    else:
        cmd += ["-threads", "2"]
    if settings.source_kind == "camera":
        cmd += ["-f", "v4l2"]
        if camera_mjpeg:
            cmd += ["-input_format", "mjpeg"]
        cmd += ["-framerate", str(fps), "-i", settings.source]
    else:
        if settings.loop:
            cmd += ["-stream_loop", "-1"]
        if start > 0.05:
            cmd += ["-ss", f"{start:.3f}"]
        cmd += ["-i", str(settings.source)]
    if hw:
        vf = f"fps={fps},scale_vaapi=w={w}:h={h},hwdownload,format=nv12"
    else:
        vf = f"fps={fps},scale={w}:{h}:flags=fast_bilinear"
    cmd += ["-an", "-vf", vf, "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]
    return cmd


# ---------------------------------------------------------------------------
# базовый класс
# ---------------------------------------------------------------------------
class FrameSource:
    """Отдаёт последний кадр в отдельном потоке, с пейсингом под realtime."""

    width: int = 0
    height: int = 0
    duration: float = 0.0
    is_live: bool = False

    def __init__(self, settings: Settings, width: int, height: int):
        self.s = settings
        self.width = width
        self.height = height
        self._cond = threading.Condition()
        self._frame: Optional[np.ndarray] = None
        self._seq = 0
        self._seen = 0
        self._paused = False
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._position = float(settings.start)
        self._frames = 0
        self.error = ""
        self._stderr: collections.deque[str] = collections.deque(maxlen=20)

    # -- управление -----------------------------------------------------
    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="frame-source", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        self._kill()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None

    def pause(self, flag: bool) -> None:
        with self._cond:
            self._paused = flag
            self._cond.notify_all()

    @property
    def paused(self) -> bool:
        return self._paused

    def seek(self, seconds: float) -> None:
        self._position = max(0.0, float(seconds))

    def restart(self, start: float | None = None) -> None:
        if start is not None:
            self.seek(start)

    def get(self, timeout: float = 0.25) -> tuple[int, Optional[np.ndarray]]:
        """Вернуть (seq, кадр). seq увеличивается только при новом кадре."""
        with self._cond:
            if self._seq == self._seen:
                self._cond.wait(timeout)
            if self._seq != self._seen:
                self._seen = self._seq
                return self._seq, self._frame
            return self._seen, None

    @property
    def last_frame(self) -> Optional[np.ndarray]:
        """Последний кадр без ожидания нового (для перерисовки настроек)."""
        with self._cond:
            return self._frame

    @property
    def position(self) -> float:
        if self.duration > 0 and not self.is_live and self._frames:
            pos = self._position + self._frames / max(1, self.s.fps) * self.s.speed
            if self.s.loop and self.duration > 0:
                return pos % self.duration
            return pos
        return self._position

    # -- внутреннее -----------------------------------------------------
    def _kill(self) -> None:
        pass

    def _run(self) -> None:
        raise NotImplementedError


# ---------------------------------------------------------------------------
# видео / камера
# ---------------------------------------------------------------------------
class VideoSource(FrameSource):
    def __init__(self, settings: Settings, width: int, height: int):
        super().__init__(settings, width, height)
        self.is_live = settings.source_kind == "camera"
        self.duration = 0.0 if self.is_live else ffprobe_duration(settings.source)
        self._proc: Optional[subprocess.Popen] = None
        self._hw = _vaapi_ok()
        self._cam_mjpeg = settings.source_kind == "camera"
        self._fail_streak = 0
        self._decode = "vaapi" if self._hw else "software"
        self._restart_requested = threading.Event()

    @property
    def decode_mode(self) -> str:
        return self._decode

    def seek(self, seconds: float) -> None:
        """Перемотать видео: перезапустить ffmpeg с новой позиции.

        Базовый ``FrameSource.seek`` только меняет счётчик, а уже запущенный
        ffmpeg продолжает отдавать кадры со старого места. Для видео нужно
        прервать текущий процесс, чтобы цикл ``_run`` открыл новый на нужной
        секунде.
        """
        super().seek(seconds)
        self._frames = 0
        self._fail_streak = 0
        if self.is_live:
            return
        if self._thread and self._thread.is_alive():
            self._restart_requested.set()
            # Закрываем пайп и завершаем процесс: read()/select() в _run
            # разблокируются, а следующий проход начнёт новую позицию.
            self._kill()

    @property
    def detail(self) -> str:
        """Последняя содержательная строка stderr — для диагностики."""
        try:
            return self._stderr[-1] if self._stderr else ""
        except Exception:
            return ""

    def _kill(self) -> None:
        proc = self._proc
        self._proc = None
        if not proc:
            return
        if proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        try:
            proc.wait(timeout=1.0)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except Exception:
                pass
        # Закрываем пайпы явно: иначе каждый перезапуск ffmpeg оставлял
        # открытые дескрипторы, и долгий сеанс мог упереться в лимит.
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

    def _drain_stderr(self, proc: subprocess.Popen) -> None:
        if not proc.stderr:
            return
        try:
            for raw in iter(proc.stderr.readline, b""):
                line = raw.decode("utf-8", "replace").strip()
                if line:
                    self._stderr.append(line)
        except (ValueError, OSError):
            # Пайп закрыли при остановке процесса — это штатный выход.
            pass

    def _run(self) -> None:
        frame_bytes = self.width * self.height * 3
        interval = 1.0 / max(0.1, self.s.fps * max(0.05, self.s.speed))
        while not self._stop.is_set():
            # seek() мог прийти до старта потока: позиция уже обновлена,
            # достаточно снять флаг, чтобы не перезапускать процесс зря.
            self._restart_requested.clear()
            cmd = _video_cmd(self.s, self.width, self.height, self._position,
                             hw=self._hw, camera_mjpeg=self._cam_mjpeg)
            try:
                proc = subprocess.Popen(
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    bufsize=frame_bytes * 2,
                )
            except Exception as exc:
                self.error = f"Не удалось запустить ffmpeg: {exc}"
                with self._cond:
                    self._cond.notify_all()
                return
            self._proc = proc
            threading.Thread(target=self._drain_stderr, args=(proc,),
                             daemon=True).start()
            next_time = time.monotonic()
            eof = False
            stalled = False
            produced = 0
            try:
                assert proc.stdout is not None
                while not self._stop.is_set():
                    with self._cond:
                        while self._paused and not self._stop.is_set():
                            self._cond.wait(0.2)
                        if self._stop.is_set():
                            break
                    # select не даёт потоку навсегда зависнуть в read(), если
                    # ffmpeg жив, но перестал отдавать кадры.
                    try:
                        ready, _, _ = select.select(
                            [proc.stdout], [], [], _read_timeout())
                    except (OSError, ValueError):
                        ready = [proc.stdout]
                    if not ready:
                        stalled = True
                        eof = True
                        self.error = "ffmpeg не отдаёт кадры"
                        break
                    try:
                        data = proc.stdout.read(frame_bytes)
                    except (ValueError, OSError):
                        # Пайп закрыли при остановке — штатный выход.
                        eof = True
                        break
                    if data is None or len(data) < frame_bytes:
                        eof = True
                        break
                    frame = np.frombuffer(data, np.uint8).reshape(
                        self.height, self.width, 3)
                    produced += 1
                    self._fail_streak = 0
                    if self.error:
                        self.error = ""
                    with self._cond:
                        self._frame = frame
                        self._seq += 1
                        self._frames += 1
                        self._cond.notify_all()

                    next_time += interval
                    now = time.monotonic()
                    delay = next_time - now
                    if delay > 0.001:
                        time.sleep(delay)
                    elif delay < -0.5:
                        # Сильно отстали (например, рендер медленнее) — не копим долг.
                        next_time = now
            finally:
                self._kill()

            if self._stop.is_set():
                break
            if self._restart_requested.is_set():
                # Пользователь перемотал видео: eof здесь ожидаемый, а не
                # повод уходить на программный декодер или перезапускать
                # поток с начала.
                self._restart_requested.clear()
                self._frames = 0
                self.error = ""
                continue
            if eof:
                if _should_switch_to_software(self._hw, self.is_live,
                                              self.s.loop, produced, stalled):
                    # VAAPI мог отработать несколько кадров и сломаться —
                    # одного флага «узел есть» для него недостаточно.
                    self._hw = False
                    self._decode = "software"
                    self._fail_streak = 0
                    self.error = "VAAPI недоступен: переключено на программное декодирование"
                    self._position = self.position
                    self._frames = 0
                    continue
                if self.is_live:
                    # Камера не отдала ни кадра с MJPEG — пробуем сырой формат.
                    if produced == 0 and self._cam_mjpeg:
                        self._cam_mjpeg = False
                        self._fail_streak = 0
                        continue
                    self._fail_streak += 1
                    self.error = self.detail or "Камера не отдаёт кадры"
                    time.sleep(_retry_delay(self._fail_streak))
                    continue
                if not self.s.loop:
                    self.error = "Поток завершён"
                    break
                # -stream_loop должен был справиться; на случай странных
                # контейнеров перезапускаем с текущей позиции.
                self._fail_streak += 1
                if self._fail_streak > 5:
                    self.error = ("Поток не читается: "
                                  + (self.detail or "ffmpeg завершился"))
                time.sleep(_retry_delay(self._fail_streak))
                self._position = self.position
                self._frames = 0
                continue
            break


# ---------------------------------------------------------------------------
# картинка
# ---------------------------------------------------------------------------
class ImageSource(FrameSource):
    def __init__(self, settings: Settings, width: int, height: int):
        super().__init__(settings, width, height)
        self.duration = 0.0

    def _run(self) -> None:
        try:
            img = Image.open(self.s.source)
            img = ImageOps.exif_transpose(img).convert("RGB")
        except Exception as exc:
            self.error = f"Не удалось открыть картинку: {exc}"
            with self._cond:
                self._cond.notify_all()
            return
        # Вписываем с сохранением пропорций и чёрными полями.
        target_ratio = self.width / max(1, self.height)
        src_ratio = img.width / max(1, img.height)
        if src_ratio > target_ratio:
            new_w = self.width
            new_h = max(1, int(round(self.width / src_ratio)))
        else:
            new_h = self.height
            new_w = max(1, int(round(self.height * src_ratio)))
        img = img.resize((new_w, new_h), Image.LANCZOS)
        canvas = Image.new("RGB", (self.width, self.height), (0, 0, 0))
        canvas.paste(img, ((self.width - new_w) // 2, (self.height - new_h) // 2))
        frame = np.asarray(canvas, dtype=np.uint8)
        with self._cond:
            self._frame = frame
            self._seq += 1
            self._cond.notify_all()
        # Держим поток живым, чтобы get() работал предсказуемо.
        while not self._stop.is_set():
            time.sleep(0.2)


# ---------------------------------------------------------------------------
# процедурное демо (пока не выбрано видео)
# ---------------------------------------------------------------------------
class DemoSource(FrameSource):
    """Зимняя ночь: ели, снег, звёзды и тёплый костёр — без файлов.

    Сцена считается процедурно на внутреннем холсте 960×540. Статичная
    часть (небо, звёзды, холмы, ели, сугроб, брёвна) строится один раз,
    а на кадре анимируются только свечение огня, языки пламени, искры и
    падающий снег. Так демо выглядит живым, но не съедает FPS.
    """

    def __init__(self, settings: Settings, width: int, height: int):
        super().__init__(settings, width, height)
        self.is_live = True
        self.duration = 0.0
        # Внутренний холст: примерно треть выходного разрешения, но не
        # больше 960 px по ширине. Для сетки 192×56 этого с запасом хватает,
        # а на 4K демо всё равно остаётся детальным.
        w = int(round(max(1, width) / 3.0 / 2.0)) * 2
        self._w = max(480, min(960, w))
        self._h = max(1, int(round(self._w * height / max(1, width))))
        self._t0 = time.monotonic()

        rng = np.random.default_rng(7)
        h, w = self._h, self._w
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        self._x = xx / max(1, w - 1)
        self._y = yy / max(1, h - 1)

        # ---- статичная основа ----------------------------------------
        base = self._build_base(rng)

        # ---- снег -----------------------------------------------------
        n = 380
        self._sx = rng.random(n).astype(np.float32)
        self._sy = rng.random(n).astype(np.float32)
        self._ss = rng.uniform(0.012, 0.075, n).astype(np.float32)
        self._sz = rng.uniform(0.35, 1.0, n).astype(np.float32)
        self._sphase = rng.uniform(0.0, 6.28, n).astype(np.float32)

        # ---- искры ----------------------------------------------------
        m = 34
        self._kx = rng.normal(0.5, 0.018, m).astype(np.float32)
        self._kph = rng.random(m).astype(np.float32)
        self._ksp = rng.uniform(0.08, 0.18, m).astype(np.float32)

        # ---- свечение и область пламени -------------------------------
        gx = (self._x - 0.5) / 0.32
        gy = (self._y - 0.90) / 0.30
        glow = np.exp(-(gx * gx + gy * gy) * 2.1).astype(np.float32)
        # Сразу в шкале 0..255: кадр складывается без умножения всего полотна.
        self._glow3 = glow[..., None] * np.array(
            [1.30, 0.60, 0.16], np.float32) * 255.0

        # Окно огня/искр: рисуем только здесь, а не по всему кадру.
        y0, y1 = int(0.50 * h), min(h, int(0.95 * h))
        x0, x1 = int(0.34 * w), min(w, int(0.66 * w))
        self._fx0, self._fy0 = x0, y0
        self._lx = self._x[y0:y1, x0:x1].copy()
        self._ly = self._y[y0:y1, x0:x1].copy()
        self._flake = np.zeros((h, w), np.float32)
        self._snow_color = np.array([0.80, 0.90, 1.00], np.float32) * 255.0
        self._tongues = (
            (0.000, 0.170, 0.020, 0.9, np.array((1.00, 0.72, 0.26), np.float32) * (1.05 * 255.0)),
            (-0.030, 0.125, 0.017, 1.3, np.array((1.00, 0.46, 0.08), np.float32) * (1.05 * 255.0)),
            (0.032, 0.105, 0.015, 1.7, np.array((1.00, 0.33, 0.04), np.float32) * (1.05 * 255.0)),
        )
        self._core_color = np.array([1.0, 0.82, 0.42], np.float32) * (0.9 * 255.0)
        self._spark_color = np.array([1.0, 0.55, 0.16], np.float32) * 255.0
        # Основа уже в 0..255 — на кадре остаётся только копия и добавки.
        self._base = base * 255.0

    # ------------------------------------------------------------------
    def _build_base(self, rng: np.random.Generator) -> np.ndarray:
        h, w = self._h, self._w
        x, y = self._x, self._y

        # Небо: от почти чёрного вверху к синему у горизонта.
        sky = np.empty((h, w, 3), np.float32)
        sky[..., 0] = 0.048 + 0.085 * y
        sky[..., 1] = 0.085 + 0.140 * y
        sky[..., 2] = 0.155 + 0.230 * y
        wave = np.sin(x * 5.3 + 0.7) * np.sin(y * 3.1 - 0.4)
        sky[..., 2] += 0.022 * wave
        sky[..., 1] += 0.010 * wave

        # Звёзды: мелкие точки, гуще в верхней половине.
        n = 260
        sx = rng.random(n)
        sy = (rng.random(n) ** 1.35) * 0.80
        sb = rng.uniform(0.25, 1.0, n) ** 1.6
        star = np.zeros((h, w), np.float32)
        ix = np.clip((sx * (w - 1)).astype(np.int32), 0, w - 1)
        iy = np.clip((sy * (h - 1)).astype(np.int32), 0, h - 1)
        np.maximum.at(star, (iy, ix), sb.astype(np.float32))
        for dy, dx, k in ((0, 1, 0.35), (1, 0, 0.30), (-1, 0, 0.30)):
            np.maximum.at(star, (np.clip(iy + dy, 0, h - 1),
                                 np.clip(ix + dx, 0, w - 1)),
                          (sb * k).astype(np.float32))
        sky += star[..., None] * np.array([0.85, 0.92, 1.0], np.float32)

        # Дальние холмы с волнистой кромкой.
        hill_top = 0.755 + 0.030 * np.sin(x * 4.3 + 0.4) + 0.014 * np.sin(x * 11.0)
        hill = y > hill_top
        np.copyto(sky[..., 0], 0.115 + 0.04 * (y - 0.75), where=hill)
        np.copyto(sky[..., 1], 0.155 + 0.05 * (y - 0.75), where=hill)
        np.copyto(sky[..., 2], 0.235 + 0.06 * (y - 0.75), where=hill)

        # Сугроб: холодный снег с мягкими тенями и блёстками.
        ground = y > 0.825
        gy = np.clip((y - 0.825) / 0.175, 0.0, 1.0)
        snow_r = (0.420 + 0.240 * gy)
        snow_g = (0.470 + 0.250 * gy)
        snow_b = (0.580 + 0.260 * gy)
        rough = rng.normal(0.0, 1.0, (h, w)).astype(np.float32)
        rough = np.clip(rough, -2.5, 2.5) * 0.022
        np.copyto(sky[..., 0], snow_r + rough, where=ground)
        np.copyto(sky[..., 1], snow_g + rough * 1.05, where=ground)
        np.copyto(sky[..., 2], snow_b + rough * 1.1, where=ground)

        # Блёстки на снегу.
        glit = ground & (rng.random((h, w)) > 0.9965)
        np.copyto(sky[..., 0], 0.88, where=glit)
        np.copyto(sky[..., 1], 0.93, where=glit)
        np.copyto(sky[..., 2], 1.00, where=glit)

        # Ели: от дальних к передним.
        trees = [
            (0.115, 0.870, 0.560, 0.115, 9, 0.15),
            (0.885, 0.860, 0.620, 0.120, 10, 0.15),
            (0.235, 0.890, 0.420, 0.080, 8, 0.35),
            (0.775, 0.900, 0.470, 0.085, 8, 0.35),
            (0.035, 0.965, 0.760, 0.155, 12, 0.75),
            (0.968, 0.960, 0.720, 0.145, 12, 0.75),
            (0.410, 0.845, 0.250, 0.045, 6, 0.05),
            (0.605, 0.840, 0.230, 0.042, 6, 0.05),
        ]
        for cx, base_y, height, halfw, tiers, depth in trees:
            self._paint_tree(sky, cx, base_y, height, halfw, tiers, depth)

        # Брёвна у костра.
        lx = x - 0.5
        ly = y - 0.902
        bar = (np.abs(lx) < 0.115) & (np.abs(ly * 0.8 - lx * 0.16) < 0.0075)
        bar2 = (np.abs(lx) < 0.115) & (np.abs(ly * 0.8 + lx * 0.16) < 0.0075)
        log = bar | bar2
        np.copyto(sky[..., 0], 0.115, where=log)
        np.copyto(sky[..., 1], 0.058, where=log)
        np.copyto(sky[..., 2], 0.030, where=log)
        rim = log & (ly < -0.001)
        np.copyto(sky[..., 0], 0.42, where=rim)
        np.copyto(sky[..., 1], 0.22, where=rim)
        np.copyto(sky[..., 2], 0.09, where=rim)

        return np.clip(sky, 0.0, 1.0)

    def _paint_tree(self, sky: np.ndarray, cx: float, base_y: float,
                    height: float, halfw: float, tiers: int,
                    depth: float) -> None:
        x, y = self._x, self._y
        ty = (base_y - y) / height
        valid = (ty >= 0.0) & (ty <= 1.0)
        profile = halfw * (1.0 - ty) * (
            0.55 + 0.45 * np.abs(np.cos(ty * tiers * np.pi)))
        dist = np.abs(x - cx)
        inside = valid & (dist < profile)
        if not inside.any():
            return
        tier = 0.5 + 0.5 * np.cos(ty * tiers * np.pi + 0.4)
        shade = 0.020 + 0.028 * depth
        np.copyto(sky[..., 0], shade * (0.45 + 0.55 * tier), where=inside)
        np.copyto(sky[..., 1], shade * (1.15 + 0.95 * tier), where=inside)
        np.copyto(sky[..., 2], shade * (0.65 + 0.45 * tier), where=inside)

        # Снег лежит на кончиках веток.
        rim = inside & (dist > profile * 0.84) & (tier > 0.55)
        np.copyto(sky[..., 0], 0.330 + 0.12 * depth, where=rim)
        np.copyto(sky[..., 1], 0.390 + 0.13 * depth, where=rim)
        np.copyto(sky[..., 2], 0.490 + 0.11 * depth, where=rim)

    # ------------------------------------------------------------------
    def _make(self, t: float) -> np.ndarray:
        frame = self._base.copy()

        # Тёплое свечение костра, дрожащее во времени.
        flick = 0.62 + 0.16 * np.sin(t * 7.0) * np.sin(t * 11.7 + 1.3)
        flick += 0.05 * np.sin(t * 23.0 + 0.7)
        frame += self._glow3 * flick

        lx, ly = self._lx, self._ly
        region = frame[self._fy0:self._fy0 + lx.shape[0],
                       self._fx0:self._fx0 + lx.shape[1]]

        # Языки пламени.
        for i, (dx, amp, width, speed, color) in enumerate(self._tongues):
            center = 0.5 + dx + 0.006 * np.sin(t * speed * 2.3 + i * 1.9)
            v = (0.905 - ly) / amp
            wv = width * (1.0 - 0.55 * np.clip(v, 0.0, 1.0)) + 1e-4
            shape = np.exp(-(((lx - center) / wv) ** 2) * 2.1)
            shape *= np.clip(1.0 - v, 0.0, 1.0) ** 0.45
            shape *= (v >= 0.0)
            shape *= (0.82 + 0.18 * np.sin(t * 9.0 + i * 2.0))
            region += shape[..., None] * color

        # Угольки: яркое ядро у основания.
        core = np.exp(-(((lx - 0.5) / 0.030) ** 2
                        + ((ly - 0.905) / 0.014) ** 2) * 2.0)
        region += core[..., None] * self._core_color

        # Искры, поднимающиеся над огнём (только в локальном окне).
        frac = ((t * self._ksp + self._kph) % 1.0)
        ky = 0.895 - frac * 0.34
        kx = self._kx + 0.020 * np.sin(t * 1.4 + self._kph * 9.0) + frac * 0.012
        fade = (1.0 - frac) ** 1.4
        rh, rw = lx.shape
        kiy = np.clip((ky * (self._h - 1) - self._fy0).astype(np.int32), 0, rh - 1)
        kix = np.clip((kx * (self._w - 1) - self._fx0).astype(np.int32), 0, rw - 1)
        region[kiy, kix] += fade[:, None] * self._spark_color

        # Снег: точки с параллаксом, покачиванием и лёгким ветром.
        px = (self._sx + 0.011 * np.sin(t * (0.45 + 0.55 * self._sz)
                                       + self._sphase)
              + 0.006 * t * self._sz) % 1.0
        py = (self._sy + self._ss * t) % 1.0
        six = np.clip((px * (self._w - 1)).astype(np.int32), 0, self._w - 1)
        siy = np.clip((py * (self._h - 1)).astype(np.int32), 0, self._h - 1)
        bright = (0.45 + 0.55 * self._sz).astype(np.float32)
        flake = self._flake
        flake.fill(0.0)
        np.maximum.at(flake, (siy, six), bright)
        near = self._sz > 0.78
        if near.any():
            for dy, dx, k in ((0, 1, 0.8), (1, 0, 0.7), (1, 1, 0.55)):
                np.maximum.at(
                    flake,
                    (np.clip(siy[near] + dy, 0, self._h - 1),
                     np.clip(six[near] + dx, 0, self._w - 1)),
                    (bright[near] * k).astype(np.float32))
        frame += flake[..., None] * self._snow_color

        np.clip(frame, 0.0, 255.0, out=frame)
        return frame.astype(np.uint8)

    def _run(self) -> None:
        interval = 1.0 / max(1, self.s.fps)
        speed = max(0.05, float(self.s.speed or 1.0))
        while not self._stop.is_set():
            with self._cond:
                while self._paused and not self._stop.is_set():
                    self._cond.wait(0.2)
                if self._stop.is_set():
                    break
            t = (time.monotonic() - self._t0) * speed
            frame = self._make(t)
            with self._cond:
                self._frame = frame
                self._seq += 1
                self._frames += 1
                self._frames_time = t
                self._cond.notify_all()
            time.sleep(interval)


# ---------------------------------------------------------------------------
def make_source(settings: Settings, width: int, height: int) -> FrameSource:
    kind = settings.source_kind
    src = settings.source
    if kind == "image" and src and os.path.exists(src):
        return ImageSource(settings, width, height)
    if kind == "demo" or not src or not os.path.exists(src):
        return DemoSource(settings, width, height)
    return VideoSource(settings, width, height)
