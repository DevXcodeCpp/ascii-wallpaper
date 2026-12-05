"""Локализация интерфейса: русский и английский.

Строки в коде остаются на русском (язык разработки), а `tr()` переводит их
по словарю. Если перевода нет — возвращается исходная строка, поэтому
добавление новой подписи не ломает приложение.

Язык берётся из `Settings.language` (`auto`, `ru`, `en`); `auto` смотрит
на `LC_ALL`/`LC_MESSAGES`/`LANG`.
"""

from __future__ import annotations

import os

LANGUAGES = (("auto", "Авто"), ("ru", "Русский"), ("en", "English"))
SUPPORTED = {"ru", "en"}

_current = "ru"

_EN: dict[str, str] = {
    # ---- главное окно и меню -------------------------------------------
    "Открыть": "Open",
    "Пресеты": "Presets",
    "Экран": "Screen",
    "Обои": "Wallpaper",
    "Экспорт": "Export",
    "Настройки": "Settings",
    "Показать/скрыть настройки": "Show/hide settings",
    "Открыть видео или картинку (Ctrl+O)": "Open video or image (Ctrl+O)",
    "Полноэкранные обои (F11)": "Fullscreen wallpaper (F11)",
    "Сохранить видео/кадр (Ctrl+E)": "Save video/frame (Ctrl+E)",
    "Пауза / продолжить (Space)": "Pause / resume (Space)",
    "Поставить кадр обоями": "Use current frame as wallpaper",
    "Включить живые обои": "Enable live wallpaper",
    "Остановить живые обои": "Stop live wallpaper",
    "Обновить обои": "Refresh wallpaper",
    "Сохранить кадр…": "Save frame…",
    "Вернуть прежние обои": "Restore previous wallpaper",
    "Запускать обои при входе": "Start wallpaper at login",
    "Оптимизация от батареи": "Battery optimization",
    "Настройки приложения…": "Application settings…",
    "ВСТРОЕННЫЕ": "BUILT-IN",
    "МОИ": "MY PRESETS",
    "Пока пусто": "Empty for now",
    "Сохранить текущий…": "Save current…",
    "Удалить пресет": "Delete preset",
    "Название пресета": "Preset name",
    "Мой пресет": "My preset",
    "Пресет «{name}»": "Preset “{name}”",
    "Пресет «{name}» сохранён": "Preset “{name}” saved",
    "Пресет удалён": "Preset deleted",
    "Не удалось прочитать пресет": "Could not read preset",
    "Не удалось удалить пресет": "Could not delete preset",
    # ---- источник и файлы ----------------------------------------------
    "Видео…": "Video…",
    "Картинка…": "Image…",
    "Демо": "Demo",
    "Камера": "Camera",
    "Видео": "Video",
    "Изображения": "Images",
    "Все файлы": "All files",
    "Видео и картинки": "Video and images",
    "Открыть видео или картинку": "Open video or image",
    "Открыть видео": "Open video",
    "Открыть картинку": "Open image",
    "Файл не найден": "File not found",
    "Демо-режим": "Demo mode",
    "Демо: зимняя ночь": "Demo: winter night",
    "Демо-режим: зимняя ночь": "Demo mode: winter night",
    "Видео: {name}": "Video: {name}",
    "Картинка: {name}": "Image: {name}",
    "Картинка: {name_short}": "Image: {name_short}",
    "Камера: {src}": "Camera: {src}",
    "Камера /dev/video0 не найдена": "Camera /dev/video0 not found",
    "Камера подключена": "Camera connected",
    "Поддерживаются только локальные файлы": "Only local files are supported",
    "Перетащите видео или картинку в окно — или нажмите «Открыть»":
        "Drag a video or image into the window — or press “Open”",
    # ---- панель настроек -----------------------------------------------
    "Источник": "Source",
    "Сетка и символы": "Grid and symbols",
    "Символы и тон": "Symbols and tone",
    "Вывод": "Output",
    "Цвет": "Color",
    "Эффекты": "Effects",
    "Подпись": "Caption",
    "Зацикливать": "Loop",
    "Разрешение": "Resolution",
    "Шрифт": "Font",
    "Символы": "Characters",
    "Свои символы": "Custom characters",
    "От тёмных к светлым": "From dark to light",
    "Инверсия": "Invert",
    "Режим": "Mode",
    "Оттенок": "Tint",
    "Тёмный / моно": "Dark / mono",
    "Светлый": "Light",
    "Фон": "Background",
    "Дизеринг": "Dithering",
    "Показывать строку": "Show status line",
    "Заголовок": "Title",
    "Шаблон": "Template",
    "Скорость": "Speed",
    "Кадров в секунду": "Frames per second",
    "Размер символа, px": "Glyph size, px",
    "Экспозиция символов": "Symbol exposure",
    "Контраст символов": "Symbol contrast",
    "Гамма символов": "Symbol gamma",
    "Яркость изображения": "Image brightness",
    "Контраст изображения": "Image contrast",
    "Гамма изображения": "Image gamma",
    "Снег и искры": "Snow and sparkle",
    "Сглаживание во времени": "Temporal smoothing",
    "Сила дизеринга": "Dither strength",
    "Насыщенность": "Saturation",
    "Усиление цвета": "Color gain",
    "Постеризация, уровней": "Posterize, levels",
    "Свечение": "Bloom",
    "Радиус свечения": "Bloom radius",
    "Виньетка": "Vignette",
    "Скан-линии": "Scanlines",
    "Зерно": "Grain",
    "Истинный цвет": "True color",
    "Дуотон": "Duotone",
    "Моно": "Mono",
    "Нет": "None",
    "Байер": "Bayer",
    "Шум": "Noise",
    "Частота кадров рендера. 24 — безопасный выбор для 1080p.":
        "Render frame rate. 24 is a safe choice for 1080p.",
    "Высота символа в пикселях. Меньше — плотнее и детальнее.":
        "Glyph height in pixels. Smaller means denser and more detailed.",
    "0 — выключено, иначе число уровней на канал.":
        "0 disables it; otherwise the number of levels per channel.",
    "Цветовой фильтр поверх кадра. Белый — без изменений.":
        "Color filter over the frame. White means unchanged.",
    "Дуотон: цвет тени. Моно: цвет символов.":
        "Duotone: shadow color. Mono: glyph color.",
    "Дуотон: цвет ярких ячеек.": "Duotone: color of bright cells.",
    "Подмешивает яркие пиксели ячейки: снег и искры не теряются.":
        "Blends in the brightest pixels of a cell so snow and sparkle survive.",
    "Сглаживание во времени: меньше мерцания.":
        "Temporal smoothing: less flicker.",
    "Зерно дорогое по CPU — включайте при запасе FPS.":
        "Grain is CPU-heavy; enable it only with spare FPS.",
    "Сдвигает, какие символы выбираются для теней и света. На яркость пикселей не влияет — см. раздел «Вывод».":
        "Shifts which glyphs are chosen for shadows and highlights. "
        "It does not change pixel brightness — see the Output section.",
    "Яркость готового изображения. 1.00 — без изменений.":
        "Brightness of the rendered image. 1.00 means unchanged.",
    "Контраст готового изображения вокруг среднего тона.":
        "Contrast of the rendered image around mid-gray.",
    "Больше 1 — светлее средние тона, меньше 1 — темнее.":
        "Above 1 lifts midtones, below 1 darkens them.",
    "Доступно: {title}, {cols}, {rows}, {fps}, {time}, {preset}":
        "Available: {title}, {cols}, {rows}, {fps}, {time}, {preset}",
    "Сетка: {cols} × {rows} символов   •   рендер: {fps:.0f} fps":
        "Grid: {cols} × {rows} chars   •   render: {fps:.0f} fps",
    # ---- тосты и ошибки ------------------------------------------------
    "Кадр ещё не готов": "Frame is not ready yet",
    "Не удалось запустить слой обоев: {exc}":
        "Could not start the wallpaper layer: {exc}",
    "Не удалось обновить обои: процесс не отвечает":
        "Could not refresh wallpaper: process is not responding",
    "Живые обои не запущены: включите их в меню «Обои»":
        "Live wallpaper is not running: enable it in the Wallpaper menu",
    "Живые обои включены: слой под окнами, иконки работают":
        "Live wallpaper enabled: a layer under windows, desktop icons still work",
    "Живые обои выключены": "Live wallpaper disabled",
    "Обои обновлены": "Wallpaper refreshed",
    "Декодер: {mode}": "Decoder: {mode}",
    "программный": "software",
    "Обои установлены (GNOME)": "Wallpaper set (GNOME)",
    "Обои установлены (KDE)": "Wallpaper set (KDE)",
    "Обои установлены (feh/X11)": "Wallpaper set (feh/X11)",
    "Не удалось установить обои: нет поддерживаемого окружения":
        "Could not set wallpaper: no supported environment",
    "Файл не найден: {p}": "File not found: {p}",
    "Прежние обои восстановлены": "Previous wallpaper restored",
    "Прежние обои не сохранены": "No previous wallpaper was saved",
    "Не удалось сохранить кадр: {exc}": "Could not save frame: {exc}",
    "Не удалось сохранить: {exc}": "Could not save: {exc}",
    "Сохранено: {name}": "Saved: {name}",
    "Обои будут запускаться при входе как слой X11":
        "Wallpaper will start at login as an X11 layer",
    "Автозапуск выключен": "Autostart disabled",
    "Автозапуск: {exc}": "Autostart: {exc}",
    "На батарее: до 1280×720 и 12 fps":
        "On battery: up to 1280×720 and 12 fps",
    "Ограничения на батарее выключены": "Battery limits disabled",
    " (применено)": " (applied)",
    "Батарея: полотно ограничено до {w}×{h}. Отключите оптимизацию в настройках.":
        "Battery: canvas limited to {w}×{h}. Disable battery optimization in settings.",
    "F11 или Esc — вернуться в настройки":
        "F11 or Esc to return to settings",
    "Слой обоев остановился. {err}": "Wallpaper layer stopped. {err}",
    "Ошибка": "Error",
    "Отмена": "Cancel",
    "Закрыть": "Close",
    # ---- настройки приложения ------------------------------------------
    "Интерфейс": "Interface",
    "Язык": "Language",
    "Авто": "Auto",
    "Русский": "Russian",
    "English": "English",
    "Запоминать размер окна": "Remember window size",
    "Пауза, когда обои закрыты окном": "Pause when wallpaper is covered",
    "Проверить окружение": "Check environment",
    "Зависимости": "Dependencies",
    "Язык изменится после перезапуска приложения.":
        "The language will change after restarting the app.",
    "Настройки применяются сразу.": "Settings apply immediately.",
    # ---- экспорт -------------------------------------------------------
    "Отрезок": "Range",
    "по (0 = конец)": "to (0 = end)",
    "Куда сохранить": "Save to",
    "Обзор…": "Browse…",
    "Готов к экспорту": "Ready to export",
    "Идёт рендер. Это может занять время — всё считается на CPU.":
        "Rendering. This may take a while — everything runs on the CPU.",
    "{done} / {total} кадров": "{done} / {total} frames",
    "{done} кадров": "{done} frames",
    "Готово": "Done",
    "Ошибка: {exc}": "Error: {exc}",
    "PNG-секвенция": "PNG sequence",
    "Как в настройках": "As in settings",
    "Рендер в файл": "Render to file",
    "Формат": "Format",
    "Файл": "File",
    "с": "s",
    "Укажите путь к файлу": "Choose an output path",
    "Рендер…": "Rendering…",
    "Плотный (70)": "Dense (70)",
    "Шейды": "Shades",
    "Блоки": "Blocks",
    "Бары": "Bars",
    "Точки": "Dots",
    "Код": "Code",
    "Бинарный": "Binary",
    "Пунктуация": "Punctuation",
    "Свой набор…": "Custom set…",
    "Слой под окнами: иконки и клики работают, настройки применяются на лету":
        "A layer under windows: icons and clicks work, settings apply live",
    "Сразу применить текущие настройки к работающим обоям":
        "Apply current settings to the running wallpaper right away",
    "Живые обои — отдельный слой под окнами: иконки, клики и контекстное меню стола работают. Настройки применяются на лету, а при закрытии окна обои остаются в фоне. Остановить их можно кнопкой «Остановить живые обои».":
        "Live wallpaper is a separate layer under windows: icons, clicks and the "
        "desktop context menu keep working. Settings apply live, and the wallpaper "
        "keeps running in the background after you close the window. Stop it with "
        "the “Stop live wallpaper” button.",
    "Сохранить кадр": "Save frame",
    "ASCII-обои": "ASCII wallpaper",
    # ---- подпись и её параметры ----------------------------------------
    "вкл": "on",
    "выкл": "off",
    "Настройка": "Setting",
    "Все параметры подписи": "All caption parameters",
    "Подпись видна и в окне, и на живых обоях. Доступно больше 40 параметров — список ниже.":
        "The caption is shown in the window and on live wallpaper. "
        "More than 40 parameters are available — see the list below.",
    "Заголовок из раздела «Подпись»": "Title from the Caption section",
    "Название текущего пресета": "Current preset name",
    "Колонок символов": "Character columns",
    "Строк символов": "Character rows",
    "Всего ячеек (cols × rows)": "Total cells (cols × rows)",
    "Целевая частота кадров": "Target frame rate",
    "Фактическая частота рендера": "Actual render frame rate",
    "Номер отрисованного кадра": "Rendered frame number",
    "Позиция в источнике Ч:ММ:СС": "Position in the source HH:MM:SS",
    "Позиция в источнике в секундах": "Position in the source, seconds",
    "Длительность источника Ч:ММ:СС": "Source duration HH:MM:SS",
    "Длительность источника в секундах": "Source duration, seconds",
    "Ширина входного кадра": "Input frame width",
    "Высота входного кадра": "Input frame height",
    "Ширина готового изображения": "Output image width",
    "Высота готового изображения": "Output image height",
    "Ширина одной ячейки": "Width of one cell",
    "Высота одной ячейки": "Height of one cell",
    "Высота символа в пикселях": "Glyph height in pixels",
    "Имя набора символов": "Character set name",
    "Тип источника: video, image, camera, demo":
        "Source type: video, image, camera, demo",
    "Имя файла или устройства": "File or device name",
    "Имя файла с расширением": "File name with extension",
    "Расширение файла": "File extension",
    "Папка источника": "Source directory",
    "Текущее время ЧЧ:ММ:СС": "Current time HH:MM:SS",
    "Текущая дата ГГГГ-ММ-ДД": "Current date YYYY-MM-DD",
    "Дата и время одной строкой": "Date and time in one string",
    "День недели": "Weekday",
    "Год": "Year",
    "Месяц": "Month",
    "День месяца": "Day of the month",
    "Режим декодера (VAAPI или software)": "Decoder mode (VAAPI or software)",
    "Подробности декодера": "Decoder details",
    "Последняя ошибка источника": "Last source error",
    "Версия приложения": "Application version",
    "Текущий язык интерфейса": "Current UI language",
    # ---- кэш кадров ----------------------------------------------------
    "Библиотека": "Library",
    "Сохранённые кэшированные обои": "Saved cached wallpapers",
    "СОХРАНЁННЫЕ ОБОИ": "SAVED WALLPAPERS",
    "Пока пусто: добавьте текущие обои":
        "Empty for now: add the current wallpaper",
    "Добавить текущие обои…": "Add current wallpaper…",
    "Загрузить сохранённые обои": "Load saved wallpaper",
    "Удалить из библиотеки": "Remove from library",
    "Название обоев": "Wallpaper name",
    "Кэш видео": "Video cache",
    "Играть готовые кадры": "Play cached frames",
    "Один раз рендерит видео в ASCII и затем читает кадры с диска без ffmpeg и движка.":
        "Renders the video to ASCII once, then reads frames from disk without "
        "ffmpeg or the engine.",
    "Качество кэша": "Cache quality",
    "Лимит кэша, МБ": "Cache limit, MB",
    "Разрешение готовых кадров. Меньше — легче CPU и меньше места, но картинка мягче.":
        "Resolution of cached frames. Lower means less CPU and disk, but a "
        "softer picture.",
    "Старые кэши удаляются после превышения лимита. Обои из библиотеки не удаляются.":
        "Old caches are deleted after the limit is exceeded. Library "
        "wallpapers are never deleted.",
    "Кэш ещё готовится: {p}%": "Cache is still being built: {p}%",
    "Библиотека доступна для видео с готовым кэшем":
        "The library is available for videos with a finished cache",
    "Не удалось удалить запись": "Could not remove the entry",
    "Запись удалена из библиотеки": "Entry removed from the library",
    "Обои «{name}» добавлены в библиотеку":
        "Wallpaper “{name}” added to the library",
    "Обои «{name}» загружены": "Wallpaper “{name}” loaded",
    "В записи нет настроек": "The entry contains no settings",
    "Файл источника не найден: {p}": "Source file not found: {p}",
    "Кэш {p}%": "Cache {p}%",
    "Готово {done} из {total} кадров": "{done} of {total} frames ready",
    "КЭШ": "CACHE",
    "кэш кадров": "frame cache",
    "Готовые кадры с диска": "Cached frames from disk",
    "Кэш: ошибка": "Cache: error",
    "Кэш: {err}": "Cache: {err}",
    "Пожалуйста, подождите: создаётся кэш видео…":
        "Please wait: the video cache is being built…",
    "Пожалуйста, подождите: готовится кэш видео…":
        "Please wait: preparing the video cache…",
    "Здесь хранятся версии обоев, которые вы сохранили. Каждую можно загрузить, переименовать или удалить.":
        "Your saved wallpaper versions are stored here. Each one can be "
        "loaded, renamed or removed.",
    "Пока пусто: нажмите «Добавить текущие обои…»":
        "Empty for now: press “Add current wallpaper…”",
    "Нет предпросмотра": "No preview",
    "Загрузить": "Load",
    "Переименовать": "Rename",
    "Не удалось переименовать запись": "Could not rename the entry",
    "Запись переименована": "Entry renamed",
    "Подготовка обоев для библиотеки…":
        "Preparing the wallpaper for the library…",
    "{name} • {duration} • {w}×{h} • {fps} fps":
        "{name} • {duration} • {w}×{h} • {fps} fps",
}


def _detect() -> str:
    raw = (os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES")
           or os.environ.get("LANG") or "")
    return "ru" if raw.lower().startswith("ru") else "en"


def configure(preference: str | None = None) -> str:
    """Установить язык: auto/ru/en. Возвращает фактический код языка."""
    global _current
    pref = (preference or "auto").strip().lower()
    if pref in SUPPORTED:
        _current = pref
    else:
        _current = _detect()
    return _current


def language() -> str:
    return _current


def _text(text: str) -> str:
    if _current == "en":
        return _EN.get(text, text)
    return text


def tr(text: str, **kwargs) -> str:
    """Перевести строку и подставить параметры, если они есть."""
    out = _text(text)
    if kwargs:
        try:
            out = out.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            pass
    return out


def choice(value: str) -> str:
    """Перевести вариант выпадающего списка."""
    return _text(value)
