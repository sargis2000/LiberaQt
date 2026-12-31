"""The Qt Quick side, driven against qmleasing.

`qmleasing` is the useful target because it is *both*: a QWidget shell and a separate live Qt
Quick window in one process. An application that is only one or the other cannot show that the
two trees are reported consistently, which is exactly where this used to go wrong.

The bugs pinned here all reported something plausible rather than failing:

* `object.tree` returned the Quick window and zero children, while `object.find` saw forty
  objects inside it. The walk was fine -- `find` goes through `visualChildren`, which steps from
  a `QQuickWindow` into its `contentItem`. `dumpTree` just had its own copy that did not, and
  additionally dropped anything that was neither `QWidget` nor `QWindow`; a `QQuickItem` is
  neither. That is why `liberaqt inspect` printed "no objects found" for a window full of them.

* `Window.kind` answered `"widget"` for every window ever, including a `QQuickView`. The agent
  only sent `window_type` from `window.list`, and `kind` reads `object.info`, so it always fell
  through to its default.

* A rootless search found no widgets at all, because `rootObjects()` enumerated only
  `QGuiApplication::topLevelWindows()` and a `QWidget` is not a `QObject` child of its backing
  window.

* Keys aimed at a Quick item, typed through the Quick window's keyboard, or typed with that
  window in front all landed in the widget shell's focused spin box, and every call reported
  success. Anything that was not a widget fell back to `QApplication`'s idea of the active
  window, and `QApplication` knows only widget windows.

* A screenshot of a Quick item returned the shell's picture, byte for byte; once that was
  refused, nothing of the Quick side could be grabbed at all, and with the Quick window in front
  `app.screenshot()` said no window was active.

Mouse input at Qt Quick is not delivered yet; what is pinned for it is that it is refused rather
than sent somewhere else.

Counts are asserted as relationships. qmleasing renders a grid of curve previews, so its object
count tracks the window height -- measured at 155 objects in a 669px-tall window and 355 in a
720px one. Anything hardcoded here would be measuring the screen, not the driver.
"""

from __future__ import annotations

import struct
import sys

import pytest

from liberaqt import LiberaQt, UnsupportedOperationError
from liberaqt import selectors as sel
from liberaqt.keyboard import Keyboard
from liberaqt.locator import Locator
from liberaqt.waits import wait_until

EXE = ".exe" if sys.platform == "win32" else ""


@pytest.fixture(scope="module")
def easing(qt_tool):
    """qmleasing, settled, with both of its windows up.

    Located through the shared ``qt_tool`` fixture, so ``--liberaqt-qt-bin`` selects which Qt
    installation this runs against.
    """
    with LiberaQt(default_timeout=10.0) as lq:
        app = lq.launch(str(qt_tool("qmleasing")), timeout=90.0)
        app.wait_for_idle(timeout=30.0)
        if len(app.windows) < 2:
            pytest.skip("qmleasing did not open both its widget shell and its Quick window")
        # By its own words: an empty scene could also mean an agent that does not see into one.
        missing = [line for line in app.logs if "is not installed" in line or "unavailable" in line]
        if missing:     # Ubuntu packages the tool without the QML modules it imports
            pytest.skip(f"qmleasing cannot load its scene here: {missing[0]}")
        yield app


@pytest.fixture(scope="module")
def quick_window(easing):
    """The Qt Quick top-level, which is the one with no title."""
    return next(w for w in easing.windows if not w.title)


@pytest.fixture(scope="module")
def widget_window(easing):
    """The QWidget shell, which carries the application's title."""
    return next(w for w in easing.windows if w.title)


def _node_count(node: dict) -> int:
    return 1 + sum(_node_count(child) for child in node.get("children", []))


# ------------------------------------------------------------------ window kind


def test_a_quick_top_level_is_reported_as_quick(quick_window):
    """Regression cover: this answered "widget" for every window in existence.

    `window_type` was only ever sent by `window.list`, and `kind` asks `object.info` -- so the
    default won every time and the answer happened to be right only for widget windows.
    """
    assert quick_window.kind == "quick"


def test_a_widget_top_level_is_still_reported_as_widget(widget_window):
    """The other half: the fix must not simply flip the answer."""
    assert widget_window.kind == "widget"


# ------------------------------------------------------------------ the tree walk


def test_object_tree_descends_into_the_quick_scene(quick_window):
    """The tripwire CLAUDE.md noted had been lost when the old suite was deleted.

    It used to be an xfail(strict=True) so that fixing the walk would force the marker off.
    Written as a plain assertion now because the walk *is* fixed, and this fails the moment it
    breaks again.
    """
    tree = quick_window.tree(depth=-1)
    assert tree.get("children"), "the Quick window still reports no children at all"
    assert _node_count(tree) > 1


def test_the_tree_and_the_engine_agree_about_the_quick_window(quick_window):
    """They disagreed completely: find saw 40 objects where tree saw one.

    Not asserted as equality -- `visual_only` drops non-visual QObjects that `*` still matches --
    but the tree must no longer be the single bare node it used to be.
    """
    found = quick_window.locator("*").count
    nodes = _node_count(quick_window.tree(depth=-1))
    assert found > 1, "the engine cannot see into the Quick scene either; something else is wrong"
    assert nodes > 1, f"tree reported {nodes} node(s) where the engine found {found} objects"


def test_quick_items_are_reachable_and_described(quick_window):
    """QML objects resolve and their properties read back, which was always true."""
    items = quick_window.locator("QQuickItem")
    assert items.count > 0, "no QQuickItem under the Quick window"
    assert items.first.class_name


# ------------------------------------------------------------------ rootless search


def test_a_rootless_search_reaches_widgets(easing):
    """`TODO(m0)`: rootObjects() enumerated only top-level *windows*.

    A QWidget is not a QObject child of its backing QWindow, so a search with no root found zero
    widgets in an application full of them -- silently, as an empty result rather than an error.
    """
    session = easing._session
    widgets = Locator(session, sel.coerce("QWidget"), None).count
    assert widgets > 0, "a rootless search still finds no widgets"


def test_a_rootless_search_reaches_quick_items_too(easing):
    """Both trees have to be reachable from the same rootless search, not one or the other."""
    session = easing._session
    assert Locator(session, sel.coerce("QQuickItem"), None).count > 0


def test_a_rootless_search_does_not_report_anything_twice(easing):
    """A widget's backing window is skipped, or its whole subtree is walked twice.

    Both the QWidget and its QWindow are top-level objects; enumerating both without skipping
    would report every widget in the application two times over.
    """
    session = easing._session
    handles = [loc.resolve() for loc in Locator(session, sel.coerce("QWidget"), None).all()]
    assert len(handles) == len(set(handles)), (
        f"{len(handles) - len(set(handles))} widgets were reported more than once"
    )


# ------------------------------------------------------------------ keyboard input


@pytest.fixture
def duration(widget_window):
    """The text of the shell's duration spin box, which has the widget window's keyboard focus.

    That made it where every key aimed at the Quick side landed while they leaked, so it is the
    thing to watch. Its text, not its value: a "9" typed over the selected "500" is below the
    box's minimum, so the value stayed 500 while the box read "9". The value is put back after.
    """
    spin = widget_window.locator("QSpinBox#spinBox")
    before = spin["value"]
    yield lambda: spin["text"]
    spin["value"] = before


def _press_until(press, outcome, description: str) -> None:
    """Press until `outcome()` holds.

    Another program may come to the front between a key and the question what it did, and it
    takes the activation away. Asking again does not bring that back; another key does.
    """

    def pressed() -> bool:
        press()
        return outcome()

    wait_until(pressed, timeout=5.0, description=description)


def _bring_to_front(window) -> None:
    """Make `window` the active one, the way a user's typing into it would.

    `Window.activate()` asks the window manager, which may refuse an application that is not in
    front, and it has left both of qmleasing's windows reporting active at once. A native
    keystroke is activated inside Qt itself, and Shift on its own types nothing.
    """
    _press_until(
        lambda: window.keyboard.press("Shift", mode="native"),
        lambda: window.is_active,
        f"{window!r} to be active",
    )


MODES = ["native", "synthetic"]


@pytest.mark.parametrize("mode", MODES)
def test_typing_at_a_quick_item_reaches_the_item_not_the_widget_shell(
    widget_window, quick_window, duration, mode
):
    """`type("9")` at the QQuickText turned the shell's spin box from 500 into 9500.

    Keys aimed at anything that was not a widget went to the active window's focus widget, and
    the call reported success. The item takes focus now, as a click would give it. Native keys
    activate its window, which hands them to it; synthetic ones go to the item itself and leave
    the shell in front.
    """
    _bring_to_front(widget_window)
    before = duration()
    text = quick_window.locator("QQuickText").first
    # Checked after each action: on the old code a synthetic "9" replaced the selected "500" and
    # the Up that followed put it back, so a single check at the end saw nothing.
    text.type("9", mode=mode)
    assert duration() == before, "typing at a Quick item edited the widget shell"
    text.press("Up", mode=mode)
    assert duration() == before, "a key pressed at a Quick item edited the widget shell"
    if mode == "native":
        _press_until(
            lambda: text.press("Up", mode=mode),
            lambda: quick_window.is_active and text["activeFocus"] is True,
            "typing at the item to bring its window to the front and give it the focus",
        )
    else:
        # Qt grants active focus only inside the window that has focus, and synthetic input
        # activates nothing. The item holds focus within its window: what activation follows.
        assert not quick_window.is_active
        assert text["focus"] is True, "the item never took keyboard focus"


@pytest.mark.parametrize("mode", MODES)
def test_keys_through_a_quick_windows_keyboard_stay_in_that_window(
    widget_window, quick_window, duration, mode
):
    """`Window.keyboard` on the Quick window typed into the shell's spin box too: 500 became 9.

    A QQuickWindow is not a widget either, so it fell back the same way. The keys are delivered
    to the Quick window now, which hands them to its active focus item.
    """
    _bring_to_front(widget_window)
    before = duration()
    keyboard = quick_window.keyboard
    keyboard.type("9", mode=mode)
    assert duration() == before, "typing through the Quick window's keyboard edited the shell"
    keyboard.press("Up", mode=mode)
    assert duration() == before, "a key pressed through the Quick window edited the shell"
    keyboard.down("Up", mode=mode)
    keyboard.up("Up", mode=mode)
    assert duration() == before, "a key held through the Quick window edited the shell"
    if mode == "native":
        _press_until(
            lambda: keyboard.press("Up", mode=mode),
            lambda: quick_window.is_active,
            "typing into the window to bring it to the front",
        )


def test_a_keyboard_with_no_window_types_into_the_quick_window_in_front(
    easing, quick_window, duration
):
    """With no window named, keys go where a user's would: to the window in front.

    `QApplication::activeWindow()` knows only widget windows, so with the Quick window in front
    it answered nothing, and the keys went to the one widget window instead.
    """
    _bring_to_front(quick_window)
    before = duration()
    Keyboard(easing._session).type("9")
    assert duration() == before, "keys meant for the Quick window in front edited the shell"


# ------------------------------------------------------------------ the mouse


@pytest.mark.parametrize("mode", MODES)
def test_mouse_input_at_qt_quick_is_refused_rather_than_sent_elsewhere(quick_window, mode):
    """The mouse is not delivered to Qt Quick yet, so it must say so, not click something else.

    The keyboard's fallback typed into another window and reported success; a click falling
    back the same way would be worse. Refused at once, before the input mode is read, both at an
    item and through the Quick window's own mouse.
    """
    text = quick_window.locator("QQuickText").first
    with pytest.raises(UnsupportedOperationError, match="mouse input at Qt Quick is not supported"):
        text.click(mode=mode, timeout=0)
    with pytest.raises(UnsupportedOperationError, match="mouse input at Qt Quick is not supported"):
        quick_window.mouse.click(10, 10, mode=mode)


# ------------------------------------------------------------------ screenshots


def _png_size(data: bytes) -> tuple[int, int]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def test_a_quick_window_is_grabbed_from_its_own_scene(quick_window, widget_window):
    """Grabbing a Quick window was refused: its scene graph is not a widget to grab.

    It is rendered and read back through `QQuickWindow::grabWindow()` now. The picture has the
    window's proportions, whatever the device pixel ratio, and is not the shell's.
    """
    width, height = _png_size(quick_window.screenshot())
    _, _, logical_width, logical_height = quick_window.geometry
    ratio = width / logical_width
    assert ratio >= 1
    assert abs(height - logical_height * ratio) <= 2
    assert (width, height) != _png_size(widget_window.screenshot())


def test_a_quick_item_is_cut_from_its_windows_picture(quick_window):
    """It came back as the widget shell's picture, byte for byte; then it was refused.

    An item is now the part of its window's picture that it covers, so the image has the item's
    size in device pixels.
    """
    window_width, _ = _png_size(quick_window.screenshot())
    ratio = window_width / quick_window.geometry[2]
    text = quick_window.locator("QQuickText").first
    width, height = _png_size(text.screenshot())
    assert abs(width - text["width"] * ratio) <= 2
    assert abs(height - text["height"] * ratio) <= 2


def test_with_the_quick_window_in_front_the_active_window_is_grabbed(easing, quick_window):
    """`app.screenshot()` said no window was active while the Quick window was in front.

    The active window was looked up through `QApplication`, which knows only widget windows.
    """
    _bring_to_front(quick_window)
    assert _png_size(easing.screenshot()) == _png_size(quick_window.screenshot())
