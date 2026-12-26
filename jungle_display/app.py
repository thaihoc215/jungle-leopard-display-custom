"""Main loop and command line."""

from __future__ import annotations

import argparse
import logging
import sys
import threading
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler

import serial
from PIL import Image

from . import claude, codex, host, lang, settings, system
from .panel import Panel, PanelError
from .render import CLAUDE_PAGE, PAGES, Snapshot, render

log = logging.getLogger("jungle_display")

RETRY_SECONDS = 3.0
SLIDE_SECONDS = 0.35


class Background:
    """Calls a function periodically on its own thread and keeps the latest result, so
    that slow work (scanning processes, network calls) never stalls the display."""

    def __init__(self, func, interval: float, initial, stop: threading.Event):
        self.value = initial
        self._func, self._interval, self._stop = func, interval, stop
        self._failed = False
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        while True:
            try:
                self.value = self._func()
                self._failed = False
            except Exception:
                if not self._failed:  # log only the first of a run of errors
                    log.exception("could not collect data")
                self._failed = True
            if self._stop.wait(self._interval):
                return


class Collector:
    def __init__(self, stop: threading.Event):
        self._system = system.SystemSampler()
        self._disks = Background(system.list_disks, 30, [], stop)
        self._top = Background(system.ProcessSampler().sample, 3, system.TopProcesses(), stop)
        self._sessions = Background(claude.all_sessions, 2, [], stop)
        self._limits = Background(claude.AccountsPoller().poll, 5, [], stop)
        self._gpt = Background(codex.CodexPoller().poll, 5, [], stop)

        self._stats = self._system.sample()
        self._sampled_at = time.monotonic()

    def snapshot(self) -> Snapshot:
        # Changing page redraws at once; measuring CPU and network over too short a span is noisy
        if time.monotonic() - self._sampled_at > 0.5:
            self._stats, self._sampled_at = self._system.sample(), time.monotonic()
        return Snapshot(datetime.now(), self._stats, self._disks.value,
                        self._top.value, self._sessions.value, [*self._limits.value, *self._gpt.value])


def turn(img: Image.Image, rotation: int) -> Image.Image:
    """Rotate the image clockwise (Pillow rotates counterclockwise)."""
    if not rotation:
        return img
    return img.transpose({90: Image.Transpose.ROTATE_270,
                          180: Image.Transpose.ROTATE_180,
                          270: Image.Transpose.ROTATE_90}[rotation])


def dim(img: Image.Image, percent: int) -> Image.Image:
    """Dim the image itself, because the 9.16" panel ignores the 0x03 brightness command."""
    if percent >= 100:
        return img
    return img.point([value * percent // 100 for value in range(256)] * 3)


class Pager:
    """Decides which page is showing: picked by the user, changed on a timer, or a
    temporary jump to the Claude page when a new session is waiting."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._saved = settings.get_page()       # value last seen in the settings file
        self._page = self._saved % len(PAGES)
        self._changed = clock()
        self._waiting: set[str] = set()
        self._jumped = False

    @property
    def shown(self) -> int:
        return CLAUDE_PAGE if self._jumped else self._page

    def go(self, page: int) -> None:
        self._page = self._saved = page % len(PAGES)
        self._changed, self._jumped = self._clock(), False
        settings.set_page(self._page)

    def turn(self, step: int) -> None:
        self.go(self.shown + step)

    def update(self, sessions: list[claude.Session]) -> int:
        """Call before every frame; returns the page to draw."""
        saved = settings.get_page()
        if saved != self._saved:  # just changed from the command line
            self.go(saved)
        waiting = {s.key for s in sessions if s.state == claude.WAITING} if settings.get_jump() else set()
        if waiting - self._waiting:
            self._jumped = True
        elif self._jumped and not waiting:
            self._jumped, self._changed = False, self._clock()
        self._waiting = waiting
        seconds = settings.get_auto_page()
        if seconds and not self._jumped and self._clock() - self._changed >= seconds:
            self._page = (self._page + 1) % len(PAGES)
            self._changed = self._clock()
        return self.shown


def slide(show, old: Image.Image, new: Image.Image, rotation: int, direction: int,
          duration: float = SLIDE_SECONDS) -> int:
    """Slide sideways from the old image to the new one. Frame count depends on the PC and USB port."""
    width, frames, start = old.width, 0, time.monotonic()
    canvas = Image.new("RGB", old.size)
    while (progress := (time.monotonic() - start + 0.02) / duration) < 1:
        offset = round(width * (1 - (1 - progress) ** 3)) * direction
        canvas.paste(old, (-offset, 0))
        canvas.paste(new, (width * direction - offset, 0))
        show(turn(canvas, rotation))
        frames += 1
    return frames


def run_loop(snapshot, stop: threading.Event, open_panel=Panel, retry: float = RETRY_SECONDS,
             interval: float = 1.0, on_frame=lambda img: None, on_state=lambda connected, text, detail="": None,
             pager: Pager | None = None, wake: threading.Event | None = None) -> None:
    """Draw one frame per second; when the connection drops, retry until it works.

    `on_frame` receives the frame just sent, before rotation. `on_state` reports
    whether the panel is connected, with a short description. Set `wake` to redraw
    at once instead of waiting for the next second.
    """
    pager, wake = pager or Pager(), wake or threading.Event()
    last_error = ""
    while not stop.is_set():
        panel = None
        try:
            panel = open_panel()
            panel.start_live()
            log.info("connected to %s: %s, firmware %s", panel.port, panel.info.model, panel.info.version)
            last_error = ""
            on_state(True, "Đang hiển thị trên", panel.port)
            last, last_page = None, 0
            while not stop.is_set():
                wake.clear()
                lang.load()
                snap = snapshot()
                page, rotation = pager.update(snap.sessions), settings.get_rotation()
                img = dim(render(snap, rotation in (90, 270), page), settings.get_brightness())
                if last and page != last_page and last.size == img.size:
                    slide(panel.show, last, img, rotation, 1 if (page - last_page) % len(PAGES) == 1 else -1)
                panel.show(turn(img, rotation))
                last, last_page = img, page
                on_frame(img)
                wake.wait(interval - time.time() % interval)
        except (PanelError, serial.SerialException, OSError) as exc:
            if str(exc) != last_error:
                last_error = str(exc)
                log.warning("panel not ready, will retry: %s", last_error)
            # Windows, then macOS
            busy = any(sign in last_error for sign in ("PermissionError", "Resource busy", "exclusively lock"))
            on_state(False, "Cổng đang bị phần mềm khác dùng" if busy else "Chưa thấy màn hình, hãy kiểm tra cáp USB")
            stop.wait(retry)
        finally:
            if panel:
                panel.close(blank=True)


class Engine:
    """The display loop on its own thread; the window can start and stop it."""

    def __init__(self):
        self.frame: Image.Image | None = None  # frame just sent to the panel
        self.connected = False
        self.text, self.detail = "Đang dừng", ""  # source text, see `status`
        self.pager = Pager()
        self._wake = threading.Event()
        self._stop: threading.Event | None = None
        self._thread: threading.Thread | None = None

    @property
    def status(self) -> str:
        """Status sentence in the selected language."""
        return f"{lang.t(self.text)} {self.detail}".rstrip()

    @property
    def running(self) -> bool:
        """The user wants it running (even while still waiting for the panel)."""
        return self._stop is not None and not self._stop.is_set()

    @property
    def finished(self) -> bool:
        return self._thread is None or not self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop = threading.Event()
        self.text, self.detail = "Đang kết nối…", ""
        self._thread = threading.Thread(target=self._run, args=(self._stop, self._thread), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._stop:
            self._stop.set()
            self._wake.set()
        self.frame, self.connected, self.text, self.detail = None, False, "Đang dừng", ""

    def turn_page(self, step: int) -> None:
        self.pager.turn(step)
        self._wake.set()

    def redraw(self) -> None:
        """Redraw at once after a setting changes."""
        self._wake.set()

    def _run(self, stop: threading.Event, previous: threading.Thread | None) -> None:
        if previous:
            previous.join()  # the previous run must release the COM port first

        def on_frame(img: Image.Image) -> None:
            if not stop.is_set():
                self.frame = img

        def on_state(connected: bool, text: str, detail: str = "") -> None:
            if not stop.is_set():
                self.connected, self.text, self.detail = connected, text, detail
                if not connected:
                    self.frame = None

        try:
            run_loop(Collector(stop).snapshot, stop, on_frame=on_frame, on_state=on_state,
                     pager=self.pager, wake=self._wake)
        except Exception:
            log.exception("stopped because of an error")
            if not stop.is_set():
                self.stop()
                self.text = "Đã dừng vì lỗi, xem data/app.log"


def stop_file():
    """`stop.cmd` creates this file to tell the running app to quit."""
    return settings.DATA / "stop"


def show_file():
    """Opening the app a second time creates this file, so the running copy shows its window."""
    return settings.DATA / "show"


def _setup_logging() -> None:
    settings.DATA.mkdir(exist_ok=True)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(settings.DATA / "app.log", maxBytes=500_000, backupCount=1, encoding="utf-8")]
    if sys.stderr:  # pythonw has no console
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(message)s")


def cmd_run(args) -> int:
    _setup_logging()
    lock = host.acquire_lock(settings.DATA / "app.lock")
    if not lock:
        log.error("the app is already running")
        return 1
    stop_file().unlink(missing_ok=True)
    stop = threading.Event()

    def watch() -> None:
        started = time.monotonic()
        while not stop.wait(0.5):
            if stop_file().exists() or (args.seconds and time.monotonic() - started >= args.seconds):
                stop.set()

    threading.Thread(target=watch, daemon=True).start()
    try:
        run_loop(Collector(stop).snapshot, stop)
    except KeyboardInterrupt:
        stop.set()
    except Exception:
        log.exception("the app stopped because of an error")
        return 1
    finally:
        stop_file().unlink(missing_ok=True)
    log.info("stopped")
    return 0


def cmd_stop(args) -> int:
    settings.DATA.mkdir(exist_ok=True)
    stop_file().touch()
    deadline = time.monotonic() + 10
    while stop_file().exists() and time.monotonic() < deadline:
        time.sleep(0.2)
    if stop_file().exists():
        stop_file().unlink(missing_ok=True)
        print("The app is not running.")
        return 1
    print("Stopped.")
    return 0


def cmd_rotate(args) -> int:
    settings.set_rotation(settings.get_rotation() + 90 if args.degrees is None else args.degrees)
    print(f"Layout: {lang.ENGLISH[settings.ORIENTATIONS[settings.get_rotation()]]}.")
    return 0


def cmd_flip(args) -> int:
    args.degrees = settings.get_rotation() + 180
    return cmd_rotate(args)


def cmd_page(args) -> int:
    settings.set_page(args.number - 1)
    name = PAGES[args.number - 1]
    print(f"Page {args.number}: {lang.ENGLISH.get(name, name)}.")
    return 0


def cmd_gui(args) -> int:
    from .gui import run_gui  # load Tk only when needed
    _setup_logging()
    return run_gui(hidden=args.hidden)


def cmd_autostart(args) -> int:
    host.set_autostart(args.state == "on")
    print("Start at sign-in:", "on" if host.get_autostart() else "off")
    return 0


def cmd_info(args) -> int:
    with Panel() as panel:
        i = panel.info
        print(f"{panel.port}: {i.model}, {i.width}x{i.height}, firmware {i.version}")
    return 0


def cmd_language(args) -> int:
    settings.set_language(args.code)
    print(f"Language: {lang.LANGUAGES[args.code]}.")
    return 0


def cmd_brightness(args) -> int:
    settings.set_brightness(args.level)
    print(f"Brightness: {settings.get_brightness()}%.")
    return 0


def cmd_preview(args) -> int:
    stop = threading.Event()
    collector = Collector(stop)
    for _ in range(args.warmup):  # enough samples for the charts and top CPU
        collector.snapshot()
        time.sleep(1)
    render(collector.snapshot(), settings.get_rotation() in (90, 270), settings.get_page()).save(args.output)
    stop.set()
    print(args.output)
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream:
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="jungle_display", description="Dashboard for the Jungle Leopard display")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("gui", help="open the control window")
    p.add_argument("--hidden", action="store_true", help="start in the notification area")
    p.set_defaults(func=cmd_gui)
    p = sub.add_parser("run", help="run the dashboard without a window")
    p.add_argument("--seconds", type=float, default=0, help="stop after this many seconds")
    p.set_defaults(func=cmd_run)
    sub.add_parser("stop", help="stop the running app").set_defaults(func=cmd_stop)
    sub.add_parser("flip", help="flip the picture 180 degrees; run again to undo").set_defaults(func=cmd_flip)
    p = sub.add_parser("rotate", help="rotate the picture; without a value, turn 90 degrees further")
    p.add_argument("degrees", type=int, nargs="?", choices=(0, 90, 180, 270))
    p.set_defaults(func=cmd_rotate)
    p = sub.add_parser("page", help="select the page: 1 overview, 2 Claude Code, 3 computer")
    p.add_argument("number", type=int, choices=range(1, len(PAGES) + 1))
    p.set_defaults(func=cmd_page)
    p = sub.add_parser("autostart", help="turn starting at sign-in on or off")
    p.add_argument("state", choices=("on", "off"))
    p.set_defaults(func=cmd_autostart)
    sub.add_parser("info", help="show panel information").set_defaults(func=cmd_info)
    p = sub.add_parser("language", help="language of the panel and the window")
    p.add_argument("code", choices=tuple(lang.LANGUAGES))
    p.set_defaults(func=cmd_language)
    p = sub.add_parser("brightness", help="set the brightness, 10-100")
    p.add_argument("level", type=int)
    p.set_defaults(func=cmd_brightness)
    p = sub.add_parser("preview", help="save one frame as a PNG file; no panel needed")
    p.add_argument("-o", "--output", default="preview.png")
    p.add_argument("--warmup", type=int, default=5)
    p.set_defaults(func=cmd_preview)
    args = parser.parse_args(argv)
    lang.load()
    try:
        return args.func(args)
    except (PanelError, serial.SerialException, NotImplementedError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
