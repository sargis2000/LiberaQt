"""What a menu path may click: the menus on the way, and the entry that it ends at.

A path one step too long clicked the entry before the last on its way there, and only then said
that there was no such entry. ``File > Exit > Foo`` ended the application, and in a list of
bookmarks ``Delete Bookmark > Foo`` deleted one. Whether an entry is enabled was read from a menu
that had not been opened, so it was what the application had last thought of.

And whether the click on it arrives at all: it could go astray, and a walk reported success as soon
as it had been sent. Nor did a submenu open while somebody was using the mouse.

Listing what a menu offers is in ``test_actions_live.py``.
"""

from __future__ import annotations

import itertools
import os
import threading
import time
from contextlib import contextmanager

import pytest
from qt_ui import refusal

from liberaqt import (
    AmbiguousSelectorError,
    LaunchError,
    LiberaQtError,
    NotActionableError,
    UnsupportedOperationError,
    expect,
)


@pytest.fixture
def linguist(driver, qt_tool):
    app = driver.launch(str(qt_tool("linguist")), timeout=90.0)
    app.wait_for_idle(timeout=30.0)
    yield app
    app.kill()      # close() would have it save its layout for its next start


def _main(app):
    return next(w for w in app.windows if "Linguist" in w.title)


# ------------------------------------------------------------------ one step too far


@pytest.mark.parametrize("mode", ["native", "synthetic"])
def test_a_path_that_goes_on_past_an_entry_does_not_choose_it(linguist, mode):
    file = _main(linguist).menu("File").entries()
    last = file[-1]                          # Exit on Windows, and Quit elsewhere
    with pytest.raises(UnsupportedOperationError, match=f"'File > {last}' is an entry, not a "
                                                        "submenu, so there is no 'Foo' beneath it"):
        _main(linguist).menu(f"File > {last} > Foo").trigger(mode=mode)
    linguist.wait_for_idle()
    assert linguist.is_running
    assert _main(linguist).menu("File").entries() == file


def test_a_context_path_that_goes_on_past_an_entry_does_not_choose_it(form):
    text = form.locator("#text")
    text.fill("to be kept")
    text.click()
    text.press("Ctrl+A")
    assert "Delete" in text.context_menu_entries()
    with pytest.raises(UnsupportedOperationError, match="'Delete' is an entry, not a submenu"):
        text.context_menu("Delete > Foo")
    assert text["plainText"] == "to be kept"

    text.context_menu("Delete")
    assert text["plainText"] == "", "control: this is what it does"


# ------------------------------------------------------------------ what an entry is like


def test_an_entry_is_as_enabled_as_its_open_menu_shows_it(linguist):
    """Linguist finds out as the menu opens that there is no phrase book to edit."""
    phrases = _main(linguist).menu("Phrases").entries(mode="synthetic")
    edit, new = (next(e for e in phrases if e.startswith(verb)) for verb in ("Edit", "New"))
    assert not _main(linguist).menu(f"Phrases > {edit}").is_enabled
    assert _main(linguist).menu(f"Phrases > {new}").is_enabled
    expect(_main(linguist).menu(f"Phrases > {edit}")).to_be_disabled()
    expect(_main(linguist).menu(f"Phrases > {new}")).to_be_enabled()
    expect(_main(linguist).menu(f"Phrases > {new} it")).not_.to_exist()
    assert not any(menu.is_visible for menu in _main(linguist).locator("QMenu").all())


def test_a_tick_beside_an_entry_is_read(win):
    toolbar = win.locator("QToolBar[windowTitle='Filter Toolbar']")
    entry = win.menu("View > Toolbars > Filter Toolbar")
    shown = toolbar.is_visible
    try:
        for expected in (shown, not shown):
            if toolbar.is_visible != expected:
                entry.trigger()
            assert (entry.is_checked, toolbar.is_visible) == (expected, expected)
            expect(entry).to_be_checked(expected)
    finally:
        if toolbar.is_visible != shown:
            entry.trigger()


def test_an_entry_with_no_tick_beside_it_is_neither(fields):
    """It passed for one whose tick had been taken away."""
    plain, ticked = fields.menu("Recent > notes.txt"), fields.menu("Recent > terms.txt [0]")
    expect(ticked).to_be_checked(False)
    for checked in (True, False):
        with pytest.raises(AssertionError, match="cannot be checked or unchecked"):
            expect(plain).to_be_checked(checked, timeout=0.2)


# ------------------------------------------------------------------ two of one name


def test_two_entries_of_one_name_are_told_apart(fields):
    """The first one was chosen, as in every list of files of the same name."""
    first, second = fields.locator("QAction#first"), fields.locator("QAction#second")
    assert fields.menu("Recent").entries() == ["terms.txt", "notes.txt", "terms.txt"]

    entry = fields.menu("Recent > terms.txt")
    for use in (entry.trigger, lambda: entry.is_enabled, lambda: entry.is_checked):
        why = refusal(use)
        assert isinstance(why, AmbiguousSelectorError), repr(why)
        assert "'terms.txt [0]', 'terms.txt [2]'" in str(why)
    assert not first["checked"] and not second["checked"]

    fields.menu("Recent > terms.txt [2]").trigger()
    assert not first["checked"] and second["checked"]
    assert fields.menu("Recent > terms.txt [2]").is_checked
    assert not fields.menu("Recent > terms.txt [0]").is_checked
    why = refusal(fields.menu("Recent > terms.txt [1]").trigger)
    assert "terms.txt" in str(why), "that place has another entry"
    assert not first["checked"] and second["checked"]


# ------------------------------------------------------------------ out of reach


def test_a_menu_behind_a_dialog_says_which_dialog(win, assistant):
    """It said that a menu did not appear, and of an entry nobody could reach that it is enabled."""
    win.menu("Edit > Preferences...").trigger()
    dialog = assistant.wait_for_window(title="Preferences", timeout=20.0)
    try:
        home = win.menu("Go > Home")
        for use in (lambda: home.trigger(), lambda: home.is_enabled, win.menu("File").entries):
            with pytest.raises(LiberaQtError) as excinfo:
                use()
            assert isinstance(excinfo.value, NotActionableError), repr(excinfo.value)
            assert "blocked by the modal dialog 'Preferences'" in str(excinfo.value)
    finally:
        dialog.close()


# ------------------------------------------------------------------ a click that has to arrive


@pytest.fixture
def toolbar(win):
    """Assistant's filter toolbar, which an entry in a submenu shows and hides; put back after."""
    bar = win.locator("QToolBar[windowTitle='Filter Toolbar']")
    shown = bar.is_visible
    yield bar
    if bar.is_visible != shown:
        win.menu("View > Toolbars > Filter Toolbar").trigger(mode="synthetic")


@pytest.mark.parametrize("listed", [0, 1, 2, 3])
def test_an_entry_in_a_submenu_is_chosen_however_often_it_was_listed(win, toolbar, listed):
    """From Qt 6.8 on its click closed the menus, and trigger() reported that it had chosen it.

    On Windows once the submenu had been listed twice, and on X11 nearly every time.
    """
    shown = toolbar.is_visible
    for expected in (not shown, shown):
        for _ in range(listed):
            assert "Filter Toolbar" in win.menu("View > Toolbars").entries()
        win.menu("View > Toolbars > Filter Toolbar").trigger()
        assert toolbar.is_visible == expected


def _open_menus(win) -> list[str]:
    return [menu["title"].replace("&", "") for menu in win.locator("QMenu").all()
            if menu.is_visible]


def _leave_open(click, is_open) -> None:
    """Open a menu or a list with a click of the test's own, and leave it so.

    More than one if need be, because another program that comes to the front closes it again.
    """
    for _ in range(3):
        click()
        deadline = time.monotonic() + 1.0       # a list may roll open, which idle does not cover
        while time.monotonic() < deadline:
            if is_open():
                return
            time.sleep(0.02)
    pytest.fail("control: that click opens it")


def _leave_file_open(win) -> None:
    _leave_open(lambda: win.locator("QMenuBar").click(position=(12, 9)),
                lambda: _open_menus(win) == ["File"])


@pytest.mark.parametrize("path", ["File", "View > Toolbars"])
def test_a_menu_is_listed_with_another_one_open(win, path):
    """The first click only closed the one that was open, and then no menu ever appeared."""
    offered = win.menu(path).entries()
    _leave_file_open(win)
    assert win.menu(path).entries() == offered
    assert _open_menus(win) == []


def test_an_entry_is_chosen_with_another_menu_open(win, toolbar):
    shown = toolbar.is_visible
    _leave_file_open(win)
    win.menu("View > Toolbars > Filter Toolbar").trigger()
    assert toolbar.is_visible != shown
    assert _open_menus(win) == []


def test_a_context_menu_is_not_the_menu_that_was_open_already(win):
    """It was: a right-click at a toolbar with File open listed New Tab and Close Tab."""
    bar, handle = win.locator("QToolBar:visible").first, (3, 10)     # a button may have no menu
    offered = bar.context_menu_entries(position=handle)
    assert "Filter Toolbar" in offered, offered
    _leave_file_open(win)
    assert bar.context_menu_entries(position=handle) == offered
    assert _open_menus(win) == []


# ------------------------------------------------------------------ somebody who uses the mouse


@contextmanager
def _moving(win, *places):
    """A pointer that goes from one of these places in the window to the next, until the block ends.

    It is the test's own, sent from another thread, because the real one belongs to whoever uses
    this machine. A menu cannot tell them apart. It is no quicker than a mouse: sent without a
    pause, its moves kept the application from ever being idle.
    """
    done, moves = threading.Event(), []

    def move():
        for place in itertools.cycle(places):
            if done.wait(0.005):
                return
            win.mouse.move(*place)
            moves.append(place)

    mover = threading.Thread(target=move)
    mover.start()
    try:
        yield moves
    finally:
        done.set()
        mover.join()


@pytest.mark.parametrize("height", [300, 9], ids=["over the window", "over the menu bar"])
def test_a_menu_is_walked_while_the_mouse_moves(win, toolbar, height):
    """In Qt 5 no submenu opened then, wherever it was. Over the menu bar another menu did.

    Which happened with any Qt, and ended in "a menu did not appear after being clicked".
    """
    offered, shown = win.menu("View > Toolbars").entries(), toolbar.is_visible
    with _moving(win, *((x, height) for x in range(10, 190, 30))) as moves:
        for _ in range(12):
            assert win.menu("View > Toolbars").entries() == offered
        win.menu("View > Toolbars > Filter Toolbar").trigger()
    assert len(moves) > 20, "control: it does move meanwhile"
    assert toolbar.is_visible != shown
    assert _open_menus(win) == []


# ------------------------------------------------------------------ a list over its combo box


def test_an_option_under_the_click_that_opened_the_list_is_chosen(form):
    """Qt takes a second click at the same place for a double click, and ignores it.

    With nothing chosen yet the first option is there, and select_option() reported that it had
    chosen it. With an option chosen, that one is, and the list stayed open when it was asked for.
    """
    choice = form.locator("#choice")
    assert choice["currentIndex"] == -1, "control: nothing is chosen yet"
    for option in ("this one", "this one", "that one", "that one"):
        choice.select_option(option)
        assert choice.text == option
        expect(choice.locator("QAbstractItemView:visible")).to_have_count(0)


def test_a_list_that_is_open_already_is_in_nobodys_way(form):
    """Both of these came right before as well, but only after a first try that ran out of time."""
    choice, text = form.locator("#choice"), form.locator("#text")
    options = choice.locator("QAbstractItemView:visible")
    offered = text.context_menu_entries()
    _leave_open(choice.click, lambda: options.exists)
    choice.select_option("that one")
    assert choice.text == "that one"

    _leave_open(choice.click, lambda: options.exists)
    assert text.context_menu_entries() == offered
    expect(options).to_have_count(0)
    assert choice.text == "that one"


# ------------------------------------------------------------------ on Wayland itself


@pytest.fixture
def on_wayland(driver, qt_tool):
    """Assistant as a program of the Wayland desktop, which a launch makes it only when told to."""
    if not os.environ.get("WAYLAND_DISPLAY"):
        pytest.skip("needs a Wayland desktop")
    try:
        app = driver.launch(str(qt_tool("assistant")), timeout=90.0,
                            env={"QT_QPA_PLATFORM": "wayland"})
    except LaunchError as error:
        if "does not ship Qt's wayland platform plugin" not in str(error):
            raise
        pytest.skip("this Qt has no plugin for Wayland")
    # Since 6.8 it is busy for as long as another Assistant indexes the documentation, which is
    # what the one of this session does in its first seconds.
    app.wait_for_window(title="Qt Assistant", timeout=180.0)
    app.wait_for_idle(timeout=120.0)
    yield app
    if app.is_running:
        app.kill()


def test_menus_and_lists_open_on_wayland_itself(on_wayland):
    """A compositor lets one open for a person's click only, which the agent's clicks are not.

    From Qt 6.9 on a submenu ended the application, "The Wayland connection experienced a fatal
    error", or no menu opened at all: that depended on where the real mouse was.
    """
    assert on_wayland.info["platform"] == "wayland", "control: it is not on X11"
    win = on_wayland.window(title="Qt Assistant")
    bar = win.locator("QToolBar[windowTitle='Filter Toolbar']")
    for shown in ([False, True] if bar.is_visible else [True]):
        assert "Filter Toolbar" in win.menu("View > Toolbars").entries()
        win.menu("View > Toolbars > Filter Toolbar").trigger()
        assert bar.is_visible == shown
    assert bar.locator("QComboBox").options()
    page = win.locator("QHelpContentWidget").row(index=0)       # Assistant gives its menu no parent
    assert "Open Link" in page.context_menu_entries()
    assert _open_menus(win) == []
