"""Командная строка: GUI, полноэкранные обои, экспорт и терминальный плеер.

Примеры:
    python -m ascii_wall
    python -m ascii_wall --input clip.mp4 --live
    python -m ascii_wall --input clip.mp4 --export out.mp4 --start 5 --end 20
    python -m ascii_wall --preset "Зелёный терминал" --terminal
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import i18n
from .settings import (
    BUILTIN_PRESETS,
    Settings,
    apply_preset,
    load_user_preset,
    user_presets,
)

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tiff"}
VIDEO_EXT = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".mpg", ".mpeg"}


def _parse_canvas(text: str) -> tuple[int, int]:
    cleaned = text.lower().replace("×", "x").replace("*", "x").strip()
    try:
        w, h = cleaned.split("x", 1)
        return max(320, int(w)), max(180, int(h))
    except Exception:
        raise argparse.ArgumentTypeError("Формат: 1920x1080") from None


def _resolve_preset(name: str) -> Settings | None:
    if name in BUILTIN_PRESETS:
        return apply_preset(Settings(), name)
    path = Path(name).expanduser()
    if path.is_file():
        return load_user_preset(path)
    custom = user_presets()
    if name in custom:
        return load_user_preset(custom[name])
    return None


def _apply_input(settings: Settings, source: str) -> None:
    src = Path(source).expanduser()
    if str(src).lower() == "demo":
        settings.source_kind = "demo"
        settings.source = ""
        return
    suffix = src.suffix.lower()
    if str(src).startswith("/dev/video") or str(src).startswith("/dev/v4l"):
        settings.source_kind = "camera"
        settings.source = str(src)
    elif suffix in IMAGE_EXT:
        settings.source_kind = "image"
        settings.source = str(src)
    else:
        settings.source_kind = "video"
        settings.source = str(src)
    settings.start = 0.0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ascii_wall",
        description="Живые цветные ASCII-обои из видео, с настройками в GUI.",
    )
    p.add_argument("file", nargs="?", help="видео, картинка, камера или 'demo'")
    p.add_argument("-i", "--input", help="то же, что позиционный FILE")
    p.add_argument("-p", "--preset", help="имя встроенного/сохранённого пресета")
    p.add_argument("--fps", type=int, help="целевой FPS (по умолчанию из настроек)")
    p.add_argument("--canvas", type=_parse_canvas, help="разрешение, напр. 1920x1080")
    p.add_argument("--font-size", type=int, help="высота символа в пикселях")
    p.add_argument("--live", "--fullscreen", dest="live", action="store_true",
                   help="открыть сразу в полноэкранном режиме (обои)")
    p.add_argument("--export", metavar="FILE",
                   help="отрендерить в .mp4/.webm/.gif/.png и выйти")
    p.add_argument("--start", type=float, default=0.0, help="начало отрезка, сек")
    p.add_argument("--end", type=float, default=0.0,
                   help="конец отрезка, сек (0 — до конца)")
    p.add_argument("--terminal", action="store_true",
                   help="проиграть ASCII прямо в терминале")
    p.add_argument("--desktop-proto", "--desktop", dest="desktop", action="store_true",
                   help="слой обоев как desktop-окно X11 (экспериментально)")
    p.add_argument("--no-click-through", action="store_true",
                   help="не пропускать клики сквозь окно обоев (для отладки)")
    p.add_argument("--status", dest="status", action="store_true",
                   default=None,
                   help="принудительно показать подпись на обоях")
    p.add_argument("--no-status", dest="status", action="store_false",
                   help="скрыть подпись на обоях")
    p.add_argument("--config", help="альтернативный файл настроек")
    p.add_argument("--version", action="store_true", help="показать версию")
    p.add_argument("--check", action="store_true",
                   help="проверить зависимости (ffmpeg, GTK4, numpy) и выйти")
    return p


def main(argv: list[str] | None = None) -> int:
    from . import __version__

    args = build_parser().parse_args(argv)
    if args.version:
        print(f"ASCII Wallpaper {__version__}")
        return 0
    if args.check:
        from .deps import check_dependencies, format_report

        items = check_dependencies()
        print(format_report(items))
        return 0 if all(d.ok for d in items) else 1

    config_path = Path(args.config).expanduser() if args.config else None
    settings = Settings.load(config_path) if config_path else Settings.load()
    # CLI-режимы (--export, --terminal, --desktop) тоже должны говорить на
    # выбранном языке: от этого зависят подписи в экспортируемом видео.
    i18n.configure(settings.language)

    if args.preset:
        preset = _resolve_preset(args.preset)
        if preset is None:
            print(f"Пресет не найден: {args.preset}", file=sys.stderr)
            print("Встроенные: " + ", ".join(BUILTIN_PRESETS), file=sys.stderr)
            return 2
        # Пресет задаёт внешний вид, источник берём из аргументов/конфига.
        source, kind = settings.source, settings.source_kind
        settings = preset
        settings.source, settings.source_kind = source, kind

    source = args.input or args.file
    if source:
        _apply_input(settings, source)

    if args.fps:
        settings.fps = max(1, min(120, int(args.fps)))
    if args.canvas:
        settings.canvas_w, settings.canvas_h = args.canvas
    if args.font_size:
        settings.font_size = max(6, min(120, int(args.font_size)))
    if args.start:
        settings.start = max(0.0, float(args.start))

    if args.export:
        from .export import export_media

        out = Path(args.export).expanduser()
        end = args.end or None
        if end is not None and end <= settings.start:
            end = None
        state = {"last": -1}

        def progress(done: int, total: int) -> None:
            if total > 0:
                pct = int(100 * done / total)
                if pct != state["last"]:
                    state["last"] = pct
                    sys.stderr.write(f"\rРендер: {done}/{total} ({pct}%)")
            else:
                sys.stderr.write(f"\rРендер: {done}")
            sys.stderr.flush()

        ok, msg = export_media(settings, out, settings.start, end, settings.fps,
                               progress=progress)
        sys.stderr.write("\r" + " " * 40 + "\r")
        sys.stderr.flush()
        print(msg)
        return 0 if ok else 1

    if args.terminal:
        from .terminal import play_terminal

        fps = int(args.fps or 15)
        return play_terminal(settings, fps=max(1, min(30, fps)))

    if not settings.source and settings.source_kind != "demo":
        settings.source_kind = "demo"

    if args.desktop:
        try:
            from .ui.desktop import run_desktop
        except ImportError as exc:
            from .deps import gtk_error_message

            print(gtk_error_message(exc), file=sys.stderr)
            return 4

        return run_desktop(settings, click_through=not args.no_click_through,
                           show_status=args.status, config_path=config_path)

    try:
        from .ui.window import run_app
    except ImportError as exc:
        from .deps import gtk_error_message

        print(gtk_error_message(exc), file=sys.stderr)
        return 4

    return run_app(settings, fullscreen=args.live, config_path=config_path)


if __name__ == "__main__":
    raise SystemExit(main())
