"""Native input in an application that Qt scales: its pixels are not the screen's.

Input is handed to Qt where its platform plugins hand it over, and there positions are given in the
screen's own pixels. They were given in Qt's. Unscaled those are the same, and a launch switches
Qt's scaling to the screen off, so nothing here ran scaled. At 125% every click landed a fifth of
the way back to the corner of its window, on whatever was there, and reported success.

``QT_SCALE_FACTOR`` scales an application on any screen. The whole suite can be run that way, as
``QT_SCALE_FACTOR=1.5 pytest tests/e2e/qt``. The ``form`` fixture walks a menu to open its window,
so that is tested here as well.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.parametrize("form_designer", ["1.25", "2"], indirect=True)


def test_a_click_lands_on_what_it_is_aimed_at(form):
    order = form.locator("#order")
    for row, name in ((3, "four"), (0, "one"), (2, "three"), (1, "two")):
        order.item(name).click()
        assert order["currentRow"] == row


def test_the_wheel_turns_what_it_is_aimed_at(form):
    area = form.locator("#area")
    vertical = 2
    bar = next(b for b in area.locator("QScrollBar").all()
               if b["orientation"] == vertical and b["maximum"] > 0)
    area.wheel(dy=5)
    assert bar["value"] > 0


def test_a_drag_ends_where_it_is_aimed_at(form):
    source, target = form.locator("#source"), form.locator("#target")
    source.item("third").drag_to(target)
    assert target.row(has_text="third").exists

    slider = form.locator("#slider")
    x, y, width, height = slider.geometry
    form.mouse.drag((x + 5, y + height // 2), (x + width // 2, y + height // 2))
    assert 40 <= slider["value"] <= 60
