"""Everything that is Windows only. `macos.py` provides the same names, see `host.py`."""

from __future__ import annotations

import ctypes
import msvcrt
import os
import struct
import sys
import threading
import winreg
from ctypes import wintypes
from functools import lru_cache
from pathlib import Path

import psutil
from PIL import ImageFont

LAUNCHER = Path(__file__).resolve().parent.parent / "JungleDisplay.pyw"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "JungleDisplay"

_FONT_DIR = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
# weight: (file, name of the variation inside a variable font)
FONTS = {"regular": (_FONT_DIR / "segoeui.ttf", ""), "semibold": (_FONT_DIR / "seguisb.ttf", ""),
         "bold": (_FONT_DIR / "segoeuib.ttf", "")}
# The icons come with the Segoe Fluent Icons font in Windows 11. Windows 10 only has the
# older font, which lacks some of them, so there the dashboard shows text only.
ICON_FONT = _FONT_DIR / "SegoeIcons.ttf"
HAS_ICONS = ICON_FONT.exists()


@lru_cache
def icon_font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(ICON_FONT, size)


def draw_icon(d, x: float, y: float, glyph: str, size: int, color: str) -> None:
    """Draw an icon with its left edge at x, centered on y."""
    d.text((x, y), glyph, font=icon_font(size), fill=color, anchor="lm")


def read_keychain(service: str) -> str | None:
    """Always None: on Windows, Claude Code keeps its sign-in in a file."""
    return None


def fixed_mounts() -> list[tuple[str, str]]:
    """(label, folder) of the fixed disks: no network drives, optical drives or empty card readers."""
    return [(part.mountpoint.rstrip("\\"), part.mountpoint)
            for part in psutil.disk_partitions(all=False) if "fixed" in part.opts]


def acquire_lock(path: Path):
    """Lock that allows only one running copy. Returns None if another copy holds it;
    otherwise keep the returned object until exit."""
    handle = open(path, "a")
    try:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        return None
    return handle


def prepare_window() -> None:
    """Sharp text on scaled displays, and a separate taskbar icon."""
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("JungleDisplay")


WINDOW_FONTS = {"normal": ("Segoe UI", 10), "strong": ("Segoe UI Semibold", 10), "status": ("Segoe UI Semibold", 11)}
AUTOSTART_TEXT = "Tự chạy cùng Windows"
AUTOSTART_ERROR = "Windows không cho đổi cài đặt tự chạy."
HOTKEY_TEXT = "Đổi trang: Ctrl + Alt + PgDn / PgUp.  Đóng cửa sổ thì app vẫn chạy."
NO_WINDOW_TEXT = "App đang chạy ở chế độ không có cửa sổ.\nBấm stop.cmd rồi mở lại."


def window_scale(root) -> float:
    return root.winfo_fpixels("1i") / 96


def window_image(img, root):
    """The image in the form Tk can show."""
    from PIL import ImageTk  # load Tk only when needed
    return ImageTk.PhotoImage(img, master=root)


def connect_window(root, show, quit) -> None:
    """Nothing to do: Windows has no app-wide open and quit commands."""


def window_visible(visible: bool) -> None:
    """Nothing to do: the taskbar button comes and goes with the window."""


def start_tray(tray) -> None:
    tray.run_detached()


def stop_tray(tray) -> None:
    tray.stop()


def _launch_command() -> str:
    python = Path(sys.executable).with_name("pythonw.exe")
    return f'"{python}" "{LAUNCHER}" --hidden'


def get_autostart() -> bool:
    """Whether the app starts at sign-in (and from the current folder)."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return winreg.QueryValueEx(key, RUN_NAME)[0] == _launch_command()
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, _launch_command())
            return
        try:
            winreg.DeleteValue(key, RUN_NAME)
        except FileNotFoundError:
            pass


PAGE_UP, PAGE_DOWN = 0x21, 0x22
_CTRL_ALT_NOREPEAT = 0x0002 | 0x0001 | 0x4000
_WM_HOTKEY = 0x0312


def listen_hotkeys(actions: dict) -> list[int]:
    """Ctrl+Alt+<key> shortcuts that work while another app is in front.

    `actions` is {key code: function}; functions are called on a separate thread.
    Returns the keys that could not be registered because another app has them.
    """
    user32, failed, ready = ctypes.windll.user32, [], threading.Event()

    def loop() -> None:
        # Windows delivers a hotkey only to the thread that registered it
        for key in actions:
            if not user32.RegisterHotKey(None, key, _CTRL_ALT_NOREPEAT, key):
                failed.append(key)
        ready.set()
        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == _WM_HOTKEY:
                actions[message.wParam]()

    threading.Thread(target=loop, daemon=True, name="hotkeys").start()
    ready.wait(2)
    return failed


_kernel32 = ctypes.WinDLL("kernel32")
_kernel32.CreateFileW.restype = wintypes.HANDLE
_kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
_kernel32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                      ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_SHARE_READ_WRITE, _OPEN_EXISTING, _IOCTL_DISK_PERFORMANCE = 3, 3, 0x70020


def read_disk_counters(drive: str = "") -> tuple[int, int, int, int] | None:
    """(bytes read, bytes written, idle time, clock) of a drive such as `C:`, by default
    the Windows drive. Times are in 100 ns. None if Windows does not provide them.

    Opening with access 0 only allows querying, so it needs no admin rights.
    """
    path = "\\\\.\\" + (drive or os.environ.get("SystemDrive", "C:"))
    handle = _kernel32.CreateFileW(path, 0, _SHARE_READ_WRITE, None, _OPEN_EXISTING, 0, None)
    if handle in (None, _INVALID_HANDLE):
        return None
    try:
        buf, size = ctypes.create_string_buffer(88), wintypes.DWORD()
        if not _kernel32.DeviceIoControl(handle, _IOCTL_DISK_PERFORMANCE, None, 0, buf, len(buf),
                                         ctypes.byref(size), None):
            return None
    finally:
        _kernel32.CloseHandle(handle)
    # Field offsets in DISK_PERFORMANCE
    read, written, _, _, idle = struct.unpack_from("<5q", buf)
    clock, = struct.unpack_from("<q", buf, 56)
    return read, written, idle, clock


_ntdll = ctypes.WinDLL("ntdll")
_SYSTEM_PROCESS_INFORMATION = 5
_BUFFER_TOO_SMALL = 0xC0000004


def read_processes() -> list[tuple[int, int, str, float, int]]:
    """(pid, creation time, name, CPU seconds, private RAM) of every process.

    Asks Windows once for all of them. psutil has to open each process, which costs
    several CPU seconds per pass on a machine with many processes. RAM is the private
    working set, the same number Task Manager shows.
    """
    size = 1 << 20
    while True:
        buf = ctypes.create_string_buffer(size)
        needed = ctypes.c_ulong()
        status = _ntdll.NtQuerySystemInformation(
            _SYSTEM_PROCESS_INFORMATION, buf, size, ctypes.byref(needed)) & 0xFFFFFFFF
        if status != _BUFFER_TOO_SMALL:
            break
        size = max(size * 2, needed.value + (1 << 16))
    if status:
        raise OSError(f"NtQuerySystemInformation: 0x{status:08x}")
    # Field offsets in SYSTEM_PROCESS_INFORMATION on 64-bit Windows
    base, at, out = ctypes.addressof(buf), 0, []
    while True:
        step, _, private = struct.unpack_from("<IIq", buf, at)
        created, user, kernel, name_bytes = struct.unpack_from("<qqqH", buf, at + 32)
        name_ptr, = struct.unpack_from("<Q", buf, at + 64)
        pid, = struct.unpack_from("<Q", buf, at + 80)
        name = ""
        if name_ptr:
            start = name_ptr - base
            name = buf[start:start + name_bytes].decode("utf-16-le", "replace")
        out.append((pid, created, name, (user + kernel) / 1e7, private))
        if not step:
            return out
        at += step
