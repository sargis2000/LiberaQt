"""Windows: which one is meant, which is in front, and what cannot be done to the one behind.

An application has several: its own, a dialog or two, a preview. They used to be listed in an order
that changed from one start to the next, so ``app.window()`` was the main window in one run and a
dialog in another. And a window behind a modal dialog takes nothing from a person: keys and clicks
aimed at one vanished and reported success, and closing it ended the application.
"""

from __future__ import annotations

import pytest
from qt_ui import FILTER, refusal, show_dock

from liberaqt import (
    AmbiguousSelectorError,
    NotActionableError,
    ObjectNotFoundError,
    StaleObjectError,
    expect,
)
from liberaqt.waits import wait_until


@pytest.fixture
def previews(form_designer, form):
    """Designer's own window, the preview of its form, and one in each style, as they opened.

    But for Qt's ``windows11`` style. The form has a combo box with a style sheet of its own, and
    with one of those that style uses another that is gone already (6.7.3). Designer then crashes or
    not, with no agent in it just the same, and at a scale of 150% it did so each time.
    """
    main = next(w for w in form_designer.windows if "Designer" in w.title)
    opened = [main, form]
    for style in main.menu("Form > Preview in").entries():
        if style.startswith("windows11"):
            continue
        with form_designer.expect_opened(kind="window") as another:
            main.menu(f"Form > Preview in > {style}").trigger()
        opened.append(another.value.window)
    yield opened
    for extra in opened[2:]:
        extra.close()


def test_windows_are_listed_as_they_opened(form_designer, previews):
    """In no order at all, and another one each time the application started."""
    assert len(previews) >= 4, "control: enough of them that chance does not put them in order"
    known = [window.resolve() for window in previews]
    assert [w.resolve() for w in form_designer.windows if w.resolve() in known] == known
    assert previews[0] in form_designer.windows, "one window was never equal to itself"
    assert form_designer.window(index=0) == form_designer.windows[0]


def test_two_windows_of_one_title_are_told_apart(form_designer, previews):
    """One of them was taken, whichever it was."""
    title = previews[1].title
    same = [w for w in form_designer.windows if w.title == title]
    assert len(same) >= 2, f"control: {[w.title for w in previews]}"
    why = refusal(lambda: form_designer.window(title=title, timeout=0))
    assert isinstance(why, AmbiguousSelectorError), repr(why)
    assert f"{len(same)} windows have the title" in str(why)
    for index, window in enumerate(same):
        assert form_designer.window(title=title, index=index) == window
    assert form_designer.window(title=title, index=-1) == same[-1]
    assert isinstance(refusal(lambda: form_designer.window(title=title, index=len(same),
                                                           timeout=0)), ObjectNotFoundError)


# ------------------------------------------------------------------ behind a modal dialog


@pytest.fixture
def preferences(win, assistant):
    """Assistant's Preferences, which is modal: nothing behind it can be used."""
    win.menu("Edit > Preferences...").trigger()
    dialog = assistant.wait_for_window(title="Preferences", timeout=20.0)
    yield dialog
    if dialog.exists:
        dialog.locator("QPushButton[text='Cancel']").click()


def test_a_window_behind_a_dialog_is_not_closed(assistant, win, preferences):
    """Its close button does nothing for a person, and close() ended the whole application."""
    why = refusal(lambda: win.close(timeout=0))
    assert isinstance(why, NotActionableError) and "'Preferences'" in str(why), repr(why)
    assert win.exists and win.is_visible and assistant.is_running

    preferences.close()
    assert not preferences.exists
    assert isinstance(refusal(preferences.close), StaleObjectError)


def test_a_window_behind_a_dialog_takes_no_keys_and_no_clicks(assistant, win, preferences):
    """They went nowhere, or did there what no person could have done, and reported success."""
    find = win.locator("FindWidget")
    if find.exists and find.is_visible:
        pytest.skip("this Assistant shows its find bar already")
    for use in (lambda: win.keyboard.press("Ctrl+F"), lambda: win.keyboard.type("x"),
                lambda: win.keyboard.down("Shift"), lambda: win.mouse.click(60, 60),
                lambda: win.mouse.wheel(60, 60, dy=-1)):
        why = refusal(use)
        assert isinstance(why, NotActionableError) and "'Preferences'" in str(why), repr(why)
    preferences.close()
    assert not (find.exists and find.is_visible)


def test_the_dialog_in_front_is_the_active_one(win, preferences):
    expect(preferences).to_be_active()
    assert not win.is_active
    preferences.close()

    def active():
        win.keyboard.press("Shift")     # input makes it so where no window manager does
        return win.is_active

    wait_until(active, timeout=10.0, description="the window behind the dialog to be active")


@pytest.fixture
def field(win):
    """The filter of Assistant's bookmarks, with its dock in front."""
    show_dock(win, "Bookmarks")
    yield win.locator(FILTER)
    win.locator(FILTER).fill("")


def test_a_key_that_was_held_in_a_dialog_can_be_let_go(win, field, preferences):
    """Letting it go was refused, for a window that is no more, and it stayed down for good."""
    preferences.keyboard.down("Shift")
    preferences.close()
    preferences.keyboard.up("Shift")
    field.click()
    field.press("a")
    assert field["text"] == "a"


def test_whatever_is_held_can_be_let_go_at_once(win, field):
    """As the pytest plugin does after each test: one that fails between down() and up() left it."""
    field.click()
    win.keyboard.down("Shift")
    win.mouse.down()
    win.keyboard.press("a")
    assert field["text"] == "A", "control: Shift is held"
    win._session.release_held()
    win.keyboard.press("b")
    assert field["text"] == "Ab"


def test_typing_goes_on_in_the_dialog_it_opens(form_designer):
    """The rest of it went to the window behind, or was refused, and the dialog stayed."""
    opened = []
    form_designer.on("window.opened", opened.append)
    main = next(w for w in form_designer.windows if "Designer" in w.title)
    main.keyboard.type("<Ctrl+N><Escape>")
    assert "New Form" in [window["title"] for window in opened], opened
    assert "New Form" not in [window.title for window in form_designer.windows]
