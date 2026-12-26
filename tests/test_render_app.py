import os
import threading
import time
from collections import namedtuple
from datetime import datetime, timedelta, timezone

import pytest
import serial

from jungle_display import app, claude, render, settings, system

Net = namedtuple("Net", "bytes_recv bytes_sent")


@pytest.fixture(autouse=True)
def own_data_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA", tmp_path)


def full_snapshot(disks=1, limits=3, stale=False, accounts=("",)):
    reset = datetime.now(timezone.utc) + timedelta(days=6, hours=23)
    return render.Snapshot(
        datetime(2026, 12, 23, 23, 58),
        system.SystemStats(100, 100, 128 * 1024**3, 128 * 1024**3, 9e9, 9e9, [0, 100] * 30, [100] * 60, [0, 9e9] * 30, [9e9] * 60, [0, 5, 100, 100] * 8,
                           100.0, 9e9, 9e9, [0, 100] * 30),
        [system.Disk(f"{c}:", 99.9, 10**13, 2 * 10**13) for c in "CDEFG"[:disks]],
        system.TopProcesses([("W" * 60, 100.0)] * 8, [("tiến trình " * 9, 64 * 1024**3)] * 8),
        [claude.Session("W" * 90, "W" * 90, s, time.time() - 9e5, "", accounts[-1]) for s in ("waiting", "working", "idle")] * 5,
        [claude.Limits([claude.Limit("TUẦN MODELRẤTDÀI", 100, reset)] * limits, time.time(), stale, a) for a in accounts])


@pytest.mark.parametrize("snap", [render.Snapshot(datetime(2026, 1, 1)), full_snapshot(),
                                  full_snapshot(5, 1, True), full_snapshot(0, 6),
                                  *(full_snapshot(2, n, n == 0, ("Personal", "Work " * 9)) for n in (0, 1, 2, 3)),
                                  *(full_snapshot(2, n, n == 0, ("Personal", "Work " * 9, "GPT", "X")) for n in (0, 1, 2, 3))])
@pytest.mark.parametrize("portrait", [False, True])
@pytest.mark.parametrize("page", [0, 1, 2])
def test_render_handles_empty_and_extreme_data(snap, portrait, page):
    img = render.render(snap, portrait, page)
    w, h = img.size
    assert (w, h) == ((462, 1920) if portrait else (1920, 462))
    # No text spills past the outer edge of the panels
    edge = {img.getpixel((x, y)) for x in range(w) for y in (4, h - 5)}
    edge |= {img.getpixel((x, y)) for x in (4, w - 5) for y in range(h)}
    assert edge == {(13, 8, 32)}


def test_formatting():
    assert [render.fmt_duration(s) for s in (-5, 16, 59, 60, 960, 3600, 57600, 3660 * 5, 86400, 90000)] == [
        "0s", "16s", "59s", "1m", "16m", "1h", "16h", "5h05", "1n", "1n 1h"]
    assert render.fmt_rate(6554) == "6.4 KB/s" and render.fmt_rate(5 * 1024**2) == "5.0 MB/s"
    assert [render.fmt_disk_rate(mb * 1024**2) for mb in (0, 18.5, 99.96, 7000)] == [
        "0.0 MB/s", "18.5 MB/s", "100 MB/s", "7000 MB/s"]
    assert render.level_color(74) == render.CYAN and render.level_color(90) == render.RED


def test_vpn_traffic_is_not_counted_twice():
    old = {"Wi-Fi": Net(0, 0), "VPN": Net(0, 0), "Loopback 1": Net(0, 0)}
    new = {"Wi-Fi": Net(1000, 50), "VPN": Net(950, 40), "Loopback 1": Net(9999, 9999), "Mới": Net(7777, 7)}
    assert system.busiest_rate(old, new, 2) == (500, 25)


def test_disk_activity_between_two_readings():
    second = 10**7
    assert system.disk_activity((0, 0, 0, 0), (4000, 1000, second * 3 // 2, 2 * second)) == (25, 2000, 500)
    assert system.disk_activity((0, 0, 0, 0), (0, 0, 3 * second, 2 * second))[0] == 0  # idle may slightly exceed the clock
    assert system.disk_activity((0, 0, 0, 0), (10**9, 0, 0, 1000)) == (0, 0, 0)


@pytest.mark.parametrize("counters", [None, (0, 0, 0, 0)])
def test_disk_panel_falls_back_to_capacity_without_counters(monkeypatch, counters):
    monkeypatch.setattr(system, "read_disk_counters", lambda: counters)
    stats = system.SystemSampler().sample()
    assert stats.disk_active == (None if counters is None else 0) and stats.disk_history == [0]
    disk = system.Disk("C:", 80, 10**11, 5 * 10**11)
    for portrait in (False, True):
        assert render.render(render.Snapshot(datetime(2026, 1, 1), stats, [disk]), portrait)


def test_process_list_contains_this_process():
    row = next(r for r in system.read_processes() if r[0] == os.getpid())
    assert row[2].lower().startswith("python") and row[4] > 1_000_000
    assert system.ProcessSampler().sample().ram


class FakePanel:
    port, frames, closed = "COM_TEST", 0, 0

    class info:
        model, version = "test", "3.1"

    def start_live(self):
        pass

    def show(self, img):
        FakePanel.frames += 1
        if FakePanel.frames == 2:
            raise serial.SerialException("rút cáp")

    def close(self, blank=False):
        FakePanel.closed += 1


def test_loop_reconnects_after_unplug_and_when_panel_is_missing():
    stop, attempts, states, frames = threading.Event(), [], [], []

    def open_panel():
        attempts.append(1)
        if len(attempts) == 2:
            raise app.PanelError("không thấy")
        if len(attempts) == 3:
            threading.Timer(0.15, stop.set).start()
        return FakePanel()

    app.run_loop(lambda: render.Snapshot(datetime.now()), stop, open_panel, retry=0.01, interval=0.05,
                 on_frame=frames.append, on_state=lambda ok, text, detail="": states.append(ok))
    assert len(attempts) == 3 and FakePanel.closed == 2 and FakePanel.frames >= 3
    assert states == [True, False, False, True]
    assert len(frames) == FakePanel.frames - 1  # a frame that failed to send must not reach the preview


def test_rotation_cycles_and_is_remembered():
    wide = render.render(render.Snapshot(datetime(2026, 1, 1)))
    for degrees in (0, 90, 180, 270, 0):
        assert settings.get_rotation() == degrees
        img = app.turn(wide, degrees)
        assert img.rotate(degrees, expand=True).tobytes() == wide.tobytes()
        app.main(["rotate"])
    app.main(["rotate", "270"])
    app.main(["flip"])
    assert settings.get_rotation() == 90
    (settings.DATA / "rotation").write_text("45")
    assert settings.get_rotation() == 0


def test_engine_can_restart_and_drops_the_frame_when_stopped(monkeypatch):
    class SteadyPanel(FakePanel):
        def show(self, img):
            pass

    real = app.run_loop
    monkeypatch.setattr(app, "Collector", lambda stop: type("C", (), {
        "snapshot": staticmethod(lambda: render.Snapshot(datetime.now()))}))
    monkeypatch.setattr(app, "run_loop", lambda snap, stop, **kw: real(snap, stop, SteadyPanel, interval=0.02, **kw))
    engine = app.Engine()
    for _ in range(2):
        engine.start()
        deadline = time.monotonic() + 5
        while engine.frame is None and time.monotonic() < deadline:
            time.sleep(0.01)
        assert engine.running and engine.connected and engine.frame.size == (1920, 462)
        engine.stop()
        assert not engine.running and engine.frame is None
    engine._thread.join(5)
    assert engine.finished and engine.frame is None


def test_brightness_darkens_the_picture_and_is_limited():
    img = render.render(render.Snapshot(datetime(2026, 1, 1)))
    assert settings.get_brightness() == 100 and app.dim(img, 100) is img
    half = app.dim(img, 50)
    assert half.size == img.size
    assert max(high for _, high in half.getextrema()) == 127  # white text (255) at half brightness
    for asked, kept in ((0, 10), (60, 60), (999, 100)):
        app.main(["brightness", str(asked)])
        assert settings.get_brightness() == kept


def test_loop_sends_and_previews_the_darkened_picture():
    sent, shown, stop = [], [], threading.Event()

    class Recorder(FakePanel):
        def show(self, img):
            sent.append(img)
            stop.set()

    settings.set_brightness(20)
    app.run_loop(lambda: render.Snapshot(datetime(2026, 1, 1)), stop, Recorder, on_frame=shown.append)
    assert max(high for _, high in sent[0].getextrema()) == 51
    assert shown[0].tobytes() == sent[0].tobytes()


def waiting(*keys):
    return [claude.Session(k, "p", claude.WAITING, 0, k) for k in keys]


def test_pager_manual_cli_and_automatic_turns():
    now = [0.0]
    pager = app.Pager(lambda: now[0])
    assert pager.update([]) == 0
    pager.turn(-1)
    assert pager.update([]) == 2 and settings.get_page() == 2  # wraps around and is remembered
    app.main(["page", "1"])
    assert pager.update([]) == 0
    settings.set_auto_page(10)
    seen = []
    for now[0] in range(1, 41):
        seen.append(pager.update([]))
    assert seen[8:11] == [0, 1, 1] and seen[19] == 2 and seen[29] == 0
    assert settings.get_page() == 0  # automatic changes do not alter the selected page


def test_pager_jumps_to_claude_for_new_waiting_sessions_only():
    pager = app.Pager()
    pager.go(2)
    assert pager.update(waiting("a")) == render.CLAUDE_PAGE
    assert pager.update([]) == 2  # back to the old page once nothing is waiting
    pager.update(waiting("a"))
    pager.turn(1)  # after leaving by choice, an old session does not pull it back
    assert pager.update(waiting("a")) == 2
    assert pager.update(waiting("a", "b")) == render.CLAUDE_PAGE
    settings.set_jump(False)
    assert pager.update(waiting("a", "b", "c")) == 2


def test_slide_moves_in_the_right_direction():
    from PIL import Image
    old, new = Image.new("RGB", (192, 46), "red"), Image.new("RGB", (192, 46), "blue")
    for direction, side in ((1, 191), (-1, 0)):
        frames = []
        assert app.slide(lambda img: (frames.append(img.copy()), time.sleep(0.01)), old, new, 0, direction, 0.15) == len(frames) > 3
        middle = frames[len(frames) // 3]
        assert middle.getpixel((side, 5)) == (0, 0, 255) and middle.getpixel((191 - side, 5)) == (255, 0, 0)


def test_every_icon_exists_in_the_font():
    if not render._HAS_ICONS:
        pytest.skip("Segoe Fluent Icons is not installed")
    missing = bytes(render.font(40, "icon").getmask("\uffff"))
    for name, (glyph, _) in render.ICONS.items():
        assert bytes(render.font(40, "icon").getmask(glyph)) != missing, name


def test_text_is_not_shifted_without_an_icon(monkeypatch):
    from PIL import Image, ImageDraw
    d = ImageDraw.Draw(Image.new("RGB", (50, 50)))
    assert render._icon(d, 0, 25, "không có", 26) == 0
    monkeypatch.setattr(render, "_HAS_ICONS", False)
    assert render._icon(d, 0, 25, "cpu", 26) == 0
    assert render.render(full_snapshot(), page=1).size == (1920, 462)
