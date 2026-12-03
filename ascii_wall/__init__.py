"""ASCII Wallpaper — живые цветные ASCII-обои из видео.

Пакет разделён на слои:
    charsets   — наборы символов (рампы плотности)
    settings   — модель настроек (сериализуется в JSON)
    fonts      — поиск моноширинных шрифтов
    glyphs     — атлас глифов (альфа-маски символов)
    engine     — ядро рендера: кадр -> цветной ASCII -> RGB-изображение
    sources    — источники кадров (файл, камера, картинка, демо)
    pipeline   — связка источник + движок + фоновый поток рендера
    export     — сохранение результата (mp4/gif/png)
    wallpaper  — установка обоев (GNOME/KDE/X11)
    terminal   — проигрывание прямо в терминале (ANSI truecolor)
"""

__version__ = "1.1.1"
__app_id__ = "io.github.ascii_wall"
__app_name__ = "ASCII Wallpaper"
