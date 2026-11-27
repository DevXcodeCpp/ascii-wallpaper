"""Наборы символов.

Каждый набор — это «рампа» плотности: символы упорядочены от самого тёмного
(обычно пробел) к самому светлому/плотному. Движок выбирает символ по
яркости ячейки, поэтому порядок важен.
"""

from __future__ import annotations

# name -> (отображаемое имя, рампа)
CHARSETS: dict[str, tuple[str, str]] = {
    # Классическая 70-уровневая рампа — максимальная детализация.
    "dense": (
        "Плотный (70)",
        " .'`^\",:;Il!i><~+_-?][}{1)(|\\/tfjrxnuvczXYUJCLQ0OZmwqpdbkhao*#MW&8%B@$",
    ),
    # Короткая, контрастная — хорошо читается издалека.
    "shades": ("Шейды", " .:-=+*#%@"),
    # Блочные элементы — «пиксельный» вид, без дither-мусора.
    "blocks": ("Блоки", " ░▒▓█"),
    # Вертикальные бары — эффект эквалайзера/осциллографа.
    "bars": ("Бары", " ▁▂▃▄▅▆▇█"),
    # Разреженные точки — снег/звёзды.
    "dots": ("Точки", " .·•∘○●◉"),
    # Буквы и цифры — «машинный» вид.
    "code": ("Код", " .-+*=xX0O#%@"),
    # Только 0/1.
    "binary": ("Бинарный", " 01"),
    # Типографские знаки.
    "punctuation": ("Пунктуация", " .,:;!?*#/\\|()[]{}<>"),
}

DEFAULT_CHARSET = "dense"


def resolve(name: str, custom: str = "") -> str:
    """Вернуть рампу по имени; custom используется, если name == 'custom'."""
    if name == "custom":
        chars = custom or CHARSETS[DEFAULT_CHARSET][1]
    else:
        chars = CHARSETS.get(name, CHARSETS[DEFAULT_CHARSET])[1]
    # Пробел обязателен в начале: тёмные ячейки должны быть пустыми.
    if not chars.startswith(" "):
        chars = " " + chars
    # Убираем дубликаты, сохраняя порядок (атлас не должен рисовать одно дважды).
    seen: set[str] = set()
    out: list[str] = []
    for ch in chars:
        if ch not in seen:
            seen.add(ch)
            out.append(ch)
    return "".join(out)


def display_name(name: str) -> str:
    return CHARSETS.get(name, (name, ""))[0]
