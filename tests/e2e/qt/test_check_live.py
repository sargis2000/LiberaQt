"""Ticking things, and clicking twice without double-clicking.

Three findings, all of which reported success. The first two are from Libero's core configurators:

* ``check()`` clicked the middle of what it was given. The tick box of a group is in its title and
  a row's is at one end of it, so nothing was ticked: a core that needs one option chosen was
  configured with none.
* Two ``click()`` calls reached Qt a millisecond apart, at one spot, and Qt made a double click of
  them. The second one opened the folder it was only to select, and a row that had just been ticked
  could not be unticked for as long as the desktop's double-click interval lasts.
* ``check()`` took the dash of a box with three states for a tick, and clicked a plain button, which
  has nothing to tick, and a row that is switched off, which no click can change.

Every test here fails on an agent from before they were fixed, but for the two that say they are
controls. ``tests/unit/test_set_checked.py`` pins what the client does when a click ticks nothing.
"""

from __future__ import annotations

import time

import pytest
from qt_ui import show_dock

from liberaqt import LiberaQtError, UnsupportedOperationError, expect

# ------------------------------------------------------------------ rows with tick boxes


@pytest.fixture
def choices(win, assistant):
    """The components a new documentation filter can include, each a row with a tick box."""
    before = {w.resolve() for w in assistant.windows}
    try:
        win.menu("Edit > Preferences...").trigger()
        dialog = assistant.wait_for_window(title="Preferences", timeout=20.0)
        dialog.locator("QTabBar").first.select_tab(text="Filters")
        dialog.locator("QToolButton#addButton").click()
        name = next(w for w in assistant.windows if w.resolve() not in {*before, dialog.resolve()})
        name.locator("QLineEdit").fill("a filter of our own")
        name.locator("QPushButton[text='OK']").click()
        lists = [v for v in dialog.locator("QListWidget:visible").all()
                 if v.object_name != "filterWidget" and v.is_enabled]
        yield max(lists, key=lambda view: len(view.to_records()))
    finally:
        # Also when a step above failed. The other tests share this Assistant, and could reach
        # nothing in it past a modal dialog.
        for window in reversed(assistant.windows):
            if window.resolve() not in before:
                window.close()


def test_a_row_is_ticked_on_its_tick_box(choices):
    """Also twice in a row, by its text, and where the view has to scroll to reach it."""
    names = [next(iter(record.values())) for record in choices.to_records()]
    assert len(names) > 3, f"control: too few rows to tick: {names}"

    second = choices.row(index=1)
    assert not second.is_checked, "control: a new filter includes nothing yet"
    second.check()
    assert second.is_checked
    second.uncheck()                         # at once: as a double click, this ticked nothing
    assert not second.is_checked

    for row in (choices.item(names[2]), choices.row(index=len(names) - 1)):
        row.check()
        assert row.is_checked, f"{row.text!r} is not ticked"
    choices.row(index=0).check(mode="synthetic")
    ticked = [i for i in range(len(names)) if choices.row(index=i).is_checked]
    assert ticked == [0, 2, len(names) - 1], "another row was ticked"


def test_a_click_on_a_row_does_not_tick_it(choices):
    """Control: the tick box is one place in the row, which is why check() has to aim at it."""
    row = choices.row(index=1)
    row.click()
    assert not row.is_checked


# ------------------------------------------------------------------ a tick box in a group's title


@pytest.fixture
def group(driver, qt_tool):
    """Designer's font settings: a group that is switched on by the tick box in its title."""
    app = driver.launch(str(qt_tool("designer")), timeout=90.0)
    app.wait_for_window(title="New Form", timeout=60.0).locator(
        "QPushButton[text='Close']").click()
    main = next(w for w in app.windows if w.title.endswith("Designer"))
    main.menu("Settings > Preferences...").trigger()
    dialog = app.wait_for_window(title="Preferences", timeout=20.0)
    yield dialog.locator("FontPanel#m_fontPanel")
    app.close()


@pytest.mark.parametrize("mode", ["native", "synthetic"])
def test_a_group_is_ticked_in_its_title(group, mode):
    """Its middle is whatever the group holds: here, a combo box."""
    inside = group.locator("QComboBox").first
    assert not group.is_checked and not inside.is_enabled, "control: it starts switched off"
    group.check(mode=mode)
    assert group.is_checked and inside.is_enabled
    group.uncheck(mode=mode)
    assert not group.is_checked and not inside.is_enabled


# ------------------------------------------------------------------ three states, or none


def test_a_box_with_three_states_is_ticked_past_the_dash(form):
    """The dash comes first, and Qt's ``checked`` is true there: ``check()`` stopped at it."""
    box = form.locator("#tristate")
    for mode in ("native", "synthetic"):
        box.check(mode=mode)
        assert (box.is_checked, box.is_partially_checked) == (True, False)
        box.uncheck(mode=mode)
        assert (box.is_checked, box.is_partially_checked) == (False, False)

    box.click()
    assert (box.is_checked, box.is_partially_checked) == (False, True)
    expect(box).to_be_partially_checked()
    for checked in (True, False):
        with pytest.raises(AssertionError, match="partially checked"):
            expect(box).to_be_checked(checked, timeout=0.2)


def test_a_row_that_shows_a_dash_is_not_checked_yet(form):
    row = form.locator("#tree").item("in part")
    assert (row.is_checked, row.is_partially_checked) == (False, True)
    row.check()
    assert (row.is_checked, row.is_partially_checked) == (True, False)


def test_only_what_is_ticked_is_found_as_checked(form):
    """``:checked`` found a box at the dash, and every group box, since Qt calls one checked."""
    def found() -> set[str]:
        return {thing.object_name for thing in form.locator("QWidget:checked").all()}

    assert found() == set()
    form.locator("#tristate").click()
    assert found() == set(), "that is the dash"
    form.locator("#tristate").click()
    assert found() == {"tristate"}


def test_what_has_no_tick_box_is_not_found_as_unticked(form):
    """``checked=False`` found every plain button and every title, as Qt says of each of them."""
    box = form.locator("#tristate")

    def found() -> set[str]:
        assert form.locator(type="QWidget", checked=False).count == \
            form.locator("QWidget[checked='false']").count
        return {thing.object_name for thing in form.locator("QWidget[checked='false']").all()}

    assert found() == {"tristate"}
    box.click()
    assert found() == set(), "a dash is neither ticked nor not"
    box.click()
    assert found() == set()


@pytest.mark.parametrize("name", ["plain", "group"])
def test_what_cannot_be_ticked_is_refused(form, name):
    """A plain button was clicked for ``check()``, whatever that set off."""
    thing = form.locator(f"#{name}")
    assert not thing.is_checked
    for tick in (thing.check, thing.uncheck):
        with pytest.raises(UnsupportedOperationError, match="no such state"):
            tick()
    with pytest.raises(AssertionError, match="cannot be checked or unchecked"):
        expect(thing).to_be_checked(False, timeout=0.2)


def test_a_row_that_is_switched_off_is_not_clicked(form):
    """Nothing can come of it, and each of these was reported as done."""
    row = form.locator("#tree").item("switched off")
    assert row.is_visible and not row.is_enabled
    for act in (row.click, row.double_click, row.check):
        with pytest.raises(LiberaQtError, match="disabled"):
            act(timeout=0.2)


# ------------------------------------------------------------------ two clicks and a double click


@pytest.fixture
def folder(win):
    """Assistant's first folder of contents, closed, and a function that says if it is open.

    A double click opens or closes it and a click does neither, whatever the platform.
    """
    show_dock(win, "Contents")
    tree = win.locator("QHelpContentWidget")
    first, second = tree.row(index=0), tree.row(index=1)
    second.click()                           # so that the first click below is not held up by
    tree.invoke("collapseAll")               # bringing the window to the front

    def is_open() -> bool:
        """Whether something stands between it and the folder after it."""
        return second.geometry[1] > first.geometry[1] + first.geometry[3]

    assert not is_open(), "control: the folder starts closed"
    yield first, is_open
    tree.invoke("collapseAll")


def _click_then_press(win, row) -> None:
    row.click()
    win.mouse.down()
    win.mouse.up()


@pytest.mark.parametrize("twice", [
    pytest.param(lambda win, row: (row.click(), row.click()), id="click-click"),
    # Not Ctrl, with which Assistant opens the page in a tab more, now and in its next session.
    pytest.param(lambda win, row: (row.click(), row.click(modifiers=["shift"])), id="click-shift"),
    pytest.param(lambda win, row: (win.locator("QHelpContentWidget").select_item(row=0),
                                   win.locator("QHelpContentWidget").select_item(row=0)),
                 id="select-select"),
    pytest.param(_click_then_press, id="click-press"),
])
def test_two_calls_are_two_clicks(win, folder, twice):
    """However close together they come, and whichever call makes them."""
    row, is_open = folder
    twice(win, row)
    assert not is_open(), "Qt was given a double click"


def _press_twice(win, row) -> None:
    """Presses by hand go by real time, so on a busy machine two of them can be two clicks."""
    row.hover()
    for _ in range(5):
        time.sleep(0.6)  # or the first press would double the last one of the pair before
        began = time.monotonic()
        win.mouse.down()
        win.mouse.up()
        win.mouse.down()
        in_time = time.monotonic() - began < 0.35
        win.mouse.up()
        if in_time:
            return
    pytest.skip("this machine is too busy for a double click by hand")


@pytest.mark.parametrize("doubled", [
    pytest.param(lambda win, row: row.double_click(), id="double_click"),
    pytest.param(lambda win, row: row.click(count=2), id="count"),
    pytest.param(_press_twice, id="by-hand"),
])
def test_a_double_click_is_still_one(win, folder, doubled):
    """Control: asked for as one, or pressed twice by hand, it opens the folder and closes it."""
    row, is_open = folder
    doubled(win, row)
    assert is_open()
    doubled(win, row)
    assert not is_open()
