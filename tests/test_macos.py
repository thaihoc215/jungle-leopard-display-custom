import ctypes
import fcntl
import os
import plistlib
import subprocess
import sys
import time

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

from jungle_display import macos, macos_app, render, system


def test_only_one_copy_can_hold_the_lock(tmp_path):
    first = macos.acquire_lock(tmp_path / "lock")
    assert first and macos.acquire_lock(tmp_path / "lock") is None
    first.close()
    again = macos.acquire_lock(tmp_path / "lock")
    assert again
    again.close()


def test_every_icon_has_a_symbol_that_draws_something():
    for name, (glyph, _) in render.ICONS.items():
        for size in (17, 26):
            mask = macos._symbol(macos.SYMBOLS[glyph], size)
            assert mask and mask.size == (size, size) and mask.getextrema()[1] > 200, name


def test_fonts_have_vietnamese_letters_and_different_weights():
    missing = bytes(render.font(40).getmask("\uffff"))
    for letter in "ĂÂĐÊÔƠƯăâđêôơưẠậẽỡự↓↑…·●":
        assert bytes(render.font(40).getmask(letter)) != missing, letter
    widths = [render.font(40, w).getlength("Màn hình") for w in ("regular", "semibold", "bold")]
    assert widths == sorted(set(widths))


def test_ps_output_is_understood():
    rows = macos.parse_processes(
        "    1  2048   1:02.50 Sat Dec 26 14:56:59 2026     /sbin/launchd\n"
        "  502   100 2-03:04:05 Sat Dec  5 04:56:59 2026     /Applications/A B.app/Contents/MacOS/A B (x)\n\n")
    assert [(r[0], *r[2:]) for r in rows] == [(1, "launchd", 62.5, 2048 * 1024), (502, "A B (x)", 183845, 102400)]
    assert rows[0][1] > rows[1][1] > 0


def test_process_list_covers_other_users_too():
    pids = {row[0]: row for row in macos.read_processes()}
    assert pids[1][2] == "launchd" and pids[1][4] > 0
    assert os.getpid() in pids


def test_startup_disk_is_listed_once():
    disk, = system.list_disks()
    assert disk.label == "Mac" and 0 < disk.free < disk.total
    # The system volume alone would report almost nothing used next to the same free space
    assert abs(disk.percent - 100 * (1 - disk.free / disk.total)) < 10


def test_autostart_opens_the_app_hidden_and_can_be_turned_off(tmp_path, monkeypatch):
    monkeypatch.setattr(macos, "LAUNCH_AGENT", tmp_path / "agents" / "x.plist")
    monkeypatch.setattr(macos_app, "APP", tmp_path / "Jungle Display.app")
    monkeypatch.setattr(macos_app, "install", lambda: macos_app.APP.mkdir())
    assert not macos.get_autostart()
    macos.set_autostart(False)
    macos.set_autostart(True)
    assert macos.get_autostart()
    command = plistlib.loads(macos.LAUNCH_AGENT.read_bytes())["ProgramArguments"]
    assert str(macos_app.APP) in command and command[-1] == "--hidden"
    macos_app.APP.rmdir()
    assert not macos.get_autostart()  # nothing would start any more
    macos.set_autostart(False)
    assert not macos.LAUNCH_AGENT.exists()


def test_app_bundle_is_complete_and_starts_this_folder(tmp_path):
    app_folder = macos_app.install(tmp_path / "Test.app")
    script = app_folder / "Contents" / "MacOS" / "launch"
    assert os.access(script, os.X_OK) and str(macos_app.PROJECT) in script.read_text()
    assert (app_folder / "Contents" / "Resources" / "icon.icns").stat().st_size > 1000
    subprocess.run(["/usr/bin/codesign", "--verify", str(app_folder)], check=True)
    macos_app.install(app_folder)  # again, over the old one


def test_hotkey_event_calls_the_action():
    pressed = []
    assert macos.listen_hotkeys({0x5A: lambda: pressed.append(1)}) == []  # F20
    carbon, event = macos._carbon, ctypes.c_void_p()
    carbon.CreateEvent(None, macos._code("keyb"), 5, ctypes.c_double(0), 0, ctypes.byref(event))
    key = macos._HotKeyID(macos._code("Jngl"), 0x5A)
    carbon.SetEventParameter(event, macos._code("----"), macos._code("hkid"), ctypes.c_ulong(8), ctypes.byref(key))
    carbon.SendEventToEventTarget(event, ctypes.c_void_p(carbon.GetEventDispatcherTarget()))
    assert pressed == [1]


def test_keychain_answers_are_reused_and_refusals_are_not_repeated(monkeypatch):
    now, calls, code = [100.0], [], [0]

    def run(command, **kwargs):
        calls.append(command)
        return macos.subprocess.CompletedProcess(command, code[0], b"secret\n", b"")

    monkeypatch.setattr(macos, "_keychain", {})
    monkeypatch.setattr(macos.subprocess, "run", run)
    monkeypatch.setattr(macos.time, "monotonic", lambda: now[0])
    assert macos.read_keychain("x") == macos.read_keychain("x") == "secret" and len(calls) == 1
    now[0] += macos.KEYCHAIN_KEEP
    code[0] = 44
    assert macos.read_keychain("x") is None and len(calls) == 2
    now[0] += macos.KEYCHAIN_RETRY - 1
    assert macos.read_keychain("x") is None and len(calls) == 2
    now[0] += 1
    code[0] = 0
    assert macos.read_keychain("x") == "secret"


def test_disk_counters_follow_real_writes_and_unknown_drives_are_ignored(tmp_path):
    before = macos.read_disk_counters()
    with open(tmp_path / "data", "wb") as file:
        file.write(os.urandom(20_000_000))
        file.flush()
        fcntl.fcntl(file, fcntl.F_FULLFSYNC)
    time.sleep(0.2)
    after = macos.read_disk_counters()
    assert after[1] - before[1] >= 20_000_000 and after[3] > before[3]
    active, _, written = system.disk_activity(before, after)
    assert 0 < active <= 100 and written > 0
    assert macos.read_disk_counters("no such drive") is None
