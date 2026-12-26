"""Everything that is macOS only. Provides the same names as `windows.py`, see `host.py`."""

from __future__ import annotations

import ctypes
import fcntl
import io
import os
import plistlib
import re
import subprocess
import sys
import threading
import time
from functools import lru_cache
from pathlib import Path

import AppKit
import psutil
from PIL import Image

# San Francisco, the system font: one variable file that holds every weight
_SYSTEM_FONT = Path("/System/Library/Fonts/SFNS.ttf")
FONTS = {"regular": (_SYSTEM_FONT, "Regular"), "semibold": (_SYSTEM_FONT, "Semibold"),
         "bold": (_SYSTEM_FONT, "Bold")}

HAS_ICONS = True
# render.py names icons by their Segoe Fluent Icons character; these are the matching SF Symbols
SYMBOLS = {
    "\ueea1": "cpu", "\ue950": "square.grid.3x3", "\ueea0": "memorychip", "\ue967": "internaldrive",
    "\ue774": "globe", "\ue9d9": "waveform.path.ecg", "\ue81e": "square.3.layers.3d",
    "\ue787": "calendar", "\ue756": "terminal", "\uec4a": "speedometer",
    "\ue77b": "person", "\ue821": "briefcase", "\ue8bd": "message", "\ue823": "clock",
}


@lru_cache
def _symbol(name: str, size: int) -> Image.Image | None:
    """Coverage mask of an SF Symbol, size x size; None if this macOS does not have it."""
    symbol = AppKit.NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
    if symbol is None:
        return None
    symbol = symbol.imageWithSymbolConfiguration_(
        AppKit.NSImageSymbolConfiguration.configurationWithPointSize_weight_(size, AppKit.NSFontWeightSemibold))
    width, height = symbol.size()
    scale = size / max(width, height)
    width, height = width * scale, height * scale
    bitmap = AppKit.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, size, size, 8, 4, True, False, AppKit.NSCalibratedRGBColorSpace, size * 4, 32)
    AppKit.NSGraphicsContext.saveGraphicsState()
    try:
        AppKit.NSGraphicsContext.setCurrentContext_(
            AppKit.NSGraphicsContext.graphicsContextWithBitmapImageRep_(bitmap))
        symbol.drawInRect_(AppKit.NSMakeRect((size - width) / 2, (size - height) / 2, width, height))
    finally:
        AppKit.NSGraphicsContext.restoreGraphicsState()
    return Image.frombytes("RGBA", (size, size), bytes(bitmap.bitmapData())).getchannel("A")


def draw_icon(d, x: float, y: float, glyph: str, size: int, color: str) -> None:
    """Draw an icon with its left edge at x, centered on y."""
    mask = _symbol(SYMBOLS[glyph], size)
    if mask:
        d.bitmap((round(x), round(y - size / 2)), mask, fill=color)


def acquire_lock(path: Path):
    """Lock that allows only one running copy. Returns None if another copy holds it;
    otherwise keep the returned object until exit."""
    handle = open(path, "a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


WINDOW_FONTS = {"normal": (".AppleSystemUIFont", 12), "strong": (".AppleSystemUIFont", 12, "bold"),
                "status": (".AppleSystemUIFont", 13, "bold")}
AUTOSTART_TEXT = "Tự chạy khi đăng nhập"
AUTOSTART_ERROR = "macOS không cho đổi cài đặt tự chạy."
HOTKEY_TEXT = "Đổi trang: Control + Option + PgDn / PgUp.  Đóng cửa sổ thì app vẫn chạy."
NO_WINDOW_TEXT = "App đang chạy ở chế độ không có cửa sổ.\nChạy lệnh stop rồi mở lại."


def prepare_window() -> None:
    """Some Python builds cannot find their own Tcl/Tk files from inside a virtual environment."""
    for variable, folder in (("TCL_LIBRARY", "tcl8.6"), ("TK_LIBRARY", "tk8.6")):
        path = Path(sys.base_prefix) / "lib" / folder
        if path.is_dir():
            os.environ.setdefault(variable, str(path))


def window_scale(root) -> float:
    """macOS scales windows for sharp screens by itself."""
    return 1.0


def window_image(img, root):
    """The image in the form Tk can show. Passed as PNG, because Pillow's own ImageTk does not
    work with Python builds that have Tk built in, such as some that uv installs."""
    import tkinter  # load Tk only when needed
    data = io.BytesIO()
    img.save(data, "PNG", compress_level=1)
    return tkinter.PhotoImage(data=data.getvalue(), format="png", master=root)


def connect_window(root, show, quit) -> None:
    """Opening the app again or clicking its Dock icon shows the window; Command+Q quits."""
    root.createcommand("tk::mac::ReopenApplication", show)
    root.createcommand("tk::mac::Quit", quit)


def window_visible(visible: bool) -> None:
    """With the window closed, only the menu bar icon remains, not the Dock icon."""
    application = AppKit.NSApplication.sharedApplication()
    application.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular if visible
                                     else AppKit.NSApplicationActivationPolicyAccessory)
    if visible:
        application.activateIgnoringOtherApps_(True)


def start_tray(tray) -> None:
    """Tk already runs the event loop. `run_detached` would touch the menu bar from another
    thread, which macOS does not allow, so show the icon from this one."""
    tray.visible = True


def stop_tray(tray) -> None:
    tray.visible = False


LAUNCH_AGENT = Path.home() / "Library" / "LaunchAgents" / "local.jungle-display.plist"


def _launch_agent() -> dict:
    from .macos_app import APP, IDENTIFIER
    return {"Label": IDENTIFIER, "RunAtLoad": True,
            "ProgramArguments": ["/usr/bin/open", "-g", str(APP), "--args", "--hidden"]}


def get_autostart() -> bool:
    """Whether the app starts at login."""
    from .macos_app import APP
    try:
        return plistlib.loads(LAUNCH_AGENT.read_bytes()) == _launch_agent() and APP.exists()
    except (OSError, ValueError, plistlib.InvalidFileException):
        return False


def set_autostart(enabled: bool) -> None:
    """Takes effect at the next login."""
    from .macos_app import APP, install
    if not enabled:
        LAUNCH_AGENT.unlink(missing_ok=True)
        return
    if not APP.exists():
        install()
    LAUNCH_AGENT.parent.mkdir(parents=True, exist_ok=True)
    LAUNCH_AGENT.write_bytes(plistlib.dumps(_launch_agent()))


KEYCHAIN_KEEP = 30.0    # seconds an answer is reused, because sessions are listed every 2 s
KEYCHAIN_RETRY = 600.0  # after a refusal, so that macOS does not keep asking the user
_keychain: dict[str, tuple[float, str | None]] = {}  # service: (use until, secret), in memory only
_keychain_lock = threading.Lock()


def read_keychain(service: str) -> str | None:
    """The secret another program stored in the login keychain; None if missing or refused.

    Uses `security`, the tool Claude Code itself saves with. macOS may ask the user to allow it.
    """
    with _keychain_lock:
        until, secret = _keychain.get(service, (0.0, None))
        if time.monotonic() < until:
            return secret
        try:
            result = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", service, "-w"],
                                    stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
            secret = result.stdout.decode("utf-8", "replace").strip() if result.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired):
            secret = None
        _keychain[service] = (time.monotonic() + (KEYCHAIN_KEEP if secret else KEYCHAIN_RETRY), secret)
        return secret


PAGE_UP, PAGE_DOWN = 0x74, 0x79  # virtual key codes
_CONTROL_OPTION = 0x1000 | 0x0800


def _code(text: str) -> int:
    """Carbon names things with four letters packed into a number."""
    return int.from_bytes(text.encode("ascii"), "big")


class _EventType(ctypes.Structure):
    _fields_ = [("group", ctypes.c_uint32), ("kind", ctypes.c_uint32)]


class _HotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


_Handler = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
_carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
_carbon.GetEventDispatcherTarget.restype = ctypes.c_void_p
_carbon.InstallEventHandler.argtypes = [ctypes.c_void_p, _Handler, ctypes.c_ulong, ctypes.POINTER(_EventType),
                                        ctypes.c_void_p, ctypes.c_void_p]
_carbon.RegisterEventHotKey.argtypes = [ctypes.c_uint32, ctypes.c_uint32, _HotKeyID, ctypes.c_void_p,
                                        ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
_carbon.GetEventParameter.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                                      ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p]
_handlers: list = []  # Carbon keeps only a bare pointer, so the functions must stay alive here


def listen_hotkeys(actions: dict) -> list[int]:
    """Control+Option+<key> shortcuts that work while another app is in front.

    `actions` is {key code: function}; functions are called by the window's event loop, on the
    main thread. Returns the keys that could not be registered. Unlike watching the keyboard,
    this needs no permission from the user.
    """
    def pressed(_next, event, _data) -> int:
        key = _HotKeyID()
        _carbon.GetEventParameter(event, _code("----"), _code("hkid"), None, ctypes.sizeof(key), None,
                                  ctypes.byref(key))
        if key.id in actions:
            actions[key.id]()
        return 0

    handler, kind, target = _Handler(pressed), _EventType(_code("keyb"), 5), _carbon.GetEventDispatcherTarget()
    if _carbon.InstallEventHandler(target, handler, 1, ctypes.byref(kind), None, None):
        return list(actions)
    _handlers.append(handler)
    return [key for key in actions
            if _carbon.RegisterEventHotKey(key, _CONTROL_OPTION, _HotKeyID(_code("Jngl"), key), target, 0,
                                           ctypes.byref(ctypes.c_void_p()))]


def fixed_mounts() -> list[tuple[str, str]]:
    """(label, folder) of the startup disk. macOS splits it into several volumes that share
    the same free space; the user's files are on the Data volume."""
    data = "/System/Volumes/Data"
    return [("Mac", data if os.path.isdir(data) else "/")]


@lru_cache
def _startup_drive() -> str:
    """Name of the physical drive, such as `disk0`, behind the startup volume. Volumes are on a
    virtual disk (`disk3`) that has no counters of its own. Empty if unknown."""
    try:
        result = subprocess.run(["/usr/sbin/diskutil", "info", "-plist", fixed_mounts()[0][1]],
                                capture_output=True, check=True, timeout=20)
        info = plistlib.loads(result.stdout)
        stores = info.get("APFSPhysicalStores") or [{}]
        name = stores[0].get("APFSPhysicalStore") or info.get("ParentWholeDisk") or ""
    except (OSError, subprocess.SubprocessError, ValueError, plistlib.InvalidFileException):
        return ""
    match = re.match(r"disk\d+", name)
    return match[0] if match else ""


def read_disk_counters(drive: str = "") -> tuple[int, int, int, int] | None:
    """(bytes read, bytes written, idle time, clock) of a drive such as `disk0`, by default
    the startup drive. Times are in 100 ns. None if macOS does not provide them.

    macOS adds up the time of requests that run side by side and has no idle time, so idle is
    the clock minus that sum. Under heavy load it runs backwards; `disk_activity` shows 100%.
    """
    counters = psutil.disk_io_counters(perdisk=True, nowrap=False).get(drive or _startup_drive())
    if counters is None:
        return None
    clock = time.monotonic_ns() // 100
    return counters.read_bytes, counters.write_bytes, clock - (counters.read_time + counters.write_time) * 10_000, clock


def _cpu_seconds(text: str) -> float:
    """`ps` writes CPU time as [[days-]hours:]minutes:seconds."""
    days, _, clock = text.rpartition("-")
    total = 0.0
    for part in clock.split(":"):
        total = total * 60 + float(part)
    return total + int(days or 0) * 86400


@lru_cache(maxsize=4096)
def _created(text: str) -> int:
    return int(time.mktime(time.strptime(text)))


def parse_processes(output: str) -> list[tuple[int, int, str, float, int]]:
    rows = []
    for line in output.splitlines():
        # pid, memory in KB, CPU time, start time in five words, path of the program
        parts = line.split(None, 8)
        if len(parts) == 9:
            rows.append((int(parts[0]), _created(" ".join(parts[3:8])), parts[8].strip().rsplit("/", 1)[-1],
                         _cpu_seconds(parts[2]), int(parts[1]) * 1024))
    return rows


def read_processes() -> list[tuple[int, int, str, float, int]]:
    """(pid, creation time, name, CPU seconds, RAM) of every process.

    Uses `ps` because psutil may not read other users' processes without admin rights.
    RAM is the resident size, which includes shared memory, so it can be higher than the
    number in Activity Monitor.
    """
    result = subprocess.run(["/bin/ps", "-axo", "pid=,rss=,time=,lstart=,comm="], capture_output=True, check=True,
                            timeout=10, env={"LC_ALL": "C"})
    return parse_processes(result.stdout.decode("utf-8", "replace"))
