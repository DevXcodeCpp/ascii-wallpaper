"""Фоновый слой обоев: PID-файл, перезагрузка настроек и автозапуск.

Слой обоев живёт отдельным процессом и не зависит от GUI. Здесь собраны
небольшие операции, общие для окна настроек и самого процесса: кто сейчас
рисует обои, как попросить его перечитать config.json и что записать в
~/.config/autostart, чтобы обои запускались при входе в X11-сессию.
"""

from __future__ import annotations

import os
import signal
import time
from pathlib import Path

from .settings import CACHE_DIR, CONFIG_FILE

PID_FILE = CACHE_DIR / "desktop.pid"
AUTOSTART_FILE = (Path(os.environ.get("XDG_CONFIG_HOME", "~/.config")).expanduser()
                  / "autostart" / "ascii-wall.desktop")

_RELOAD_SIGNAL = getattr(signal, "SIGHUP", signal.SIGTERM)
_PROC = Path("/proc")


# ---------------------------------------------------------------------------
# процесс обоев
# ---------------------------------------------------------------------------
def _pid_alive(pid: int) -> bool:
    """Жив ли процесс (зомби считаем мёртвым)."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    try:
        stat = (_PROC / str(pid) / "stat").read_text()
    except OSError:
        return True
    # Формат: pid (comm) state ... — comm может содержать пробелы и скобки.
    close = stat.rfind(")")
    if close != -1 and stat[close + 2:close + 3] == "Z":
        return False
    return True


def _looks_like_wallpaper(pid: int) -> bool:
    """Защита от переиспользования PID: в cmdline должно быть наше приложение."""
    try:
        raw = (_PROC / str(pid) / "cmdline").read_bytes()
    except OSError:
        return True  # не Linux или нет доступа — доверяем PID-файлу
    cmd = raw.replace(b"\0", b" ").decode("utf-8", "replace")
    return "ascii_wall" in cmd and ("--desktop" in cmd or "desktop-proto" in cmd)


def _read_raw(path: Path | None = None) -> int | None:
    path = Path(path) if path else PID_FILE
    try:
        pid = int(path.read_text().strip())
    except (OSError, ValueError):
        return None
    return pid if pid > 0 else None


def read_pid(path: Path | None = None) -> int | None:
    """PID из файла, если процесс ещё жив. Устаревший файл удаляется."""
    path = Path(path) if path else PID_FILE
    pid = _read_raw(path)
    if pid is None:
        return None
    if not _pid_alive(pid):
        path.unlink(missing_ok=True)
        return None
    return pid


def running(path: Path | None = None) -> int | None:
    """PID реально работающего слоя обоев (или None)."""
    path = Path(path) if path else PID_FILE
    pid = read_pid(path)
    if pid is None:
        return None
    if not _looks_like_wallpaper(pid):
        path.unlink(missing_ok=True)
        return None
    return pid


def claim(pid: int | None = None, path: Path | None = None) -> Path:
    """Записать свой PID, чтобы GUI мог найти фоновые обои после перезапуска."""
    path = Path(path) if path else PID_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    pid = int(pid if pid is not None else os.getpid())
    # Атомарная запись: GUI может прочитать файл в этот же момент.
    tmp = path.with_name(f"{path.name}.{pid}.tmp")
    tmp.write_text(str(pid), encoding="ascii")
    tmp.replace(path)
    return path


def release(pid: int | None = None, path: Path | None = None) -> None:
    """Убрать PID-файл (только если он указывает на ожидаемый процесс)."""
    path = Path(path) if path else PID_FILE
    if pid is not None and _read_raw(path) != int(pid):
        return
    path.unlink(missing_ok=True)


def request_reload(pid: int, timeout: float = 0.0) -> bool:
    """Попросить процесс обоев сразу перечитать настройки."""
    try:
        os.kill(int(pid), _RELOAD_SIGNAL)
    except OSError:
        return False
    if timeout > 0:
        time.sleep(timeout)
    return True


def stop(pid: int, timeout: float = 2.0,
         path: Path | None = None) -> bool:
    """Аккуратно остановить фоновые обои, затем снять PID-файл."""
    pid = int(pid)
    ok = False
    if _pid_alive(pid):
        try:
            os.kill(pid, signal.SIGTERM)
            ok = True
        except OSError:
            pass
        deadline = time.monotonic() + max(0.1, timeout)
        while _pid_alive(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        if _pid_alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    release(pid, path)
    return ok


# ---------------------------------------------------------------------------
# автозапуск
# ---------------------------------------------------------------------------
def _default_autostart_file() -> Path:
    return AUTOSTART_FILE


def autostart_enabled(path: Path | None = None) -> bool:
    path = Path(path) if path else _default_autostart_file()
    return path.exists()


def autostart_text(python: str, root: Path, config: Path | None = None) -> str:
    """Desktop Entry для обычного X11-слоя обоев, а не полноэкранного окна."""
    exe = f'"{python}" -m ascii_wall --desktop-proto'
    if config is not None:
        exe += f' --config "{config}"'
    # В Exec знак % имеет особый смысл — экранируем его как %%.
    exe = exe.replace("%", "%%")
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=ASCII Wallpaper (desktop layer)\n"
        "Comment=Живые ASCII-обои под окнами X11\n"
        f"Exec={exe}\n"
        f"Path={root}\n"
        "Icon=ascii-wall\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    )


def write_autostart(python: str, root: Path, config: Path | None = None,
                    path: Path | None = None) -> Path:
    path = Path(path) if path else _default_autostart_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(autostart_text(python, root, config), encoding="utf-8")
    return path


def remove_autostart(path: Path | None = None) -> None:
    path = Path(path) if path else _default_autostart_file()
    path.unlink(missing_ok=True)


def default_config() -> Path:
    return CONFIG_FILE
