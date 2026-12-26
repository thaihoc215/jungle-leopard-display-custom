"""Draws the dashboard, landscape 1920x462 or portrait 462x1920. Only takes data and
returns an image; reads nothing from the machine."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .claude import PERSONAL, WAITING, WORK, WORKING, Limit, Limits, Session
from .codex import LABEL as GPT
from .lang import is_english, t
from .system import Disk, SystemStats, TopProcesses

WIDTH, HEIGHT = 1920, 462
MARGIN = GAP = 10
NARROW = 310          # width of the two left columns (CPU, disk, RAM, top) in landscape
COLUMN = 345          # clock and network column; Claude Code gets the rest
HALF = (HEIGHT - 2 * MARGIN - GAP) // 2
PAD = 20
MAX_SESSIONS = 6
MAX_ACCOUNTS = 3
PAGES = ("Tổng quan", "Claude Code", "Máy tính")
CLAUDE_PAGE = 1
LIMIT_ROW = 58         # height of one limit when stacked vertically
SESSION_ROW = 64       # height of one two-line session when stacked vertically

BACKGROUND = "#0d0820"
TRACK = "#4d4b6e"       # bar grooves and divider lines, visible on every panel color
# One background color per kind of panel, the same on every page; neighbors always differ
CARD = "#231548"        # Claude Code
CARD_CPU = "#14335c"
CARD_RAM = "#4a1d4f"
CARD_DISK = "#4a3115"
CARD_TOP = "#0f3f47"
CARD_CLOCK = "#2c3242"
CARD_NETWORK = "#123f2c"
CARD_CORES = "#2f2c78"
CARD_TOP_RAM = "#501f2b"
CARD_PERSONAL = "#1b3566"
CARD_WORK = "#501f45"
CARD_GPT = "#134035"
TEXT = "#ffffff"
DIM = "#b3a5dc"
CYAN = "#4fe3f0"
YELLOW = "#f7e35a"
GREEN = "#5df2a0"
ORANGE = "#ffb04d"
RED = "#ff6b6b"
BLUE = "#8fb8ff"        # personal account
PINK = "#ff9ed8"        # work account
MINT = "#8ff0c8"        # GPT

_FONT_DIR = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
_FONT_FILES = {"regular": "segoeui.ttf", "semibold": "seguisb.ttf", "bold": "segoeuib.ttf",
               "icon": "SegoeIcons.ttf"}
# The icons come with the Segoe Fluent Icons font in Windows 11. Windows 10 only has the
# older font, which lacks some of them, so there the dashboard shows text only.
_HAS_ICONS = (_FONT_DIR / _FONT_FILES["icon"]).exists()
LAVENDER = "#c7b3ff"
ICONS = {
    "cpu": ("\ueea1", CYAN), "cores": ("\ue950", CYAN), "ram": ("\ueea0", PINK), "disk": ("\ue967", YELLOW),
    "network": ("\ue774", GREEN), "top_cpu": ("\ue9d9", CYAN), "top_ram": ("\ue81e", PINK),
    "date": ("\ue787", LAVENDER), "claude": ("\ue756", LAVENDER), "limits": ("\uec4a", LAVENDER),
    PERSONAL: ("\ue77b", BLUE), WORK: ("\ue821", PINK), GPT: ("\ue8bd", MINT),
    "5 GIỜ": ("\ue823", DIM), "TUẦN": ("\ue787", DIM),
}
_WEEKDAYS = ("Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


@dataclass
class Snapshot:
    """Everything needed for one frame."""

    now: datetime
    system: SystemStats = field(default_factory=SystemStats)
    disks: list[Disk] = field(default_factory=list)
    top: TopProcesses = field(default_factory=TopProcesses)
    sessions: list[Session] = field(default_factory=list)
    limits: list[Limits] = field(default_factory=list)  # one entry per account


@lru_cache
def font(size: int, weight: str = "regular") -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(_FONT_DIR / _FONT_FILES[weight], size)


def level_color(percent: float, normal: str = CYAN) -> str:
    return RED if percent >= 90 else ORANGE if percent >= 75 else normal


def fmt_gb(size: float) -> str:
    gb = size / 1024**3
    return f"{gb:.1f} GB" if gb < 100 else f"{gb:.0f} GB"


def fmt_rate(rate: float) -> str:
    for unit, factor in (("GB/s", 1024**3), ("MB/s", 1024**2)):
        if rate >= factor:
            return f"{rate / factor:.1f} {unit}"
    return f"{rate / 1024:.1f} KB/s"


def fmt_disk_rate(rate: float) -> str:
    """Always in MB/s like Task Manager, so the text keeps nearly the same width."""
    mb = rate / 1024**2
    return f"{mb:.1f} MB/s" if mb < 99.95 else f"{mb:.0f} MB/s"


def fmt_duration(seconds: float) -> str:
    """Short form: 16s, 16m, 16h, 16h05, 2d 4h (Vietnamese: 2n 4h)."""
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h{minutes:02d}" if minutes else f"{hours}h"
    days, hours = divmod(hours, 24)
    return t("{}n").format(days) + (f" {hours}h" if hours else "")


def fit(text: str, face: ImageFont.FreeTypeFont, width: float) -> str:
    """Trim the text and add an ellipsis so it fits the width."""
    if face.getlength(text) <= width:
        return text
    while text and face.getlength(text + "…") > width:
        text = text[:-1]
    return text.rstrip() + "…"


def _icon(d, x, y, name: str, size: int, color: str = "") -> int:
    """Draw an icon with its left edge at x, centered on y; returns the space it takes, 0 if there is none."""
    if not _HAS_ICONS or name not in ICONS:
        return 0
    glyph, own_color = ICONS[name]
    d.text((x, y), glyph, font=font(size, "icon"), fill=color or own_color, anchor="lm")
    return size + round(size * 0.35)


def _card(d: ImageDraw.ImageDraw, x: int, y: int, w: int, h: int, title: str = "",
          fill: str = CARD, icon: str = "") -> None:
    d.rounded_rectangle((x, y, x + w - 1, y + h - 1), 16, fill=fill)
    if title:
        x += _icon(d, x + PAD, y + 31, icon, 26)
        d.text((x + PAD, y + 30), title, font=font(24, "semibold"), fill=DIM, anchor="lm")


def _bar(d: ImageDraw.ImageDraw, x: int, y: int, w: int, h: int, percent: float, color: str) -> None:
    d.rounded_rectangle((x, y, x + w, y + h), h // 2, fill=TRACK)
    filled = w * min(100.0, max(0.0, percent)) / 100
    if filled > 0:
        d.rounded_rectangle((x, y, x + max(h, filled), y + h), h // 2, fill=color)


def _spark(d: ImageDraw.ImageDraw, box: tuple[int, int, int, int], values: list[float],
           top: float, color: str, slots: int = 60) -> None:
    """Small chart with the newest value at the right edge."""
    x0, y0, x1, y1 = box
    d.line((x0, y1, x1, y1), fill=TRACK, width=2)
    if len(values) < 2 or top <= 0:
        return
    step = (x1 - x0) / (slots - 1)
    first = x1 - step * (len(values) - 1)
    d.line([(first + i * step, y1 - min(1.0, v / top) * (y1 - y0)) for i, v in enumerate(values)],
           fill=color, width=4, joint="curve")


def _metric(d, x, y, w, h, title, fill, percent, note, history) -> None:
    _card(d, x, y, w, h, title, fill, title.lower())
    color = level_color(percent)
    d.text((x + w - PAD, y + 30), note, font=font(24, "semibold"), fill=TEXT, anchor="rm")
    d.text((x + PAD - 3, y + 128), f"{percent:.0f}%", font=font(76, "bold"), fill=TEXT, anchor="ls")
    _spark(d, (x + PAD, y + 146, x + w - PAD, y + h - 18), history, 100, color)


def _disk_activity(d, x, y, w, h, disk: Disk, s: SystemStats) -> None:
    """How busy the disk is; the free space and the thin bar at the bottom show its capacity."""
    left, right, inner = x + PAD, x + w - PAD, w - 2 * PAD
    title, bold = f"{t('Ổ ĐĨA')} {disk.label}", font(23, "semibold")
    _card(d, x, y, w, h, title, CARD_DISK, "disk")
    room = inner - 47 - font(24, "semibold").getlength(title)
    d.text((right, y + 30), fit(t("Còn {}").format(fmt_gb(disk.free)), bold, room), font=bold, fill=TEXT, anchor="rm")
    percent = f"{s.disk_active:.0f}%"
    d.text((left - 3, y + 122), percent, font=font(48 if percent == "100%" else 66, "bold"), fill=TEXT, anchor="ls")
    for i, (name, rate, color) in enumerate((("R", s.disk_read, YELLOW), ("W", s.disk_write, GREEN))):
        text, line = fmt_disk_rate(rate), y + 76 + i * 31
        d.text((right, line), text, font=bold, fill=color, anchor="rm")
        d.text((right - bold.getlength(text) - 8, line), name, font=font(19, "semibold"), fill=DIM, anchor="rm")
    _spark(d, (left, y + 138, right, y + h - 34), s.disk_history, 100, level_color(s.disk_active))
    _bar(d, left, y + h - 22, inner, 8, disk.percent, level_color(disk.percent))


def _disks(d, x, y, w, h, disks: list[Disk], s: SystemStats) -> None:
    """One disk: activity if known, else capacity. Several disks: capacity only."""
    if len(disks) == 1 and s.disk_active is not None:
        _disk_activity(d, x, y, w, h, disks[0], s)
        return
    _card(d, x, y, w, h, t("Ổ ĐĨA") + (f" {disks[0].label}" if len(disks) == 1 else ""), CARD_DISK, "disk")
    right = x + w - PAD
    if len(disks) == 1:
        disk = disks[0]
        d.text((x + PAD - 3, y + 128), f"{disk.percent:.0f}%", font=font(76, "bold"), fill=TEXT, anchor="ls")
        note = t("Còn {} / {}").format(fmt_gb(disk.free), fmt_gb(disk.total))
        d.text((x + PAD, y + 160), fit(note, font(24), w - 2 * PAD), font=font(24), fill=DIM, anchor="lm")
        _bar(d, x + PAD, y + 184, w - 2 * PAD, 12, disk.percent, level_color(disk.percent))
        return
    for i, disk in enumerate(disks[:3]):
        top = y + 68 + i * 50
        d.text((x + PAD, top), f"{disk.label} {disk.percent:.0f}%", font=font(25, "semibold"), fill=TEXT, anchor="lm")
        d.text((right, top), t("còn {}").format(fmt_gb(disk.free)), font=font(23), fill=DIM, anchor="rm")
        _bar(d, x + PAD, top + 18, w - 2 * PAD, 9, disk.percent, level_color(disk.percent))


def _top(d, x, y, w, h, top: TopProcesses) -> None:
    _card(d, x, y, w, h, fill=CARD_TOP)
    right, face = x + w - PAD, font(24)
    groups = (("TOP CPU", [(n, f"{v:.0f}%") for n, v in top.cpu], GREEN),
              ("TOP RAM", [(n, fmt_gb(v)) for n, v in top.ram], CYAN))
    for i, (title, rows, color) in enumerate(groups):
        base = y + 24 + i * 100
        shift = _icon(d, x + PAD, base + 1, title.lower().replace(" ", "_"), 21)
        d.text((x + PAD + shift, base), title, font=font(21, "semibold"), fill=DIM, anchor="lm")
        for j, (name, value) in enumerate(rows[:2]):
            line = base + 31 + j * 31
            bold = font(24, "semibold")
            d.text((right, line), value, font=bold, fill=color, anchor="rm")
            d.text((x + PAD, line), fit(name, face, w - 2 * PAD - bold.getlength(value) - 14),
                   font=face, fill=TEXT, anchor="lm")


def _clock(d, x, y, w, h, now: datetime) -> None:
    _card(d, x, y, w, h, fill=CARD_CLOCK)
    date = f"{now:%d/%m/%Y}"
    if is_english():
        date = f"{now.day} {_MONTHS[now.month - 1]} {now.year}"
    d.text((x + w // 2, y + h // 2 - 18), f"{now:%H:%M}", font=font(110, "bold"), fill=TEXT, anchor="mm")
    text = f"{t(_WEEKDAYS[now.weekday()])}, {date}"
    face = font(27) if font(27).getlength(text) + 34 <= w - 2 * PAD else font(24)
    left = x + (w - 34 - face.getlength(text)) // 2
    d.text((left + _icon(d, left, y + h - 39, "date", 25), y + h - 40), text, font=face, fill=DIM, anchor="lm")


def _network(d, x, y, w, h, s: SystemStats) -> None:
    _card(d, x, y, w, h, t("MẠNG"), CARD_NETWORK, "network")
    for i, (arrow, rate, color) in enumerate((("↓", s.down, YELLOW), ("↑", s.up, GREEN))):
        d.text((x + PAD, y + 76 + i * 46), f"{arrow} {fmt_rate(rate)}", font=font(38, "bold"), fill=color, anchor="lm")
    top = max([100 * 1024, *s.down_history, *s.up_history])
    box = (x + PAD, y + 156, x + w - PAD, y + h - 18)
    _spark(d, box, s.up_history, top, GREEN)
    _spark(d, box, s.down_history, top, YELLOW)


def _session_status(session: Session) -> tuple[str, str]:
    if session.state == WAITING:
        return ORANGE, t("chờ bạn")
    if session.state == WORKING:
        return GREEN, t("đang chạy")
    if session.active_at:
        return DIM, t("rảnh {}").format(fmt_duration(time.time() - session.active_at))
    return DIM, t("rảnh")


def _dot(d, x, y, color) -> None:
    box = (x, y - 8, x + 16, y + 8)
    if color == DIM:
        d.ellipse(box, outline=DIM, width=3)
    else:
        d.ellipse(box, fill=color)


def _account_color(label: str) -> str:
    return {PERSONAL: BLUE, GPT: MINT}.get(label, PINK)


BADGE = 112


def _badge(d, x, y, label: str) -> None:
    """Account badge with the fixed width BADGE."""
    if not label:
        return
    color, face = _account_color(label), font(18, "semibold")
    d.rounded_rectangle((x, y - 14, x + BADGE, y + 14), 14, outline=color, width=2)
    icon = label if label in ICONS else WORK
    text = fit(label, face, BADGE - 40)
    left = x + (BADGE - 23 - face.getlength(text)) // 2
    d.text((left + _icon(d, left, y, icon, 17), y - 1), text, font=face, fill=color, anchor="lm")


def _limit_kind(item: Limit) -> str:
    return next((x for x in ("5 GIỜ", "TUẦN") if item.label.startswith(x)), "")


def _limit_name(item: Limit) -> str:
    """In labels like `TUẦN OPUS` only the first part needs translating."""
    head = _limit_kind(item)
    return t(head) + item.label[len(head):]


def _time_left(item: Limit) -> str:
    if not item.resets_at:
        return ""
    return t("còn {}").format(fmt_duration((item.resets_at - datetime.now(timezone.utc)).total_seconds()))


def _limit(d, x, y, width, item: Limit, stale: bool, size: int = 38, with_note: bool = True) -> None:
    color = DIM if stale else level_color(item.percent)
    label, value, percent = font(23, "semibold"), font(size, "bold"), f"{item.percent:.0f}%"
    name = fit(_limit_name(item), label, width * 0.4)
    shift = _icon(d, x, y + 4, _limit_kind(item), 20)
    d.text((x + shift, y + 3), name, font=label, fill=DIM, anchor="lm")
    number_x = x + shift + label.getlength(name) + 14
    d.text((number_x, y), percent, font=value, fill=color, anchor="lm")
    if not with_note:
        return
    note = t("số cũ") if stale else _time_left(item)
    room = x + width - number_x - value.getlength(percent) - 10
    d.text((x + width, y + 3), fit(note, font(22), room), font=font(22), fill=DIM, anchor="rm")


def _summary(sessions: list[Session]) -> tuple[str, str]:
    waiting = sum(s.state == WAITING for s in sessions)
    working = sum(s.state == WORKING for s in sessions)
    text = t("{} phiên  ·  {} đang chạy  ·  {} chờ bạn").format(len(sessions), working, waiting)
    return text, ORANGE if waiting else TEXT


def _limit_cells(d, x, y, width, limits: Limits, with_note: bool) -> None:
    """The first two limits of one account side by side, about 40 high."""
    if not limits.items:
        d.text((x, y), t("Chưa có số liệu"), font=font(23), fill=DIM, anchor="lm")
        return
    items = limits.items[:2]
    cell = (width - 26 * (len(items) - 1)) // len(items)
    for i, item in enumerate(items):
        lx = x + i * (cell + 26)
        _limit(d, lx, y, cell, item, limits.stale, 30, with_note)
        _bar(d, lx, y + 21, cell, 8, item.percent, DIM if limits.stale else level_color(item.percent))


def _claude_wide(d, x, y, w, h, sessions: list[Session], accounts: list[Limits]) -> None:
    accounts = accounts[:MAX_ACCOUNTS]
    several, crowded = len(accounts) > 1, len(accounts) > 2
    _card(d, x, y, w, h, "CLAUDE CODE", icon="claude")
    left, right = x + PAD, x + w - PAD
    summary, color = _summary(sessions)
    d.text((right, y + 30), summary, font=font(24, "semibold"), fill=color, anchor="rm")
    if not sessions:
        d.text((x + w // 2, y + 180), t("Không có phiên nào đang mở"), font=font(30), fill=DIM, anchor="mm")
    for i, session in enumerate(sessions[:MAX_SESSIONS - crowded]):
        line = y + 78 - 2 * crowded + i * 43
        color, status = _session_status(session)
        _dot(d, left, line, color)
        name_width, project_x, project_width = (382, 556, 153) if several else (460, 510, 195)
        d.text((left + 32, line), fit(session.name, font(26, "semibold"), name_width),
               font=font(26, "semibold"), fill=TEXT, anchor="lm")
        if several:
            _badge(d, left + 430, line, session.account)
        d.text((left + project_x, line), fit(session.project, font(23), project_width),
               font=font(23), fill=DIM, anchor="lm")
        d.text((right, line), status, font=font(23, "semibold"), fill=color, anchor="rm")

    base = y + h - (164 if crowded else 118 if several else 106)
    d.line((left, base, right, base), fill=TRACK, width=2)
    if several:
        for i, limits in enumerate(accounts):
            line = base + 30 - 2 * crowded + i * (50 - crowded)
            _badge(d, left, line + 6, limits.account)
            _limit_cells(d, left + BADGE + 24, line, right - left - BADGE - 24, limits, True)
        return
    limits = accounts[0] if accounts else Limits()
    if not limits.items:
        d.text((left, base + 53), t("Chưa có số liệu hạn mức"), font=font(26), fill=DIM, anchor="lm")
        return
    items = limits.items[:3]
    width = (right - left - 30 * (len(items) - 1)) // len(items)
    for i, item in enumerate(items):
        lx = left + i * (width + 30)
        _limit(d, lx, base + 37, width, item, limits.stale)
        _bar(d, lx, base + 70, width, 14, item.percent, DIM if limits.stale else level_color(item.percent))


def _claude_tall(d, x, y, w, h, sessions: list[Session], accounts: list[Limits], full: bool = False) -> None:
    """`full`: a page of its own, with room for every session and limit."""
    accounts = accounts[:MAX_ACCOUNTS]
    several = len(accounts) > 1
    _card(d, x, y, w, h, "CLAUDE CODE", icon="claude")
    left, right = x + PAD, x + w - PAD
    summary, color = _summary(sessions)
    d.text((left, y + 64), summary, font=font(23, "semibold"), fill=color, anchor="lm")

    if several:
        heights = [60 + LIMIT_ROW * max(1, len(a.items[:3])) if full else 82 for a in accounts]
    else:
        heights = [LIMIT_ROW * max(1, len(accounts[0].items[:3]) if accounts else 1)]
    base = y + h - 14 - sum(heights)
    top = y + 90
    if not sessions:
        d.text((x + w // 2, (top + base) // 2), t("Không có phiên nào đang mở"), font=font(27), fill=DIM, anchor="mm")
    for i, session in enumerate(sessions[:min(99 if full else MAX_SESSIONS, (base - top) // SESSION_ROW)]):
        line = top + 20 + i * SESSION_ROW
        color, status = _session_status(session)
        _dot(d, left, line, color)
        bold, small = font(25, "semibold"), font(21, "semibold")
        d.text((left + 30, line), fit(session.name, bold, right - left - 30), font=bold, fill=TEXT, anchor="lm")
        d.text((right, line + 28), status, font=small, fill=color, anchor="rm")
        lx = left + 30
        if several:
            _badge(d, lx, line + 29, session.account)
            lx += BADGE + 10
        d.text((lx, line + 28), fit(session.project, font(21), right - lx - 15 - small.getlength(status)),
               font=font(21), fill=DIM, anchor="lm")

    d.line((left, base, right, base), fill=TRACK, width=2)
    for limits, height in zip(accounts or [Limits()], heights):
        if several:
            _badge(d, left, base + (34 if full else 20), limits.account)
        if several and not full:
            _limit_cells(d, left, base + 49, right - left, limits, False)
        else:
            _limit_list(d, left, right, base + (50 if several else 0), limits)
        base += height


def _limit_list(d, left, right, top, limits: Limits) -> None:
    if not limits.items:
        d.text((left, top + 34), t("Chưa có số liệu hạn mức"), font=font(25), fill=DIM, anchor="lm")
    for i, item in enumerate(limits.items[:3]):
        ly = top + i * LIMIT_ROW
        _limit(d, left, ly + 27, right - left, item, limits.stale)
        _bar(d, left, ly + 49, right - left, 9, item.percent, DIM if limits.stale else level_color(item.percent))


def _ram_note(s: SystemStats) -> str:
    return f"{s.ram_used / 1024**3:.1f} / {s.ram_total / 1024**3:.0f} GB"


def _landscape(d, snap: Snapshot) -> None:
    x1, x2, x3 = (MARGIN + i * (NARROW + GAP) for i in range(3))
    top, bottom = MARGIN, MARGIN + HALF + GAP
    s, size = snap.system, (NARROW, HALF)
    _metric(d, x1, top, *size, "CPU", CARD_CPU, s.cpu, "", s.cpu_history)
    _metric(d, x2, top, *size, "RAM", CARD_RAM, s.ram_percent, _ram_note(s), s.ram_history)
    _disks(d, x1, bottom, *size, snap.disks, s)
    _top(d, x2, bottom, *size, snap.top)
    _clock(d, x3, top, COLUMN, HALF, snap.now)
    _network(d, x3, bottom, COLUMN, HALF, s)
    x4 = x3 + COLUMN + GAP
    _claude_wide(d, x4, top, WIDTH - MARGIN - x4, HEIGHT - 2 * MARGIN, snap.sessions, snap.limits)


def _portrait(d, snap: Snapshot) -> None:
    x, y, w, s = MARGIN, MARGIN, HEIGHT - 2 * MARGIN, snap.system
    for height, draw, args in (
        (200, _clock, (snap.now,)),
        (206, _metric, ("CPU", CARD_CPU, s.cpu, "", s.cpu_history)),
        (206, _metric, ("RAM", CARD_RAM, s.ram_percent, _ram_note(s), s.ram_history)),
        (210, _disks, (snap.disks, s)),
        (212, _top, (snap.top,)),
        (206, _network, (s,)),
    ):
        draw(d, x, y, w, height, *args)
        y += height + GAP
    _claude_tall(d, x, y, w, WIDTH - MARGIN - y, snap.sessions, snap.limits)


# -- Claude Code page --------------------------------------------------------

def _claude_page(d, snap: Snapshot) -> None:
    """Landscape: session list on the left, large limits on the right."""
    y, h, sessions, accounts = MARGIN, HEIGHT - 2 * MARGIN, snap.sessions, snap.limits[:MAX_ACCOUNTS]
    several = len(accounts) > 1
    x, w, rows = MARGIN, 1330, 8
    _card(d, x, y, w, h, "CLAUDE CODE", icon="claude")
    left, right = x + PAD, x + w - PAD
    summary, color = _summary(sessions)
    d.text((right, y + 30), summary, font=font(24, "semibold"), fill=color, anchor="rm")
    if not sessions:
        d.text((x + w // 2, y + h // 2), t("Không có phiên nào đang mở"), font=font(32), fill=DIM, anchor="mm")
    columns = 2 if len(sessions) > rows else 1
    width = (right - left - 50 * (columns - 1)) // columns
    bold, plain, small = font(27, "semibold"), font(24), font(24, "semibold")
    for i, session in enumerate(sessions[:rows * columns]):
        lx, line = left + i // rows * (width + 50), y + 82 + i % rows * 46
        color, status = _session_status(session)
        _dot(d, lx, line, color)
        d.text((lx + width, line), status, font=small, fill=color, anchor="rm")
        # One column has room for the full name and project; two columns only fit the name
        name_width = 720 if columns == 1 else width - 32 - 160
        if several:
            name_width -= BADGE + 14
            _badge(d, lx + 32 + name_width + (4 if columns == 1 else 8), line, session.account)
        d.text((lx + 32, line), fit(session.name, bold, name_width), font=bold, fill=TEXT, anchor="lm")
        if columns == 1:
            d.text((lx + 780, line), fit(session.project, plain, 320), font=plain, fill=DIM, anchor="lm")

    x = MARGIN + w + GAP
    w = WIDTH - MARGIN - x
    if several:
        height = (h - GAP * (len(accounts) - 1)) // len(accounts)
        for i, limits in enumerate(accounts):
            top = y + i * (height + GAP)
            if i == len(accounts) - 1:
                height = y + h - top  # the last panel takes the remainder of the division
            (_account_card if len(accounts) == 2 else _account_card_low)(d, x, top, w, height, limits)
        return
    limits = accounts[0] if accounts else Limits()
    _card(d, x, y, w, h, t("HẠN MỨC"), CARD_CLOCK, "limits")
    left, right, items = x + PAD, x + w - PAD, limits.items[:3]
    if not items:
        d.text((x + w // 2, y + h // 2), t("Chưa có số liệu"), font=font(30), fill=DIM, anchor="mm")
        return
    step = (h - 60) // len(items)
    size = 84 if len(items) < 3 else 56
    for i, item in enumerate(items):
        middle = y + 56 + i * step + step // 2
        color = DIM if limits.stale else level_color(item.percent)
        d.text((left - 3, middle - 14), f"{item.percent:.0f}%", font=font(size, "bold"), fill=color, anchor="lm")
        d.text((right, middle - 32), fit(_limit_name(item), font(27, "semibold"), 270), font=font(27, "semibold"),
               fill=TEXT, anchor="rm")
        note = t("số cũ") if limits.stale else _time_left(item)
        d.text((right, middle + 4), note, font=font(25), fill=DIM, anchor="rm")
        _bar(d, left, middle + size // 2 + 2, right - left, 16, item.percent, color)


def _account_title(d, x, y, w, h, line: int, limits: Limits) -> tuple[int, int, list[Limit]]:
    """Background and title line of an account panel; returns (left edge, right edge, limits)."""
    _card(d, x, y, w, h, fill={PERSONAL: CARD_PERSONAL, GPT: CARD_GPT}.get(limits.account, CARD_WORK))
    left, right, items, face = x + PAD, x + w - PAD, limits.items[:3], font(24, "semibold")
    shift = _icon(d, left, y + line + 1, limits.account if limits.account in ICONS else WORK, 25)
    d.text((left + shift, y + line), fit(limits.account.upper(), face, 250), font=face,
           fill=_account_color(limits.account), anchor="lm")
    if limits.stale:
        d.text((right, y + line), t("số cũ") if items else t("đăng nhập hết hạn"), font=font(24), fill=DIM, anchor="rm")
    return left, right, items


def _account_card_low(d, x, y, w, h, limits: Limits) -> None:
    """Low panel, used when there are three accounts."""
    left, right, items = _account_title(d, x, y, w, h, 26, limits)
    if not items:
        d.text((x + w // 2, y + h // 2 + 14), t("Chưa có số liệu"), font=font(26), fill=DIM, anchor="mm")
        return
    cell = (right - left - 30 * (len(items) - 1)) // len(items)
    label = font(23, "semibold")
    for i, item in enumerate(items):
        lx = left + i * (cell + 30)
        color = DIM if limits.stale else level_color(item.percent)
        if len(items) < 3:
            d.text((lx - 2, y + 78), f"{item.percent:.0f}%", font=font(50, "bold"), fill=color, anchor="lm")
            name = fit(_limit_name(item), label, 84)
            d.text((lx + cell, y + 64), name, font=label, fill=TEXT, anchor="rm")
            _icon(d, lx + cell - label.getlength(name) - 27, y + 65, _limit_kind(item), 20)
            if not limits.stale:
                d.text((lx + cell, y + 91), _time_left(item), font=font(21), fill=DIM, anchor="rm")
        else:  # three limits: no room left for the reset time
            d.text((lx, y + 57), fit(_limit_name(item), label, cell), font=label, fill=TEXT, anchor="lm")
            d.text((lx - 2, y + 88), f"{item.percent:.0f}%", font=font(36, "bold"), fill=color, anchor="lm")
        _bar(d, lx, y + h - 27, cell, 12, item.percent, color)


def _account_card(d, x, y, w, h, limits: Limits) -> None:
    """One account: limits side by side, large numbers."""
    left, right, items = _account_title(d, x, y, w, h, 30, limits)
    if not items:
        d.text((x + w // 2, y + h // 2 + 14), t("Chưa có số liệu"), font=font(28), fill=DIM, anchor="mm")
        return
    cell = (right - left - 30 * (len(items) - 1)) // len(items)
    size = 68 if len(items) < 3 else 52
    for i, item in enumerate(items):
        lx = left + i * (cell + 30)
        color = DIM if limits.stale else level_color(item.percent)
        label = font(24, "semibold")
        note = _time_left(item) if len(items) < 3 and not limits.stale else ""
        shift = _icon(d, lx, y + 75, _limit_kind(item), 21)
        room = cell - shift - (font(22).getlength(note) + 12 if note else 0)
        d.text((lx + shift, y + 74), fit(_limit_name(item), label, room), font=label, fill=TEXT, anchor="lm")
        d.text((lx - 3, y + 124), f"{item.percent:.0f}%", font=font(size, "bold"), fill=color, anchor="lm")
        if note:
            d.text((lx + cell, y + 75), note, font=font(22), fill=DIM, anchor="rm")
        _bar(d, lx, y + h - 42, cell, 14, item.percent, color)


def _claude_page_tall(d, snap: Snapshot) -> None:
    _claude_tall(d, MARGIN, MARGIN, HEIGHT - 2 * MARGIN, WIDTH - 2 * MARGIN, snap.sessions, snap.limits, full=True)


# -- Computer page -------------------------------------------------------------

def _cores(d, x, y, w, h, cores: list[float]) -> None:
    _card(d, x, y, w, h, t("CPU TỪNG NHÂN"), CARD_CORES, "cores")
    if not cores:
        return
    step = (w - 2 * PAD) / len(cores)
    thick = max(3, min(44, step * 0.62))
    top, bottom = y + 88, y + h - 52
    for i, percent in enumerate(cores):
        middle = x + PAD + step * (i + 0.5)
        box = (middle - thick / 2, top, middle + thick / 2, bottom)
        radius = min(10, thick / 2)
        d.rounded_rectangle(box, radius, fill=TRACK)
        level = (bottom - top) * min(100.0, max(0.0, percent)) / 100
        if level >= 1:
            d.rounded_rectangle((box[0], bottom - max(level, 2 * radius), box[2], bottom), radius,
                                fill=level_color(percent))
        if step >= 40:  # with too many cores there is no room for numbers
            d.text((middle, top - 16), f"{percent:.0f}", font=font(22, "semibold"), fill=TEXT, anchor="mm")
            d.text((middle, bottom + 24), str(i + 1), font=font(21), fill=DIM, anchor="mm")


def _chart(d, x, y, w, h, title, fill, icon, lines: list[tuple[str, str]], size: int, series, top: float) -> None:
    """Number on the left, 60-second chart on the right."""
    _card(d, x, y, w, h, title, fill, icon)
    for i, (text, color) in enumerate(lines):
        d.text((x + PAD, y + h // 2 + 16 + (i * 2 - len(lines) + 1) * 21), text,
               font=font(size, "bold"), fill=color, anchor="lm")
    for values, color in series:
        _spark(d, (x + 235, y + 24, x + w - PAD, y + h - 20), values, top, color)


def _charts(d, x, y, w, h, s: SystemStats) -> None:
    height = (h - 2 * GAP) // 3
    _chart(d, x, y, w, height, "CPU", CARD_CPU, "cpu", [(f"{s.cpu:.0f}%", TEXT)], 58,
           [(s.cpu_history, level_color(s.cpu))], 100)
    _chart(d, x, y + height + GAP, w, height, "RAM", CARD_RAM, "ram", [(f"{s.ram_percent:.0f}%", TEXT)], 58,
           [(s.ram_history, level_color(s.ram_percent))], 100)
    _chart(d, x, y + 2 * (height + GAP), w, height, t("MẠNG"), CARD_NETWORK, "network",
           [(f"↓ {fmt_rate(s.down)}", YELLOW), (f"↑ {fmt_rate(s.up)}", GREEN)], 28,
           [(s.up_history, GREEN), (s.down_history, YELLOW)],
           max([100 * 1024, *s.down_history, *s.up_history]))


def _process_list(d, x, y, w, h, title, rows: list[tuple[str, str]], color: str, fill: str) -> None:
    _card(d, x, y, w, h, title, fill, title.lower().replace(" ", "_"))
    face, bold = font(26), font(26, "semibold")
    step = min(50, (h - 70) / 8)
    for i, (name, value) in enumerate(rows[:8]):
        line = y + 60 + step * (i + 0.5)
        d.text((x + w - PAD, line), value, font=bold, fill=color, anchor="rm")
        d.text((x + PAD, line), fit(name, face, w - 2 * PAD - bold.getlength(value) - 14),
               font=face, fill=TEXT, anchor="lm")


def _machine_page(d, snap: Snapshot, portrait: bool = False) -> None:
    lists = (("TOP CPU", [(n, f"{v:.0f}%") for n, v in snap.top.cpu], GREEN, CARD_TOP),
             ("TOP RAM", [(n, fmt_gb(v)) for n, v in snap.top.ram], CYAN, CARD_TOP_RAM))
    if portrait:
        w = HEIGHT - 2 * MARGIN
        _cores(d, MARGIN, MARGIN, w, 330, snap.system.cores)
        _charts(d, MARGIN, 350, w, 620, snap.system)
        for i, item in enumerate(lists):
            _process_list(d, MARGIN, 980 + i * 470, w, 460, *item)
        return
    h = HEIGHT - 2 * MARGIN
    _cores(d, MARGIN, MARGIN, 470, h, snap.system.cores)
    _charts(d, 490, MARGIN, 600, h, snap.system)
    for i, item in enumerate(lists):
        _process_list(d, 1100 + i * 410, MARGIN, 400, h, *item)


def render(snap: Snapshot, portrait: bool = False, page: int = 0) -> Image.Image:
    img = Image.new("RGB", (HEIGHT, WIDTH) if portrait else (WIDTH, HEIGHT), BACKGROUND)
    d = ImageDraw.Draw(img)
    if page == CLAUDE_PAGE:
        (_claude_page_tall if portrait else _claude_page)(d, snap)
    elif page == 2:
        _machine_page(d, snap, portrait)
    else:
        (_portrait if portrait else _landscape)(d, snap)
    return img
