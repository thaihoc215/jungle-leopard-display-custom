import re
from datetime import datetime
from pathlib import Path

import pytest

from jungle_display import app, lang, render, settings
from test_render_app import full_snapshot

SOURCES = Path(app.__file__).parent.glob("*.py")


@pytest.fixture(autouse=True)
def own_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA", tmp_path)
    yield
    lang._english = False


def use(code):
    settings.set_language(code)
    assert lang.load() == code


def test_every_visible_text_has_an_english_version():
    used = {*render.PAGES, *render._WEEKDAYS, *settings.ORIENTATIONS.values()}
    for path in SOURCES:
        used |= {s.replace("\\n", "\n") for s in re.findall(r'\bt\("([^"]+)"\)', path.read_text(encoding="utf-8"))}
    assert len(used) > 40
    assert used - set(lang.ENGLISH) == {"Claude Code"}
    for source, english in lang.ENGLISH.items():
        assert re.findall(r"{.*?}", source) == re.findall(r"{.*?}", english)
        assert english.isascii() or not re.search("[À-ỹ]", english)


@pytest.mark.parametrize("portrait", [False, True])
@pytest.mark.parametrize("page", [0, 1, 2])
def test_english_pages_differ_and_stay_inside_their_panels(portrait, page):
    snap = full_snapshot(2, 2, False, ("Personal", "Work"))
    vietnamese = render.render(snap, portrait, page)
    use("en")
    img = render.render(snap, portrait, page)
    assert img.tobytes() != vietnamese.tobytes()
    w, h = img.size
    assert {img.getpixel((x, y)) for x in (4, w - 5) for y in range(h)} == {(13, 8, 32)}


def test_language_choice_is_kept_and_changes_status_and_durations():
    assert lang.load() == "vi" and render.fmt_duration(3660 * 5) == "5h05"
    engine = app.Engine()
    assert engine.status == "Đang dừng"
    app.main(["language", "en"])
    lang.load()
    engine.text, engine.detail = "Đang hiển thị trên", "COM5"
    assert engine.status == "Showing on COM5"
    assert [render.fmt_duration(s) for s in (59, 3660 * 5, 90000)] == ["59s", "5h05", "1d 1h"]


def luminance(color):
    parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def test_text_is_readable_on_every_panel_color():
    cards = {k: v for k, v in vars(render).items() if k.startswith("CARD")}
    assert len(set(cards.values())) == len(cards) == 12
    for name, card in cards.items():
        for text in ("TEXT", "DIM", "CYAN", "YELLOW", "GREEN", "ORANGE", "RED", "BLUE", "PINK", "MINT"):
            ratio = (luminance(getattr(render, text)) + 0.05) / (luminance(card) + 0.05)
            assert ratio >= 4, (name, text, round(ratio, 1))
