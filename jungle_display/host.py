"""Picks the module for the operating system the app runs on.

The rest of the app only imports from here, never from `windows` or `macos` directly.
Both modules must provide every name listed below, with the same parameters and the
same kind of result; tests/test_host.py checks that.
"""

from __future__ import annotations

import sys

if sys.platform == "win32":
    from . import windows as _system
elif sys.platform == "darwin":
    from . import macos as _system
else:
    raise ImportError(f"Jungle Display does not support {sys.platform}")

FONTS = _system.FONTS
HAS_ICONS = _system.HAS_ICONS
PAGE_UP, PAGE_DOWN = _system.PAGE_UP, _system.PAGE_DOWN
WINDOW_FONTS = _system.WINDOW_FONTS
AUTOSTART_TEXT, AUTOSTART_ERROR = _system.AUTOSTART_TEXT, _system.AUTOSTART_ERROR
HOTKEY_TEXT, NO_WINDOW_TEXT = _system.HOTKEY_TEXT, _system.NO_WINDOW_TEXT

acquire_lock = _system.acquire_lock
connect_window = _system.connect_window
draw_icon = _system.draw_icon
fixed_mounts = _system.fixed_mounts
get_autostart = _system.get_autostart
listen_hotkeys = _system.listen_hotkeys
prepare_window = _system.prepare_window
read_disk_counters = _system.read_disk_counters
read_keychain = _system.read_keychain
read_processes = _system.read_processes
set_autostart = _system.set_autostart
start_tray = _system.start_tray
stop_tray = _system.stop_tray
window_image = _system.window_image
window_scale = _system.window_scale
window_visible = _system.window_visible
