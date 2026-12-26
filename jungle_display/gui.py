"""Control window and notification area icon."""

from __future__ import annotations

import logging
import queue
import time
import tkinter as tk
from tkinter import messagebox, ttk

import pystray
from PIL import Image, ImageDraw

from . import app, host, lang, settings
from .lang import t
from .render import BACKGROUND, CARD, CYAN, DIM, GREEN, ORANGE, PAGES, TEXT, YELLOW, fmt_duration, font

log = logging.getLogger("jungle_display")

TITLE = "Jungle Display"
POLL_MS = 250
TRACK = "#3d2c6e"   # background of buttons and combo boxes
AUTO_PAGE = (0, 10, 30, 60)  # seconds
WIDE = (960, 231)   # preview size in landscape, before Windows display scaling
TALL = (154, 640)   # and in portrait


def auto_page_text(seconds: int) -> str:
    if not seconds:
        return t("Tắt")
    return fmt_duration(seconds)


def icon_image(size: int = 64) -> Image.Image:
    """App icon: a landscape screen with three data bars."""
    img = Image.new("RGBA", (256, 256))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((8, 48, 248, 208), 36, fill=CARD, outline=CYAN, width=14)
    for x, top, color in ((56, 130, CYAN), (112, 92, YELLOW), (168, 112, GREEN)):
        d.rounded_rectangle((x, top, x + 34, 176), 8, fill=color)
    return img.resize((size, size), Image.Resampling.LANCZOS)


def preview_image(frame: Image.Image | None, size: tuple[int, int], message: str) -> Image.Image:
    """The frame scaled down, or a message when there is no frame yet."""
    if frame is not None:
        return frame.resize(size, Image.Resampling.BOX if min(size) < 200 else Image.Resampling.HAMMING)
    img = Image.new("RGB", size, CARD)
    face = font(max(12, min(size[0] // 12, size[1] // 9)))
    text = message.replace(", ", ",\n") if size[0] < size[1] else message
    ImageDraw.Draw(img).multiline_text((size[0] / 2, size[1] / 2), text, font=face, fill=DIM,
                                       anchor="mm", align="center")
    return img


class Window:
    def __init__(self, root: tk.Tk, engine: app.Engine):
        self.root, self.engine = root, engine
        self.scale = host.window_scale(root)
        self.visible = False
        self._events: queue.SimpleQueue = queue.SimpleQueue()  # commands from the tray icon's thread
        self._shown: tuple | None = None
        self._photo: tk.PhotoImage | None = None
        self._quitting = False
        self.hotkeys_ok = True
        self._style()
        self._build()
        self.tray = pystray.Icon("JungleDisplay", icon_image(), TITLE, pystray.Menu(
            pystray.MenuItem(lambda _: t("Mở cửa sổ"), self._later(self.show), default=True),
            pystray.MenuItem(lambda _: t("Dừng") if engine.running else t("Chạy"), self._later(self.toggle)),
            pystray.MenuItem(lambda _: t("Trang sau"), self._later(lambda: self.turn_page(1))),
            pystray.MenuItem(lambda _: t("Trang trước"), self._later(lambda: self.turn_page(-1))),
            pystray.MenuItem(lambda _: t("Xoay 90°"), self._later(self.rotate)),
            pystray.MenuItem(lambda _: t("Lật 180°"), self._later(self.flip)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(lambda _: t("Thoát hẳn"), self._later(self.quit)),
        ))

    # -- building the window ----------------------------------------------

    def _style(self) -> None:
        """The part that only has to run once."""
        root, px = self.root, lambda n: round(n * self.scale)
        root.withdraw()
        root.title(TITLE)
        root.configure(bg=BACKGROUND)
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.hide)
        self._icon = host.window_image(icon_image(), root)
        root.iconphoto(True, self._icon)

        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", background=BACKGROUND, foreground=TEXT, font=host.WINDOW_FONTS["normal"])
        style.configure("Dim.TLabel", foreground=DIM)
        style.configure("TButton", background=TRACK, bordercolor=TRACK, lightcolor=TRACK, darkcolor=TRACK,
                        focuscolor=DIM, padding=(px(14), px(7)))
        style.map("TButton", background=[("active", "#54409a")])
        style.configure("Main.TButton", background=CYAN, foreground=BACKGROUND, bordercolor=CYAN,
                        lightcolor=CYAN, darkcolor=CYAN, font=host.WINDOW_FONTS["strong"])
        style.map("Main.TButton", background=[("active", "#8ff0f8")])
        style.configure("TCheckbutton", indicatorsize=px(14), indicatormargin=(0, 0, px(8), 0))
        style.map("TCheckbutton", background=[("active", BACKGROUND)])

        style.configure("TCombobox", fieldbackground=TRACK, background=TRACK, bordercolor=TRACK, arrowcolor=TEXT,
                        lightcolor=TRACK, darkcolor=TRACK, padding=px(4))
        style.map("TCombobox", fieldbackground=[("readonly", TRACK)], foreground=[("readonly", TEXT)],
                  selectbackground=[("readonly", TRACK)], selectforeground=[("readonly", TEXT)])
        for option, value in (("background", CARD), ("foreground", TEXT), ("selectBackground", TRACK),
                              ("selectForeground", TEXT)):
            root.option_add(f"*TCombobox*Listbox.{option}", value)
        style.configure("Horizontal.TScale", background=DIM, troughcolor=TRACK, bordercolor=TRACK,
                        lightcolor=DIM, darkcolor=DIM)

    def _build(self) -> None:
        """Create everything that has text; called again when the language changes."""
        root, px = self.root, lambda n: round(n * self.scale)
        self.status = ttk.Label(root, font=host.WINDOW_FONTS["status"])
        self.preview = tk.Label(root, bd=0, bg=BACKGROUND)
        self.controls = ttk.Frame(root)
        self.language = ttk.Combobox(root, values=list(lang.LANGUAGES.values()), width=10, state="readonly")
        self.language.set(lang.LANGUAGES[settings.get_language()])
        self.language.bind("<<ComboboxSelected>>", lambda _: self.save_language())

        buttons = ttk.Frame(self.controls)
        self.toggle_button = ttk.Button(buttons, style="Main.TButton", width=8, command=self.toggle)
        self.rotate_button = ttk.Button(buttons, text=t("Xoay 90°"), command=self.rotate)
        self.flip_button = ttk.Button(buttons, text=t("Lật 180°"), command=self.flip)
        for button in (self.toggle_button, self.rotate_button, self.flip_button):
            button.pack(side="left", padx=(0, px(8)))
        self.orientation = ttk.Label(self.controls, style="Dim.TLabel")

        light = ttk.Frame(self.controls)
        ttk.Label(light, text=t("Độ sáng")).pack(side="left", padx=(0, px(10)))
        self.brightness = tk.DoubleVar(root, value=settings.get_brightness())
        self.slider = ttk.Scale(light, from_=10, to=100, length=px(180), variable=self.brightness,
                                command=self.save_brightness)
        self.slider.pack(side="left")
        self.brightness_text = ttk.Label(light, width=5, style="Dim.TLabel",
                                         text=f"{settings.get_brightness()}%")
        self.brightness_text.pack(side="left", padx=(px(10), 0))

        pages = ttk.Frame(self.controls)
        self.back_button = ttk.Button(pages, text="◀", width=3, command=lambda: self.turn_page(-1))
        self.page = ttk.Label(pages, width=23, anchor="center")
        self.next_button = ttk.Button(pages, text="▶", width=3, command=lambda: self.turn_page(1))
        for part in (self.back_button, self.page, self.next_button):
            part.pack(side="left")
        auto = ttk.Frame(self.controls)
        ttk.Label(auto, text=t("Tự chuyển trang")).pack(side="left", padx=(0, px(10)))
        self.auto_page = ttk.Combobox(auto, values=[auto_page_text(s) for s in AUTO_PAGE], width=8, state="readonly")
        self.auto_page.set(auto_page_text(settings.get_auto_page()))
        self.auto_page.pack(side="left")
        self.auto_page.bind("<<ComboboxSelected>>", lambda _: self.save_auto_page())
        self.jump = tk.BooleanVar(root, value=settings.get_jump())
        self.jump_box = ttk.Checkbutton(self.controls, text=t("Tự mở trang Claude khi có phiên chờ"),
                                        variable=self.jump, command=lambda: settings.set_jump(self.jump.get()))

        self.autostart = tk.BooleanVar(root, value=host.get_autostart())
        self.autostart_box = ttk.Checkbutton(self.controls, text=t(host.AUTOSTART_TEXT),
                                             variable=self.autostart, command=self.save_autostart)
        self.hint = ttk.Label(self.controls, style="Dim.TLabel", text=(
            t(host.HOTKEY_TEXT) if self.hotkeys_ok
            else t("Phím tắt đổi trang đang bị phần mềm khác dùng.")))
        self.quit_button = ttk.Button(self.controls, text=t("Thoát hẳn"), command=self.quit)
        self._parts = (buttons, self.orientation, light, pages, auto, self.jump_box, self.autostart_box, self.hint, self.quit_button)
        self._arrange(settings.get_rotation() in (90, 270))

    def _arrange(self, portrait: bool) -> None:
        """Landscape: controls below the preview. Portrait: controls on the right, so the window is not too tall."""
        px = lambda n: round(n * self.scale)
        self.portrait = portrait
        size = TALL if portrait else WIDE
        fit = min(self.scale, (self.root.winfo_screenheight() - px(140)) / size[1],
                  (self.root.winfo_screenwidth() - px(60)) / size[0])
        self.preview_size = (round(size[0] * fit), round(size[1] * fit))
        buttons, orientation, light, pages, auto, jump, autostart, hint, quit_button = self._parts
        for part in self._parts:
            part.grid_forget()
        gap = {"sticky": "w", "pady": px(7)}
        self.status.grid(row=0, column=0, columnspan=2, sticky="w", padx=px(18), pady=(px(14), px(10)))
        self.language.grid(row=0, column=0, columnspan=2, sticky="e", padx=px(18))
        self.preview.grid(row=1, column=0, padx=px(18))
        if portrait:
            self.controls.grid(row=1, column=1, sticky="n", padx=(px(6), px(18)), pady=0)
            self.controls.columnconfigure(1, weight=0)
            for row, part in enumerate(self._parts):
                part.grid(row=row, column=0, **gap)
        else:
            self.controls.grid(row=2, column=0, sticky="ew", padx=px(18), pady=(px(10), px(14)))
            self.controls.columnconfigure(1, weight=1)
            buttons.grid(row=0, column=0, **gap)
            orientation.grid(row=0, column=1, padx=px(8), **gap)
            pages.grid(row=1, column=0, **gap)
            jump.grid(row=1, column=1, padx=px(8), **gap)
            auto.grid(row=1, column=2, sticky="e")
            autostart.grid(row=2, column=0, **gap)
            hint.grid(row=2, column=1, padx=px(8), **gap)
            light.grid(row=0, column=2, sticky="e")
            quit_button.grid(row=2, column=2, sticky="e")
        self.root.rowconfigure(1, minsize=self.preview_size[1])
        self._shown = None

    # -- commands -----------------------------------------------------------

    def _later(self, action):
        """The tray icon runs on another thread, and Tk may only be called from the main one."""
        return lambda *_: self._events.put(action)

    def show(self) -> None:
        self.visible = True
        self.autostart.set(host.get_autostart())
        self.refresh()
        host.window_visible(True)
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def hide(self) -> None:
        """Hide the window and drop the preview image; the app keeps sending frames to the panel."""
        self.visible = False
        self.root.withdraw()
        self.preview.configure(image="")
        self._photo = self._shown = None
        host.window_visible(False)

    def toggle(self) -> None:
        if self.engine.running:
            self.engine.stop()
        else:
            self.engine.start()
        self.tray.update_menu()
        self.refresh()

    def turn_page(self, step: int) -> None:
        self.engine.turn_page(step)
        self.refresh()

    def save_auto_page(self) -> None:
        settings.set_auto_page(AUTO_PAGE[self.auto_page.current()])
        self.auto_page.selection_clear()

    def save_language(self) -> None:
        settings.set_language(tuple(lang.LANGUAGES)[self.language.current()])
        self.reload_texts()

    def show_hotkey_conflict(self) -> None:
        self.hotkeys_ok = False
        self.reload_texts()

    def reload_texts(self) -> None:
        """Rebuild the window and menu in the selected language."""
        lang.load()
        for part in (self.status, self.language, self.preview, self.controls):
            part.destroy()
        self._photo = None
        self._build()
        self.tray.update_menu()
        self.engine.redraw()
        self.refresh()

    def rotate(self) -> None:
        settings.set_rotation(settings.get_rotation() + 90)
        self.engine.redraw()
        self.refresh()

    def flip(self) -> None:
        settings.set_rotation(settings.get_rotation() + 180)
        self.engine.redraw()
        self.refresh()

    def save_brightness(self, _value: str = "") -> None:
        """Called continuously while dragging, so write only when the number really changes."""
        level = round(self.brightness.get())
        if level != settings.get_brightness():
            settings.set_brightness(level)
        self.brightness_text.configure(text=f"{level}%")

    def save_autostart(self) -> None:
        wanted = self.autostart.get()
        try:
            host.set_autostart(wanted)
        except OSError as exc:
            log.warning("could not change autostart: %s", exc)
        actual = host.get_autostart()
        self.autostart.set(actual)
        if actual != wanted:
            messagebox.showerror(TITLE, t(host.AUTOSTART_ERROR), parent=self.root)

    def quit(self) -> None:
        """Clear the panel, then exit."""
        if self._quitting:
            return
        self._quitting = True
        self.hide()
        self.engine.stop()
        deadline = time.monotonic() + 10

        def finish() -> None:
            if self.engine.finished or time.monotonic() > deadline:
                host.stop_tray(self.tray)
                self.root.destroy()
            else:
                self.root.after(50, finish)

        finish()

    # -- periodic updates ---------------------------------------------------

    def refresh(self) -> None:
        """Redraw the status and preview if anything changed. Does nothing while the window is hidden."""
        if not self.visible:
            return
        engine, rotation = self.engine, settings.get_rotation()
        portrait = rotation in (90, 270)
        if portrait != self.portrait:
            self._arrange(portrait)
        frame = engine.frame
        if frame is not None and (frame.height > frame.width) != portrait:
            return  # old frame still has the previous orientation; a new one arrives within a second
        page = engine.pager.shown
        now = (engine.running, engine.status, rotation, page, id(frame) if frame else None)
        if now == self._shown:
            return
        self._shown = now
        color = GREEN if engine.connected else ORANGE if engine.running else DIM
        self.status.configure(text=f"●  {engine.status}", foreground=color)
        self.toggle_button.configure(text=t("Dừng") if engine.running else t("Chạy"))
        self.page.configure(text=f"{page + 1}/{len(PAGES)}  {t(PAGES[page])}")
        self.orientation.configure(text=t("Hướng: {}").format(t(settings.ORIENTATIONS[rotation])))
        self._photo = host.window_image(preview_image(frame, self.preview_size, engine.status), self.root)
        self.preview.configure(image=self._photo)

    def poll(self) -> None:
        while not self._events.empty():
            self._events.get()()
        if self._quitting:
            return
        if app.stop_file().exists():
            self.quit()
            return
        if app.show_file().exists():
            app.show_file().unlink(missing_ok=True)
            self.show()
        self.refresh()
        self.root.after(POLL_MS, self.poll)


def run_gui(hidden: bool = False) -> int:
    host.prepare_window()
    lock = host.acquire_lock(settings.DATA / "app.lock")
    if not lock:
        return 0 if hidden else _show_running_copy()
    app.stop_file().unlink(missing_ok=True)
    app.show_file().unlink(missing_ok=True)
    root = tk.Tk()
    root.report_callback_exception = lambda *exc: log.error("window error", exc_info=exc)
    engine = app.Engine()
    window = Window(root, engine)
    host.start_tray(window.tray)
    host.connect_window(root, window.show, window.quit)
    if host.listen_hotkeys({host.PAGE_DOWN: lambda: engine.turn_page(1),
                            host.PAGE_UP: lambda: engine.turn_page(-1)}):
        log.warning("the page shortcuts are in use by another app")
        window.show_hotkey_conflict()
    engine.start()
    if hidden:
        host.window_visible(False)
    else:
        window.show()
    window.poll()
    root.mainloop()
    app.stop_file().unlink(missing_ok=True)
    log.info("exited")
    lock.close()
    return 0


def _show_running_copy() -> int:
    """The app is already open: ask that copy to show its window instead of starting another."""
    app.show_file().touch()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        time.sleep(0.1)
        if not app.show_file().exists():
            return 0
    app.show_file().unlink(missing_ok=True)
    root = tk.Tk()
    root.withdraw()
    messagebox.showinfo(TITLE, t(host.NO_WINDOW_TEXT))
    root.destroy()
    return 1
