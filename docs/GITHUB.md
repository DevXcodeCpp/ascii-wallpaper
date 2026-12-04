# GitHub, CI и выпуск пакетов

Документ описывает, как устроен репозиторий на GitHub, какие workflow
запускаются, как выпускается версия и как собираются пакеты. Внутреннее
устройство кода — в [DEVELOPMENT.md](DEVELOPMENT.md).

Репозиторий: <https://github.com/DevXcodeCpp/ascii-wallpaper>

## 1. Что лежит в репозитории

```
.github/workflows/
  ci.yml               линтер и тесты на push/pull request
  release.yml          сборка пакетов по тегу и публикация релиза
ascii_wall/            Python-пакет
tests/                 unit-тесты
packaging/
  common/              ascii-wall (запуск), .desktop
  deb/build.sh         сборка .deb через dpkg-deb
  rpm/ascii-wallpaper.spec
  flatpak/build.sh     flatpak-builder + python3-modules.json
  flatpak/io.github.ascii_wall.yml
  aur/PKGBUILD
  aur/.SRCINFO
  README.md            краткая инструкция по сборке
assets/                иконка и скриншоты
docs/                  DEVELOPMENT.md и этот файл
install.sh             установка ярлыка в меню XDG
uninstall.sh           удаление ярлыка
run.sh                 запуск без установки: python3 -m ascii_wall
pyproject.toml         метаданные, зависимости, entry point ascii-wall
requirements.txt       numpy, Pillow
CHANGELOG.md           история версий
```

Ветка по умолчанию — `main`. Релизы помечаются тегами `vX.Y.Z`, например
`v1.1.1`.

## 2. CI: `.github/workflows/ci.yml`

Запускается на каждый push в `main` и на pull request. Есть
`concurrency` с отменой устаревших запусков для той же ветки.

### 2.1 Job `test`

Матрица Python 3.11, 3.12, 3.13 на `ubuntu-latest`:

1. `actions/checkout@v4`;
2. `actions/setup-python@v5`;
3. установка `ffmpeg` из apt;
4. `pip install -r requirements.txt` и `ruff`;
5. `python -m compileall -q ascii_wall tests`;
6. `ruff check ascii_wall tests`;
7. `python -m unittest discover -s tests -v`.

В этом job нет PyGObject/GTK4, поэтому UI-тесты должны корректно
пропускаться при отсутствии `gi`. Это проверяется отдельно: 16 UI-тестов
скипаются, остальные (около 70) выполняются.

### 2.2 Job `gui-smoke`

Отдельная проверка GUI на GTK4 под Xvfb:

- ставит `python3-gi`, `gir1.2-gtk-4.0`, `python3-numpy`, `python3-pil`,
  `ffmpeg`, `xvfb`;
- импортирует `ascii_wall.ui.window`, `ascii_wall.ui.desktop`,
  `select_backend`/`X11Backend`;
- запускает `xvfb-run -a python3 -m ascii_wall --check`.

Job ловит ошибки импорта GTK и сломанную проверку зависимостей, не
открывая реальное окно на рабочем дисплее.

### 2.3 Локальный эквивалент

```bash
python3 -m compileall -q ascii_wall tests
ruff check ascii_wall tests
python3 -m unittest discover -s tests -v
xvfb-run -a python3 -m ascii_wall --check
```

Если `ruff` не установлен глобально, используйте виртуальное окружение
или `pip install ruff`. Версия Ruff в CI не закреплена, поэтому стоит
проверять локально той же мажорной версией.

## 3. Release workflow: `.github/workflows/release.yml`

Запускается:

- автоматически по push тега `v*`;
- вручную через `workflow_dispatch` с входом `tag` (тег или версия,
  по умолчанию `v1.1.1`).

Разрешения: `permissions: contents: write` — нужно для создания релиза и
загрузки артефактов. `concurrency` не отменяет уже идущий релиз
(`cancel-in-progress: false`).

### 3.1 Версия

В каждом job версия вычисляется из ссылки:

```bash
REF="${{ github.event.inputs.tag || github.ref_name }}"
VERSION="${REF#v}"
```

То есть тег `v1.1.1` даёт версию `1.1.1`. Для ручного запуска
используется вход `tag`; если указать `1.1.1`, `REF#v` оставит `1.1.1`,
но для RPM-скачивания архив берётся как `v$VERSION`, поэтому безопаснее
указывать `v1.1.1`.

### 3.2 Job `deb`

- checkout нужного ref;
- `OUT=$PWD/dist VERSION=... ./packaging/deb/build.sh`;
- артефакт `dist/*.deb` загружается как `deb`.

### 3.3 Job `rpm`

- ставит `rpm` и `curl`;
- создаёт `~/rpmbuild/{BUILD,BUILDROOT,RPMS,SOURCES,SPECS,SRPMS}`;
- скачивает `https://github.com/DevXcodeCpp/ascii-wallpaper/archive/refs/tags/v$VERSION.tar.gz`;
- подставляет версию в `packaging/rpm/ascii-wallpaper.spec`;
- собирает `rpmbuild -bb`;
- кладёт `*.rpm` в `dist/`.

Важно: для ручного запуска тег должен существовать на GitHub — иначе
скачивание архива упадёт.

### 3.4 Job `flatpak`

- ставит `flatpak`, `flatpak-builder`, `flatpak-pip-generator`;
- добавляет Flathub и ставит `org.gnome.Platform//48` и
  `org.gnome.Sdk//48`;
- запускает `./packaging/flatpak/build.sh`;
- загружает `dist/*.flatpak`.

Job помечен `continue-on-error: true`: Flatpak — самый тяжёлый и
непредсказуемый пакет, и его сбой не должен лишать релиз остальных
артефактов.

### 3.5 Job `aur`

- выполняется в контейнере `archlinux:latest`;
- ставит `base-devel`, `git`, `python`;
- подставляет `pkgver` в `packaging/aur/PKGBUILD`;
- собирает от непривилегированного пользователя `builder` через
  `makepkg -f --nodeps --noconfirm`;
- кладёт `*.pkg.tar.*`, `PKGBUILD` и `.SRCINFO` в `dist/`.

Тоже `continue-on-error: true`. `--nodeps` используется, потому что
зависимости GUI/GTK в контейнере не установлены; пакет всё равно
проверяется на этапе установки у пользователя.

### 3.6 Job `publish`

- запускается после `deb`, `rpm`, `flatpak`, `aur` (`needs`);
- условие: `always() && !cancelled()`, тег или ручной запуск;
- скачивает все артефакты в `dist/` с `merge-multiple: true`;
- публикует через `softprops/action-gh-release@v2` с
  `generate_release_notes: true`;
- прикрепляет всё содержимое `dist/*`.

Если необязательный пакет упал, `publish` всё равно выполняется и
публикует то, что собралось. Если упал обязательный job (`deb` или
`rpm`), релиз может остаться без соответствующего файла — смотрите логи.

## 4. Как выпустить новую версию

Ниже — процесс, использованный для `v1.1.1`.

### 4.1 Обновить версию

Версия хранится в нескольких местах; их нужно менять согласованно:

1. `ascii_wall/__init__.py` — `__version__`.
2. `pyproject.toml` — `[project] version`.
3. `packaging/rpm/ascii-wallpaper.spec` — `Version:` и запись в
   `%changelog`.
4. `packaging/aur/PKGBUILD` — `pkgver`.
5. `packaging/aur/.SRCINFO` — `pkgver` и `source`.
6. `packaging/README.md` — примеры имён файлов.
7. `CHANGELOG.md` — новый раздел.
8. `README.md`/`README.ru.md`, если версия упоминается в тексте.

Проверьте, что `packaging/deb/build.sh` берёт версию из
`ascii_wall.__version__` (или из `VERSION`), и что RPM spec и AUR
согласованы с тегом.

### 4.2 Проверить код

```bash
ruff check ascii_wall tests
python3 -m unittest discover -s tests -q
```

Для UI-изменений полезно прогнать headless-проверку:

```bash
xvfb-run -a python3 -c "from ascii_wall.ui import window, desktop; print('ok')"
```

Не запускайте GUI на рабочем дисплее без необходимости: используйте
Xvfb или Broadway.

### 4.3 Закоммитить и отправить

```bash
git add -A
git commit -m "Версия X.Y.Z"
git push origin main
```

Дождитесь зелёного CI на `main`. Только после этого ставьте тег: тег
должен указывать на проверенный коммит.

### 4.4 Поставить тег

```bash
git tag -a vX.Y.Z -m "ASCII Wallpaper X.Y.Z"
git push origin vX.Y.Z
```

Push тега запускает `Release packages`. Сборка может занять заметное
время: Flatpak и Arch — самые долгие job.

### 4.5 Проверить релиз

1. Откройте вкладку Actions и убедитесь, что workflow завершился.
2. Откройте <https://github.com/DevXcodeCpp/ascii-wallpaper/releases>.
3. Проверьте, что прикреплены ожидаемые файлы:
   - `ascii-wallpaper_X.Y.Z_all.deb`;
   - `ascii-wallpaper-X.Y.Z-*.noarch.rpm`;
   - `*.flatpak`;
   - `*.pkg.tar.zst`;
   - `PKGBUILD` и `.SRCINFO`.
4. Проверьте, что release notes и тег указывают на нужный коммит.

### 4.6 Если нужно пересобрать без нового тега

Используйте `workflow_dispatch`:

1. Actions → «Release packages» → Run workflow.
2. Укажите существующий тег, например `v1.1.1`.
3. Workflow пересоберёт пакеты и обновит релиз.

Повторная публикация перезаписывает одноимённые ассеты. Тег двигать не
нужно и не рекомендуется: он фиксирует исходный коммит релиза.

## 5. Секреты и токены

- Штатному workflow достаточно `GITHUB_TOKEN` с `contents: write`; он
  создаётся GitHub автоматически, отдельный PAT не нужен.
- Не храните PAT в репозитории, в `run.sh`, в `.desktop` или в логах.
  Если токен передан вручную, используйте его только через переменную
  окружения и askpass-скрипт, не печатая значение.
- Для локального `git push` можно настроить credential helper; не
  коммитьте файлы с токенами.
- Сторонние actions (`checkout`, `setup-python`, `upload-artifact`,
  `download-artifact`, `action-gh-release`) получают только необходимые
  права.

## 6. Пакеты

### 6.1 Debian/Ubuntu

`packaging/deb/build.sh` не требует внешних сборщиков, только
`dpkg-deb`. Пакет кладёт Python-модули в
`/usr/lib/python3/dist-packages`, команду — в `/usr/bin/ascii-wall`,
.desktop и иконку — в системные каталоги. Зависимости объявлены в
`DEBIAN/control`: `python3-numpy`, `python3-pil`, `python3-gi`,
`gir1.2-gtk-4.0`, `ffmpeg`.

### 6.2 RPM

`packaging/rpm/ascii-wallpaper.spec` собирается из tarball тега. В CI
версия подставляется через `sed`. Локально удобнее сначала обновить
`Version:` и путь к исходникам либо запустить workflow вручную.

### 6.3 Flatpak

`packaging/flatpak/build.sh` генерирует `python3-modules.json` (numpy и
Pillow из PyPI) и собирает приложение в песочнице GNOME 48. Нужны
`flatpak`, `flatpak-builder`, `flatpak-pip-generator` и установленные
runtime/SDK. Из-за тяжёлой сборки job не блокирует релиз.

### 6.4 AUR

`packaging/aur/PKGBUILD` и `.SRCINFO` можно публиковать в AUR как есть.
В CI пакет собирается в контейнере Arch и прикладывается к релизу.
Контрольная сумма исходников подставляется на этапе сборки; для
публикации в AUR обновите `sha256sums` после появления тега.

Подробности по локальной сборке — в
[packaging/README.md](../packaging/README.md).

## 7. Версия 1.1.1: что важно помнить

- Тег `v1.1.1` указывает на коммит `db45abb` («Версия 1.1.1»).
- После него в `main` был добавлен только тестовый коммит `ea54992`
  («Тесты UI пропускаются без PyGObject»), исправляющий CI. Тег
  намеренно не двигали: релизные артефакты собраны с `db45abb`.
- Release workflow для `v1.1.1` завершился успешно; опубликованы `.deb`,
  `.rpm`, Flatpak, пакет Arch и `PKGBUILD`.
- CI на `main` для `ea54992` завершился успешно.

Ссылка на релиз:
<https://github.com/DevXcodeCpp/ascii-wallpaper/releases/tag/v1.1.1>

## 8. Диагностика CI

| Симптом | Что проверить |
| --- | --- |
| UI-тесты падают с `ModuleNotFoundError: gi` | тесты должны скипаться при отсутствии `gi`; см. `tests/test_preview.py`, `tests/test_window_settings.py` |
| `ruff` падает только в CI | версия Ruff; локально запустите `ruff check ascii_wall tests` |
| GTK smoke не импортируется | установлены ли `python3-gi`, `gir1.2-gtk-4.0`, `xvfb` |
| RPM job не находит tarball | существует ли тег `vX.Y.Z` на GitHub |
| Flatpak/AUR упал, релиза нет | `publish` должен выполниться через `always()`; проверьте, что упал именно необязательный job |
| Ассеты не прикрепились | `permissions: contents: write`, имя тега, `dist/*` |
| Ручной запуск собрал не ту версию | вход `tag` должен быть `vX.Y.Z`, а не `X.Y.Z` |

## 9. Полезные ссылки

- CI: <https://github.com/DevXcodeCpp/ascii-wallpaper/actions/workflows/ci.yml>
- Releases workflow:
  <https://github.com/DevXcodeCpp/ascii-wallpaper/actions/workflows/release.yml>
- Релизы: <https://github.com/DevXcodeCpp/ascii-wallpaper/releases>
- Issues: <https://github.com/DevXcodeCpp/ascii-wallpaper/issues>
