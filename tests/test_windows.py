import ctypes
import threading

import pytest

winreg = pytest.importorskip("winreg", reason="Windows only")

from jungle_display import render, windows


def test_only_one_copy_can_hold_the_lock(tmp_path):
    first = windows.acquire_lock(tmp_path / "lock")
    assert first and windows.acquire_lock(tmp_path / "lock") is None
    first.close()
    again = windows.acquire_lock(tmp_path / "lock")
    assert again
    again.close()


def test_autostart_on_and_off(monkeypatch):
    key = r"Software\JungleDisplayTest"
    monkeypatch.setattr(windows, "RUN_KEY", key)
    try:
        assert not windows.get_autostart()
        windows.set_autostart(False)
        windows.set_autostart(True)
        assert windows.get_autostart()
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            command = winreg.QueryValueEx(k, windows.RUN_NAME)[0]
        python, launcher = command.split('"')[1:4:2]
        assert command.endswith(" --hidden")
        assert windows.Path(python).name == "pythonw.exe" and windows.Path(python).exists()
        assert windows.Path(launcher).exists()
        windows.set_autostart(False)
        assert not windows.get_autostart()
    finally:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)


def test_hotkey_calls_the_action_and_reports_conflicts():
    pressed, key = threading.Event(), 0x87  # F24, not present on ordinary keyboards
    assert windows.listen_hotkeys({key: pressed.set}) == []
    assert windows.listen_hotkeys({key: pressed.set}) == [key]
    listener = next(t for t in threading.enumerate() if t.name == "hotkeys")
    ctypes.windll.user32.PostThreadMessageW(listener.native_id, windows._WM_HOTKEY, key, 0)
    assert pressed.wait(2)


def test_disk_counters_grow_and_unknown_drives_are_ignored(tmp_path):
    before = windows.read_disk_counters()
    (tmp_path / "data").write_bytes(b"x" * 100_000)
    after = windows.read_disk_counters()
    assert all(b >= a > 0 for a, b in zip(before, after)) and after[3] > before[3]
    assert windows.read_disk_counters("no such drive") is None


def test_every_icon_exists_in_the_font():
    if not windows.HAS_ICONS:
        pytest.skip("Segoe Fluent Icons is not installed")
    missing = bytes(windows.icon_font(40).getmask("\uffff"))
    for name, (glyph, _) in render.ICONS.items():
        assert bytes(windows.icon_font(40).getmask(glyph)) != missing, name
