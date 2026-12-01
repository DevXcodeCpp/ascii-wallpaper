"""Параметры подписи (строки статуса) и их значения.

Шаблон подписи — обычная строка `str.format`: `{title}`, `{cols}`, `{clock}`
и так далее. Кроме понятных человеку величин, в шаблон подставляются **все**
поля `Settings` (например, `{output_brightness}` или `{color_mode}`), поэтому
список параметров не нужно расширять при добавлении новых настроек.

Модуль не зависит от GUI и движка: значения собираются из `Settings` и
необязательного контекста рендера (`ctx`).
"""

from __future__ import annotations

import dataclasses
import datetime
from pathlib import Path
from typing import Any

from . import __version__
from .i18n import language, tr

_WEEKDAYS_RU = ("понедельник", "вторник", "среда", "четверг",
                "пятница", "суббота", "воскресенье")
_WEEKDAYS_EN = ("Monday", "Tuesday", "Wednesday", "Thursday",
                "Friday", "Saturday", "Sunday")


# ---------------------------------------------------------------------------
# форматирование
# ---------------------------------------------------------------------------
def human_time(seconds: float) -> str:
    """Секунды -> Ч:ММ:СС (или ММ:СС, если часов нет)."""
    seconds = max(0.0, float(seconds or 0.0))
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def safe_format(template: str, values: dict[str, Any]) -> str:
    """Подставить значения, не падая на неизвестных или кривых ключах."""
    class _Values(dict):
        def __missing__(self, key):  # noqa: D401 - безопасный плейсхолдер
            return "{" + key + "}"

    try:
        return template.format_map(_Values(values))
    except Exception:
        return template


def _num(value: Any, digits: int = 2) -> str:
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def _onoff(value: Any) -> str:
    return tr("вкл") if value else tr("выкл")


def _source_name(settings) -> str:
    raw = str(settings.source or "")
    if not raw:
        return tr("Демо")
    if settings.source_kind == "camera" and not raw.startswith("/"):
        return raw
    return Path(raw).name or raw


def _weekday(now: datetime.datetime) -> str:
    index = now.weekday()
    if language() == "en":
        return _WEEKDAYS_EN[index]
    return _WEEKDAYS_RU[index]


# ---------------------------------------------------------------------------
# значения
# ---------------------------------------------------------------------------
def should_show_status(settings, override: bool | None = None) -> bool:
    """Показывать ли подпись. `override` — флаг --status/--no-status."""
    return bool(settings.status if override is None else override)


def build_values(settings, engine=None, ctx: dict[str, Any] | None = None) -> dict[str, str]:
    """Собрать словарь подстановок для шаблона подписи."""
    ctx = dict(ctx or {})
    now = datetime.datetime.now()
    position = ctx.get("time", 0.0)
    duration = ctx.get("duration", 0.0)
    source = str(settings.source or "")
    path = Path(source) if source else None

    # Сначала — все поля настроек как есть. Это гарантирует, что любой
    # новый параметр сразу доступен в шаблоне.
    values: dict[str, str] = {}
    for field in dataclasses.fields(settings):
        value = getattr(settings, field.name)
        if isinstance(value, bool):
            values[field.name] = _onoff(value)
        elif isinstance(value, float):
            values[field.name] = _num(value)
        else:
            values[field.name] = str(value)

    # Затем — величины, которые удобнее видеть «по-человечески».
    cols = rows = 0
    out_w = out_h = cell_w = cell_h = 0
    if engine is not None:
        cols = int(getattr(engine, "cols", 0) or 0)
        rows = int(getattr(engine, "rows", 0) or 0)
        out_w = int(getattr(engine, "out_w", 0) or 0)
        out_h = int(getattr(engine, "out_h", 0) or 0)
        atlas = getattr(engine, "atlas", None)
        cell_w = int(getattr(atlas, "cell_w", 0) or 0)
        cell_h = int(getattr(atlas, "cell_h", 0) or 0)
    else:
        out_w, out_h = int(settings.canvas_w), int(settings.canvas_h)

    render_fps = ctx.get("render_fps")
    frame = ctx.get("frame")

    values.update({
        "version": __version__,
        "language": language(),
        "title": str(settings.title or ""),
        "preset": str(settings.preset_name or ""),
        "cols": str(cols),
        "rows": str(rows),
        "cells": str(max(0, cols * rows)),
        "out_w": str(out_w),
        "out_h": str(out_h),
        "cell_w": str(cell_w),
        "cell_h": str(cell_h),
        "font": str(settings.font_family or ""),
        "font_size": str(settings.font_size),
        "charset": str(settings.charset or ""),
        "source_kind": str(settings.source_kind or ""),
        "source_name": _source_name(settings),
        "filename": path.name if path else "",
        "extension": path.suffix.lstrip(".").lower() if path else "",
        "dirname": str(path.parent) if path else "",
        "time": human_time(position),
        "time_s": _num(position, 1),
        "duration": human_time(duration),
        "duration_s": _num(duration, 1),
        "frame": str(frame if frame is not None else ""),
        "render_fps": _num(render_fps, 1) if render_fps is not None else "",
        "decode": str(ctx.get("decode", "") or ""),
        "detail": str(ctx.get("detail", "") or ""),
        "error": str(ctx.get("error", "") or ""),
        "clock": now.strftime("%H:%M:%S"),
        "date": now.strftime("%Y-%m-%d"),
        "stamp": now.strftime("%Y-%m-%d %H:%M:%S"),
        "weekday": _weekday(now),
        "year": str(now.year),
        "month": f"{now.month:02d}",
        "day": f"{now.day:02d}",
    })
    return values


# ---------------------------------------------------------------------------
# справка для интерфейса
# ---------------------------------------------------------------------------
#: (имя, описание) — понятные величины; все поля Settings добавляются
#: автоматически в конец справки.
VARIABLES: tuple[tuple[str, str], ...] = (
    ("title", "Заголовок из раздела «Подпись»"),
    ("preset", "Название текущего пресета"),
    ("cols", "Колонок символов"),
    ("rows", "Строк символов"),
    ("cells", "Всего ячеек (cols × rows)"),
    ("fps", "Целевая частота кадров"),
    ("render_fps", "Фактическая частота рендера"),
    ("frame", "Номер отрисованного кадра"),
    ("time", "Позиция в источнике Ч:ММ:СС"),
    ("time_s", "Позиция в источнике в секундах"),
    ("duration", "Длительность источника Ч:ММ:СС"),
    ("duration_s", "Длительность источника в секундах"),
    ("canvas_w", "Ширина входного кадра"),
    ("canvas_h", "Высота входного кадра"),
    ("out_w", "Ширина готового изображения"),
    ("out_h", "Высота готового изображения"),
    ("cell_w", "Ширина одной ячейки"),
    ("cell_h", "Высота одной ячейки"),
    ("font", "Шрифт"),
    ("font_size", "Высота символа в пикселях"),
    ("charset", "Имя набора символов"),
    ("source_kind", "Тип источника: video, image, camera, demo"),
    ("source_name", "Имя файла или устройства"),
    ("filename", "Имя файла с расширением"),
    ("extension", "Расширение файла"),
    ("dirname", "Папка источника"),
    ("clock", "Текущее время ЧЧ:ММ:СС"),
    ("date", "Текущая дата ГГГГ-ММ-ДД"),
    ("stamp", "Дата и время одной строкой"),
    ("weekday", "День недели"),
    ("year", "Год"),
    ("month", "Месяц"),
    ("day", "День месяца"),
    ("decode", "Режим декодера (VAAPI или software)"),
    ("detail", "Подробности декодера"),
    ("error", "Последняя ошибка источника"),
    ("version", "Версия приложения"),
    ("language", "Текущий язык интерфейса"),
)


def help_rows(settings=None) -> list[tuple[str, str]]:
    """Список параметров для справки: понятные + все поля настроек."""
    rows = list(VARIABLES)
    known = {name for name, _desc in rows}
    extra: list[tuple[str, str]] = []
    if settings is not None:
        for field in dataclasses.fields(settings):
            if field.name in known:
                continue
            extra.append((field.name, tr("Настройка") + ": " + field.name))
    rows.extend(extra)
    return rows


def help_text(settings=None) -> str:
    """Текст справки: по строке на параметр."""
    lines = []
    for name, desc in help_rows(settings):
        lines.append("{" + name + "} — " + tr(desc))
    return "\n".join(lines)
