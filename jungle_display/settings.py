"""Settings stored in the `data` folder. The running app rereads them every frame, so
changes from the window or the command line apply right away."""

from __future__ import annotations

from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"

ORIENTATIONS = {0: "Ngang", 90: "Dọc", 180: "Ngang, lật ngược", 270: "Dọc, lật ngược"}


def _read(name: str) -> int | None:
    try:
        return int((DATA / name).read_text())
    except (OSError, ValueError):
        return None


def _write(name: str, value: int) -> None:
    DATA.mkdir(exist_ok=True)
    (DATA / name).write_text(str(value))


def get_rotation() -> int:
    """Clockwise rotation in degrees."""
    value = _read("rotation")
    return value if value in ORIENTATIONS else 0


def set_rotation(degrees: int) -> None:
    _write("rotation", degrees % 360)


def get_brightness() -> int:
    """Brightness, 10-100 percent; full brightness if never set."""
    value = _read("brightness")
    return 100 if value is None else max(10, min(100, value))


def set_brightness(level: int) -> None:
    _write("brightness", max(10, min(100, level)))


def get_page() -> int:
    """Selected page, counted from 0."""
    return max(0, _read("page") or 0)


def set_page(page: int) -> None:
    _write("page", page)


def get_auto_page() -> int:
    """Seconds between automatic page changes, 0 means off."""
    return max(0, _read("auto_page") or 0)


def set_auto_page(seconds: int) -> None:
    _write("auto_page", seconds)


def get_jump() -> bool:
    """Whether to open the Claude page when a session is waiting (on by default)."""
    return _read("jump") != 0


def set_jump(enabled: bool) -> None:
    _write("jump", int(enabled))


def get_language() -> str:
    """Language code: vi (default) or en."""
    return "en" if _read("english") else "vi"


def set_language(code: str) -> None:
    _write("english", int(code == "en"))
