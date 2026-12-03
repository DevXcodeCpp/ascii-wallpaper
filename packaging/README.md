# Сборка пакетов

Все пакеты собираются из одного дерева и ставят команду `ascii-wall`,
.desktop-файл и иконку. Версия берётся из `ascii_wall.__version__` или из
тега релиза (`v1.1.1` → `1.1.1`).

## Debian / Ubuntu (.deb)

Нужен только `dpkg-deb`:

```bash
./packaging/deb/build.sh
# dist/ascii-wallpaper_1.1.1_all.deb
sudo apt install ./dist/ascii-wallpaper_1.1.1_all.deb
```

Скрипт кладёт пакет в `/usr/lib/python3/dist-packages`, поэтому
зависимости (`python3-numpy`, `python3-pil`, `python3-gi`,
`gir1.2-gtk-4.0`, `ffmpeg`) должны быть установлены из репозитория
дистрибутива.

## RPM (Fedora / openSUSE)

```bash
rpmbuild -bb packaging/rpm/ascii-wallpaper.spec
```

В CI spec собирается из tarball текущего тега. Локально удобнее сначала
поправить `Version:` и путь к исходникам, либо запустить workflow
`Release packages` вручную.

## Flatpak

Нужны `flatpak`, `flatpak-builder` и `flatpak-pip-generator`:

```bash
flatpak remote-add --if-not-exists flathub \
  https://flathub.org/repo/flathub.flatpakrepo
flatpak install -y flathub org.gnome.Platform//48 org.gnome.Sdk//48
./packaging/flatpak/build.sh
# dist/ascii-wallpaper.flatpak
flatpak install --user dist/ascii-wallpaper.flatpak
```

Скрипт генерирует `python3-modules.json` (numpy и Pillow из PyPI) и
собирает приложение в песочнице. Из-за тяжёлой сборки Flatpak в CI
разрешено завершиться с ошибкой, не блокируя остальные артефакты.

## AUR (Arch Linux)

`packaging/aur/PKGBUILD` и `.SRCINFO` можно публиковать в AUR как есть.
Локальная сборка:

```bash
cd packaging/aur
makepkg -si
```

В CI пакет собирается в контейнере `archlinux` и прикладывается к релизу
вместе с `PKGBUILD` и `.SRCINFO`. Контрольная сумма исходников
подставляется на этапе сборки; для публикации в AUR обновите
`sha256sums` после появления тега.

## GitHub Actions

Workflow `.github/workflows/release.yml` запускается по тегу `v*` или
вручную (`workflow_dispatch`). Он собирает deb, rpm, Flatpak и пакет
Arch, а затем прикрепляет всё к GitHub Release. Если один из
необязательных форматов (Flatpak/AUR) не собрался, остальные артефакты
всё равно публикуются.
