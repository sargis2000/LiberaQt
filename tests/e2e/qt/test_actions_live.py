"""Every action method, asserted against a running Qt Assistant.

The point of this file is that nothing else in the repository executes a single line of the C++
agent. A green `pytest tests/` says the client parses selectors and maps errors correctly; it
says nothing about whether a click lands. These tests are what make the claims in
`docs/ACTIONS.md` enforceable again.

Assertions follow one rule, taken from the hard-won note in CLAUDE.md: **assert on where input
lands, never on `hasFocus()`**. `QApplication::focusWidget()` is null whenever the application is
not the foreground one, which is normal under test and guaranteed when several are running. So
"the click focused the field" is checked by typing and seeing where the text went.

State is put back where a test changes it, because the application is session-scoped.
"""

from __future__ import annotations

import io
import time

import pytest

from liberaqt import (
    LiberaQtError,
    LiberaQtTimeoutError,
    NotActionableError,
    StaleObjectError,
    UnsupportedOperationError,
    expect,
)
from liberaqt.protocol import Cmd
from liberaqt.waits import wait_until

#: The Bookmarks dock's filter box: visible, enabled, empty, and wired to nothing destructive.
#: The ideal scratchpad for text input -- once its dock is actually in front, see `bookmarks`.
FILTER = "QLineEdit#lineEdit"


def show_dock(win, caption: str) -> None:
    """Bring a tabified dock to the front, by clicking its tab as a user would.

    Assistant tabifies its docks, and Qt parks the inactive pages at negative coordinates -- so
    a widget in a background dock is `isVisible()` while sitting somewhere no click could ever
    reach. Native actionability refuses it with "outside its window's on-screen area", which is
    correct, and is the single most likely reason a dock-hosted widget looks unclickable.

    Called per test rather than once per session on purpose: only one dock can be in front at a
    time, so a test that needs Contents undoes what a test needing Bookmarks just did. Making it
    explicit at the point of use is what stops the two quietly fighting over the tab bar.

    Selecting the tab is itself a real click on the tab rectangle, so this doubles as the
    tabified-dock case of `select_tab`.
    """
    for bar in win.locator("QTabBar").all():
        if not bar.is_visible:
            continue
        try:
            bar.select_tab(text=caption)
            return
        except Exception:  # noqa: BLE001 - try the next bar; the skip below is the report
            continue
    pytest.skip(f"no visible tab bar carries a {caption!r} tab in this Assistant layout")


@pytest.fixture
def bookmarks(win):
    """The Bookmarks dock's filter field, with its dock brought to the front first."""
    show_dock(win, "Bookmarks")
    field = win.locator(FILTER)
    expect(field).to_be_visible()
    return field


@pytest.fixture(autouse=True)
def _clean_filter(win):
    """Leave the shared filter box empty however a test finishes with it."""
    yield
    try:
        win.locator(FILTER).fill("")
    except Exception:  # noqa: BLE001 - cleanup must never mask the real failure
        pass


# ------------------------------------------------------------------ text input


def test_type_puts_characters_in_the_field(bookmarks):
    """Real keystrokes, one per character, landing in the field that was clicked."""
    bookmarks.click()
    bookmarks.type("hello")
    expect(bookmarks).to_have_text("hello")


def test_type_is_what_a_click_focused(win, bookmarks):
    """A native click focuses what it hits, so the *window's* keyboard lands in that field.

    This is the focus assertion done the only way that survives the application being in the
    background: type at the window and see which widget received it.
    """
    bookmarks.click()
    win.keyboard.type("routed")
    expect(bookmarks).to_have_text("routed")


@pytest.mark.parametrize("mode", ["native", "synthetic"])
def test_a_held_modifier_applies_to_the_keys_that_follow(win, bookmarks, mode):
    """keyboard.down("Shift") then arrows selects, as a held key does.

    Two bugs, both measured: no event after the press said Shift was held, so the arrows moved
    the caret; and on Qt 5.15 "Shift" alone parsed to Key_unknown, so nothing was pressed at
    all. In synthetic mode the window's keys also stopped at the window, never reaching its
    focused field.
    """
    bookmarks.fill("lqtmouse")
    bookmarks.click()
    bookmarks.press("End")
    win.keyboard.down("Shift", mode=mode)
    try:
        win.keyboard.press("Left", count=3, mode=mode)
    finally:
        win.keyboard.up("Shift", mode=mode)
    assert bookmarks["selectedText"] == "use"
    win.keyboard.type("XYZ", mode=mode)
    expect(bookmarks).to_have_text("lqtmoXYZ")


def test_a_button_goes_down_where_the_pointer_is(win, bookmarks):
    """move, down, move, up is a drag: it selects the text it crosses.

    down() and up() carry no position, and used to press at the window's centre; the moves in
    between reported no button held, so nothing was dragged.
    """
    bookmarks.fill("dragged across")
    rect = bookmarks.accessible(depth=0)["root"]["rect"]
    origin = win.accessible(depth=0)["root"]["rect"]
    left = (rect[0] - origin[0] + 3, rect[1] - origin[1] + rect[3] // 2)
    right = (rect[0] - origin[0] + rect[2] - 3, left[1])
    win.mouse.move(*left)
    win.mouse.down()
    win.mouse.move(*right)
    win.mouse.up()
    assert bookmarks["selectedText"] == "dragged across"


def test_an_unknown_key_name_is_refused(win, bookmarks):
    """QKeySequence answers an unknown name with Key_unknown, which was "pressed" in silence."""
    bookmarks.click()
    with pytest.raises(LiberaQtError, match="names no key"):
        win.keyboard.press("NoSuchKey")


def test_type_understands_embedded_chords(bookmarks):
    """Chords ride inside the text: type, select all, type over the selection."""
    bookmarks.click()
    bookmarks.type("first")
    bookmarks.type("<Ctrl+A>second")
    expect(bookmarks).to_have_text("second")


def test_press_edits_the_field_like_a_key_does(bookmarks):
    """A single key press, delivered as a real key carrying both a code and its text."""
    bookmarks.click()
    bookmarks.type("abc")
    bookmarks.press("Backspace")
    expect(bookmarks).to_have_text("ab")


@pytest.mark.parametrize("mode", ["native", "synthetic"])
def test_a_pressed_key_enters_its_character(win, bookmarks, mode):
    """press("a") enters an a. A field inserts the text of a key event, and a pressed key had none.

    Shift with a digit is another character on every keyboard layout, so that enters nothing.
    """
    bookmarks.click()
    for key in ("a", "Shift+B", "5", "Space", "Shift+5", "."):
        bookmarks.press(key, mode=mode)
    bookmarks.type("<Shift+C>d", mode=mode)
    win.keyboard.down("e", mode=mode)
    win.keyboard.up("e", mode=mode)
    expect(bookmarks).to_have_text("aB5 .Cde")


@pytest.mark.parametrize("mode", ["native", "synthetic"])
def test_every_character_arrives(bookmarks, mode):
    """One outside the basic plane, an emoji say, is two units of UTF-16, and both were dropped."""
    text = "a\u00d6\u6f22b\U0001F642\U00020BB7c"
    bookmarks.click()
    bookmarks.type(text, mode=mode)
    expect(bookmarks).to_have_text(text)


def test_typing_keeps_the_pace_it_is_asked_for(win, bookmarks):
    """``delay`` is for a field that waits for a pause, and only the documentation knew of it."""
    for type_text in (bookmarks.type, win.keyboard.type):
        bookmarks.fill("")
        bookmarks.click()
        began = time.monotonic()
        type_text("abcde", delay=0.1)
        assert 0.4 <= time.monotonic() - began < 5
        expect(bookmarks).to_have_text("abcde")


def test_keys_are_pressed_one_after_the_other(bookmarks):
    """``"Ctrl+K, Ctrl+C"`` is how Qt writes such a shortcut, and only its first key was pressed."""
    bookmarks.click()
    bookmarks.type("abc")
    bookmarks.press("Home, Shift+Right, Delete")
    expect(bookmarks).to_have_text("bc")
    bookmarks.press("Ctrl+A, x, ,")
    expect(bookmarks).to_have_text("x,")


@pytest.mark.parametrize("down, up", [("PageDown", "PageUp"), ("PgDown", "PgUp")])
def test_a_page_key_has_either_name(form, down, up):
    """Qt knows the short one only, and every keyboard has the long one on it."""
    text = form.locator("#text")
    text.fill("\n".join(str(line) for line in range(300)))
    text.click()
    text.press("Ctrl+Home")
    text.press(down)
    text.type("X")
    assert not text["plainText"].startswith("X"), "the caret is still on the first page"
    text.press(up)
    text.press("Home")
    text.type("Y")
    assert text["plainText"].startswith("Y"), "and has not come back to it"


@pytest.mark.parametrize("mode", ["native", "synthetic"])
def test_a_text_is_typed_with_the_keys_in_it(form, mode):
    """Sent straight to the field, a line break and a backspace were typed as characters."""
    text = form.locator("#text")
    text.click()
    text.type("a\nb\tcX\bd", mode=mode)
    assert text["plainText"] == "a\nb\tcd"


def test_fill_replaces_without_typing(bookmarks):
    """`fill` writes the property in one shot -- the documented non-input escape hatch."""
    bookmarks.fill("written directly")
    expect(bookmarks).to_have_text("written directly")


def test_clear_empties_the_field(bookmarks):
    bookmarks.fill("something")
    bookmarks.clear()
    expect(bookmarks).to_have_text("")


# ------------------------------------------------------------------ keyboard shortcuts


def test_a_window_shortcut_opens_the_find_bar(win):
    """Ctrl+F, then Escape -- a genuine application shortcut, not a poked handler.

    The find bar starts hidden, which is what makes this assertable: its visibility is the
    application's own response to the keystroke. It also exercises the rule that keys are aimed
    at a *window* and Qt hands them to its focus object.
    """
    bar = win.locator("FindWidget")
    if bar.is_visible:
        win.keyboard.press("Escape")
        expect(bar).to_be_hidden()

    win.keyboard.press("Ctrl+F")
    expect(bar).to_be_visible()

    win.keyboard.press("Escape")
    expect(bar).to_be_hidden()


# ------------------------------------------------------------------ checkboxes


def test_check_and_uncheck_toggle_a_real_checkbox(win):
    """`check`/`uncheck` click the style's click rect, and do nothing when already right."""
    win.keyboard.press("Ctrl+F")
    box = win.locator("QCheckBox[text='Case Sensitive']")
    expect(box).to_be_visible()
    was = box.is_checked
    try:
        box.check()
        assert box.is_checked is True
        box.check()  # already checked: must be a no-op, not a toggle
        assert box.is_checked is True
        box.uncheck()
        assert box.is_checked is False
    finally:
        box.set_checked(was)
        win.keyboard.press("Escape")


# ------------------------------------------------------------------ item views


def _first_caption(view) -> str:
    """The first readable cell of a view's first row.

    Taken by value rather than by key: `to_records` names columns after the horizontal header,
    and a tree with no header text keys them positionally instead. Asking for "text" works on a
    table and quietly yields nothing on a tree, which is how these tests came to skip.
    """
    rows = view.to_records()
    if not rows:
        return ""
    return next((str(v).strip() for v in rows[0].values() if str(v).strip()), "")


def test_select_item_selects_a_row_in_a_tree(win):
    """Native selection is a real click on the row, so the view's own click policy applies."""
    show_dock(win, "Contents")
    tree = win.locator("QHelpContentWidget")
    expect(tree).to_be_visible()
    caption = _first_caption(tree)
    assert caption, "the documentation tree read back no rows at all"
    tree.select_item(text=caption)


def test_row_addresses_a_row_by_containing_text(win):
    """`row(has_text=)` means containing; `item(text)` is exact.

    Reading a model needs no actionability, so this one works whichever dock is in front -- it
    is `select_item` above, an actual click, that needs Contents brought forward.
    """
    tree = win.locator("QHelpContentWidget")
    caption = _first_caption(tree)
    assert caption, "the documentation tree read back no rows at all"
    assert tree.row(has_text=caption[: max(3, len(caption) // 2)]).exists
    assert tree.item(caption).exists


def test_chaining_off_a_row_reads_its_children(win):
    """`row()`, `item()` and `to_records()` off a row work beneath that row: the way down a tree.

    They used to ignore the row and answer for the whole view. Measured before the fix:
    `tree.row(index=0).to_records()` returned the 72 top-level rows again, and
    `tree.row(index=0).row(index=0)` was the same row it was called on.
    """
    tree = win.locator("QHelpContentWidget")
    top = tree.row(index=0)
    children = top.to_records()
    assert children, "the first documentation row has no children to read"
    assert children != tree.to_records(max_rows=len(children)), (
        "chaining off a row read the view's top level instead of that row's children"
    )

    first_child = top.row(index=0)
    assert first_child.resolve() != top.resolve()
    caption = next(str(v).strip() for v in children[0].values() if str(v).strip())
    assert first_child.text == caption
    # Not by handle: the row at a position and the row that reads something are two things to
    # ask for, and part ways as soon as the rows move.
    by_text = top.item(caption)
    assert (by_text.text, by_text.geometry) == (caption, first_child.geometry)


def test_a_row_from_all_is_one_object(win):
    """A located row counts as one object; `.first` and `.last` of it are itself."""
    row = win.locator("QHelpContentWidget").row(index=0)
    assert row.count == 1
    assert row.first.resolve() == row.last.resolve() == row.resolve()


# ------------------------------------------------------------------ listing what is offered


def _open_menus(win) -> list[str]:
    return [menu["title"] for menu in win.locator("QMenu").all() if menu.is_visible]


def test_a_menu_lists_its_entries_and_closes_again(win):
    """Listing opens the menu with a real click, reads it, and leaves nothing open behind it."""
    entries = win.menu("View").entries()
    assert {"Zoom in", "Zoom out", "Toolbars"} <= set(entries), entries
    assert _open_menus(win) == [], "listing left a menu open, which would swallow the next click"


def test_the_menu_bar_lists_its_menus(win):
    assert {"File", "View", "Help"} <= set(win.menu("").entries())


def test_a_submenu_reads_the_same_opened_or_not(win):
    """A static submenu: what clicking it open shows is what its QActions say while closed."""
    opened = win.menu("View > Toolbars").entries()
    assert "Filter Toolbar" in opened, opened
    assert win.menu("View > Toolbars").entries(mode="synthetic") == opened


def test_listing_an_entry_is_refused_before_it_is_clicked(win):
    """Listing clicks each level open, so an ordinary entry must be refused *before* its click.

    "Filter Toolbar" is a checkable entry: had listing clicked it, the toolbar would have been
    toggled.
    """
    toolbar = win.locator("QToolBar[windowTitle='Filter Toolbar']")
    shown = toolbar.is_visible
    with pytest.raises(UnsupportedOperationError, match="not a submenu"):
        win.menu("View > Toolbars > Filter Toolbar").entries()
    assert toolbar.is_visible == shown, "listing activated the entry it was asked to list"
    assert _open_menus(win) == []


def test_a_menu_error_names_the_path_as_written(win):
    """Each caption used to keep the spaces around its '>': "under View  >  Toolbars ;"."""
    with pytest.raises(Exception, match=r"under View > Toolbars; there is: ") as excinfo:
        win.menu("View > Toolbars > No Such Entry").trigger()
    assert "  " not in str(excinfo.value).splitlines()[0]


def test_a_context_menu_lists_its_entries_and_closes_again(win, assistant):
    show_dock(win, "Contents")
    row = win.locator("QHelpContentWidget").row(index=0)
    windows = [w.title for w in assistant.windows]
    entries = row.context_menu_entries()
    assert "Open Link" in entries, entries
    assert _open_menus(win) == []
    assert [w.title for w in assistant.windows] == windows, "listing activated an entry"


def test_tabs_and_options_are_read_in_index_order(win):
    bars = [bar for bar in win.locator("QTabBar").all() if bar.is_visible]
    docks = next((bar for bar in bars if "Contents" in bar.tabs()), None)
    assert docks is not None, f"no visible tab bar lists Contents: {[b.tabs() for b in bars]}"
    tabs = docks.tabs()
    assert {"Contents", "Index"} <= set(tabs)
    assert len(tabs) == docks["count"]

    combo = win.locator("QComboBox").first
    assert len(combo.options()) == combo["count"]


def test_a_tab_beneath_an_arrow_of_its_bar_is_clicked_where_it_shows(form):
    """A bar with more tabs than width has two arrows over its end, and they took the click.

    It was aimed at the middle of the tab. The bar scrolled on, the tab stayed as it was, and
    select_tab() reported success.
    """
    bar = form.locator("#many QTabBar")
    tabs = len(bar.tabs())
    chosen = 0
    for start in range(tabs):
        for wanted in range(start + 1, min(start + 3, tabs)):
            bar["currentIndex"] = start          # and the bar scrolls until that one shows
            try:
                bar.select_tab(index=wanted, timeout=0)
            except LiberaQtError as refusal:
                assert "the bar does not show it" in str(refusal)
            else:
                assert bar["currentIndex"] == wanted, f"from tab {start}"
                chosen += 1
    assert chosen


def test_a_tab_is_named_without_the_mark_of_its_accelerator(form):
    """The list of what there is said "&Tab 1", and a name copied from there matched no tab."""
    tabs = form.locator("#many")
    with pytest.raises(LiberaQtError, match="there is: Tab 1, Tab 2, "):
        tabs.select_tab("Tab", timeout=0)
    tabs.select_tab("Tab 2")
    tabs.select_tab("Tab 1")
    assert tabs["currentIndex"] == 0


def test_listing_the_wrong_kind_of_widget_says_what_it_needs(win):
    with pytest.raises(UnsupportedOperationError, match="neither a QTabWidget nor a QTabBar"):
        win.locator("QHelpContentWidget").tabs()
    with pytest.raises(UnsupportedOperationError, match="not a QComboBox"):
        win.locator("QHelpContentWidget").options()


# ------------------------------------------------------------------ a combo box one can type in


@pytest.fixture
def font(win, assistant):
    """The list of fonts in Assistant's preferences, which takes a name that is typed as well."""
    win.menu("Edit > Preferences...").trigger()
    dialog = assistant.wait_for_window(title="Preferences", timeout=20.0)
    dialog.locator("QTabWidget#tabWidget").select_tab("Fonts")
    dialog.locator("FontPanel:visible").first.check()
    yield dialog.locator("QFontComboBox:visible").first
    dialog.locator("QPushButton[text='Cancel']").click()


@pytest.mark.parametrize("mode", ["native", "synthetic"])
def test_an_option_is_chosen_where_one_can_also_type(font, mode):
    """Only its arrow opens the list, and it was clicked in the middle, which is the text."""
    assert font["editable"], "control: this is such a box"
    options = font.options()
    other = options[len(options) // 2]
    assert other != font.text, "control: that one is not chosen yet"
    font.select_option(other, mode=mode)
    assert font.text == other


# ------------------------------------------------------------------ scrolling


def test_wheel_scrolls_the_help_viewer(win):
    """A wheel event over the viewer moves *its own* scroll bar, as a user's wheel would.

    The bar has to be the viewer's, found by chaining beneath it. Picking the first scrollable
    bar in the window instead finds one belonging to a dock, which the viewer's wheel has no
    business moving -- and that reads as "wheel does nothing" when the wheel is working fine.

    The viewer is found by its place, since its class changed: a QTextBrowser in Qt 5, a
    QLiteHtmlWidget in Qt 6. Naming the second one kept this red on Qt 5.15 for no reason.
    """
    if win.locator("CentralWidget QWebView").count:
        pytest.skip("this Assistant shows its pages with QtWebKit, which draws its own bars")
    viewer = win.locator("CentralWidget QAbstractScrollArea:visible")
    expect(viewer).to_be_visible()
    vertical = 2
    bars = [b for b in viewer.locator("QScrollBar").all()
            if b["orientation"] == vertical and b["maximum"] > 0]
    assert bars, "the help viewer has nothing to scroll; is a page loaded?"
    bar = bars[0]

    before = bar["value"]
    viewer.wheel(dy=5)
    after = bar["value"]
    assert after > before, f"the wheel moved nothing: value stayed at {before}"

    viewer.wheel(dy=-5)
    assert bar["value"] < after, "scrolling back up did not move the bar"


def test_a_widget_scrolled_out_of_sight_says_how_to_reach_it(form):
    """It said that the widget is outside its window, which is no help in finding it again."""
    far = form.locator("#far")
    with pytest.raises(LiberaQtTimeoutError, match=r"scrolled out of view in QScrollArea 'area'; "
                                                   r"scroll_into_view\(\) brings it back"):
        far.click(timeout=0.2)
    far.scroll_into_view()
    far.click()


# ------------------------------------------------------------------ synthetic input


@pytest.fixture
def add_filter(win, assistant):
    """A button in Assistant's preferences that asks for a name, in a dialog of its own."""
    win.menu("Edit > Preferences...").trigger()
    dialog = assistant.wait_for_window(title="Preferences", timeout=20.0)
    dialog.locator("QTabWidget#tabWidget").select_tab("Filters")
    yield dialog.locator("QToolButton#addButton")
    for title in ("Add Filter", "Preferences"):
        for window in assistant.windows:
            if window.title == title:
                window.close()


@pytest.mark.parametrize("act", [
    pytest.param(lambda button: button.click(mode="synthetic"), id="click"),
    pytest.param(lambda button: button.press("Space", mode="synthetic"), id="press"),
    pytest.param(lambda button: button.type(" ", mode="synthetic"), id="type"),
])
def test_what_opens_a_dialog_is_answered_all_the_same(assistant, add_filter, act):
    """The handler returns once the dialog is closed, which a test that waits for it cannot do."""
    began = time.monotonic()
    act(add_filter)
    assert time.monotonic() - began < 5
    assistant.wait_for_window(title="Add Filter", timeout=5.0).close()


def test_the_window_passes_a_click_on_to_what_is_there(form):
    """``win.mouse`` has no object to aim at. The window itself got its events, and dropped them."""
    box = form.locator("#tristate")
    x, y, _, height = box.geometry
    form.mouse.click(x + 5, y + height // 2, mode="synthetic")
    assert box.is_partially_checked


# ------------------------------------------------------------------ highlighting


def _marker(locator) -> list[int]:
    """Highlight an object, and return where the agent says it drew: x, y, w, h in the window."""
    params = {"handle": locator.resolve(), "duration_ms": 300}
    return locator._session.call(Cmd.HIGHLIGHT, params)["rect"]


def _why_not_marked(locator) -> LiberaQtError:
    """What `highlight()` says about an object it refuses: the error the timeout wraps."""
    with pytest.raises(LiberaQtTimeoutError) as excinfo:
        locator.highlight(duration=0.3, timeout=0)
    error = excinfo.value
    while error.__cause__ is not None:
        error = error.__cause__
    return error


def test_the_marker_is_the_size_of_the_object(bookmarks):
    """The marker goes where the object is, and is no bigger."""
    assert _marker(bookmarks)[2:] == list(bookmarks.geometry[2:])


def test_highlighting_does_not_change_what_selectors_see(win, bookmarks):
    """The point of the whole design: a debugging aid must not perturb what it inspects.

    The overlay is a real QWidget parented into the application, so without the internal-object
    exclusion it would show up in `*` counts, in `QWidget` searches and in `object.tree` -- and
    the tool would be lying to the person using it to find out the truth. Looked for *while the
    marker is up*, which is what makes this meaningful: highlight() returns immediately and the
    overlay outlives the call.

    What is new counts, and not how many there are: Assistant puts the progress bar of its index
    away when that is done, and its status bar then has new layouts and fewer objects.
    """
    before = {selector: {found.resolve() for found in win.locator(selector).all()}
              for selector in ("*", "QWidget")}

    bookmarks.highlight(duration=5.0)

    for selector, known in before.items():
        new = [found.class_name for found in win.locator(selector).all()
               if found.resolve() not in known]
        assert not [name for name in new if "Layout" not in name], (
            f"the highlight overlay leaked into {selector!r}: {new}")
    assert win.locator("QWidget[objectName='__liberaqt_highlight']").count == 0
    assert win.locator("*[objectName='__liberaqt_highlight']").count == 0


def test_the_overlay_is_absent_from_object_tree_too(win, bookmarks):
    """`object.tree` walks raw children and never consults the matcher.

    So it repeats the exclusion itself, and this is what checks that it does.
    """
    bookmarks.highlight(duration=5.0)
    dumped = repr(win.tree(depth=-1))
    assert "__liberaqt_highlight" not in dumped, "the overlay appeared in the tree dump"


def test_the_marker_does_not_steal_the_click_it_covers(win, bookmarks):
    """It sits directly over the thing you are about to interact with, so it must be inert.

    Transparent to the mouse and refusing focus. If it were not, highlighting a field would make
    that field unclickable -- the exact opposite of a debugging aid.
    """
    bookmarks.highlight(duration=5.0)
    bookmarks.click()
    bookmarks.type("still works")
    expect(bookmarks).to_have_text("still works")


def test_a_disabled_object_is_marked_all_the_same(win):
    """Being seen is all a highlight needs; the rest of what a click needs is not asked for."""
    button = win.locator("QToolBar QToolButton[enabled='false']:visible").first
    with pytest.raises(LiberaQtTimeoutError, match="disabled"):
        button.click(timeout=0)
    assert _marker(button)[2:] == list(button.geometry[2:])


def test_highlight_says_why_there_is_nothing_to_mark(win):
    """An object nobody can see is refused with the reason, not marked somewhere else.

    Both of these used to report success. For a dock behind another tab the box was drawn outside
    the window, so nothing appeared. For the closed Find bar's widgets it was drawn in the window,
    around whatever was in that place, which is worse: it points a tester at the wrong object.
    """
    show_dock(win, "Bookmarks")
    parked = _why_not_marked(win.locator("QDockWidget#ContentWindow"))
    assert isinstance(parked, NotActionableError)
    assert "it is in the dock 'Contents', whose tab is not current" in str(parked)

    bar = win.locator("FindWidget")
    if bar.is_visible:
        win.keyboard.press("Escape")
        expect(bar).to_be_hidden()
    hidden = _why_not_marked(win.locator("QCheckBox[text='Case Sensitive']"))
    assert isinstance(hidden, NotActionableError)
    assert "widget is hidden" in str(hidden)


def test_nothing_is_marked_in_a_minimized_window(assistant, win):
    """Its widgets still answer `is_visible`, and there is nothing on the screen to look at."""
    if assistant.info.get("platform") == "wayland":
        pytest.skip("Wayland does not tell a window that it is minimized")
    restore = "showMaximized" if win["maximized"] else "showNormal"
    win.invoke("showMinimized")
    try:
        why = _why_not_marked(win.locator("QMenuBar"))
        # On X11 a window manager does the minimizing, in its own time. One that got to it after
        # the window was restored left it minimized for every test that followed.
        time.sleep(0.5)
    finally:
        win.invoke(restore)
    assert isinstance(why, NotActionableError)
    assert "minimized" in str(why)
    wait_until(lambda: not win["minimized"], timeout=10.0)
    win.locator("QMenuBar").highlight(duration=0.3)


def test_a_marker_stays_inside_the_scroll_area(widget_box):
    """A widget partly scrolled away is marked where it shows; one wholly scrolled away is refused.

    The marker belongs to the window, so no scroll area cuts it off. The box for the last category
    in view used to run on over what lies below the widget box, and the ones scrolled away were
    reported as marked with their box outside the window.
    """
    widget_box.invoke("expandAll")          # Designer starts with those closed that were last time
    left, top, width, height = _marker(widget_box)
    marked, refused = 0, 0
    for category in widget_box.locator("qdesigner_internal::WidgetBoxCategoryListView").all():
        try:
            x, y, w, h = _marker(category)
        except NotActionableError as exc:
            assert "scrolled out of view in qdesigner_internal::WidgetBoxTreeWidget" in str(exc)
            refused += 1
            continue
        assert left <= x and x + w <= left + width
        assert top <= y and y + h <= top + height, (
            f"the marker ends at {y + h}, and the widget box it is in at {top + height}"
        )
        marked += 1
    assert marked, "control: the first categories are in view"
    if not refused:
        pytest.skip("this screen shows every category at once, so none is scrolled away")


def test_a_cell_highlights_the_cell_rather_than_the_whole_view(win):
    """A composite handle names one cell, so the marker should be cell-sized, not view-sized."""
    show_dock(win, "Contents")
    tree = win.locator("QHelpContentWidget")
    caption = _first_caption(tree)
    assert caption, "the documentation tree read back no rows at all"

    row = tree.row(has_text=caption[: max(3, len(caption) // 2)])
    _, _, view_w, view_h = tree.geometry
    _, _, cell_w, cell_h = row.geometry
    assert 0 < cell_h < view_h, (
        f"the cell ({cell_w}x{cell_h}) is not smaller than its view ({view_w}x{view_h}), "
        f"so this cannot show the cell was targeted"
    )
    assert _marker(row)[3] == cell_h


def test_a_row_that_is_gone_is_not_marked(win):
    """A row is held by its place in the view, and a filter can leave fewer rows than that.

    The marker used to go round the whole view instead, which says the row is still there.
    """
    show_dock(win, "Index")
    dock = win.locator("QDockWidget#IndexWindow")
    view, field = dock.locator("QHelpIndexWidget"), dock.locator("QLineEdit")
    row = view.row(index=8)
    row.highlight(duration=0.3)
    try:
        field.fill("no keyword in the index is spelled like this")
        wait_until(lambda: not view.to_records(max_rows=9), timeout=10.0,
                   description="the index to be filtered")
        why = _why_not_marked(row)
    finally:
        field.fill("")
    assert isinstance(why, StaleObjectError)
    assert "no longer in the view" in str(why)


def test_the_marker_is_actually_drawn(win):
    """The one assertion the tests above cannot make: that anything appears at all.

    The other highlight tests here check where the agent *says* the marker is, and what it does
    not do: leak into the tree, or steal a click. Tests like them passed while `highlight()` drew
    absolutely nothing, because a plain QWidget's paintEvent draws nothing and a stylesheet
    border on one is silently ignored without `WA_StyledBackground`. Only looking at the pixels
    catches that, which is why this counts them rather than diffing whole screenshots: Assistant
    animates its own status bar, so "the image changed" would have passed too.
    """
    Image = pytest.importorskip("PIL.Image", reason="pixel assertions need Pillow")

    def red_pixels() -> int:
        # tobytes() rather than getdata(): the latter is deprecated in Pillow 14, and walking
        # raw RGB triples is both stable across versions and faster on a full-window grab.
        raw = Image.open(io.BytesIO(win.screenshot())).convert("RGB").tobytes()
        return sum(
            1 for i in range(0, len(raw), 3)
            if raw[i] > 180 and raw[i + 1] < 80 and raw[i + 2] < 80
        )

    show_dock(win, "Contents")
    before = red_pixels()
    win.locator("QHelpContentWidget").highlight(duration=5.0, color="#ff0000", width=4)
    after = red_pixels()

    assert after > before + 200, (
        f"highlight() drew nothing detectable: {before} red pixels before, {after} after. "
        f"A stylesheet border needs WA_StyledBackground to paint."
    )


# ------------------------------------------------------------------ a window that has closed


@pytest.fixture
def about(assistant, win):
    """Assistant's About box, which is modal, and which Return closes."""
    entry = next(e for e in win.menu("Help").entries() if e.lower().startswith("about"))
    before = {w._handle for w in assistant.windows}
    win.menu(f"Help > {entry}").trigger()
    wait_until(lambda: any(w._handle not in before for w in assistant.windows), timeout=10.0,
               description="the About box to open")
    box = next(w for w in assistant.windows if w._handle not in before)
    yield box
    if box.exists:
        box.close()


@pytest.fixture
def closed_about(about):
    """The About box, closed again: a ``Window`` whose window is gone.

    Closing destroys it (measured), so its handle is dead rather than hidden -- the case the
    agent used to treat exactly like "no handle given".
    """
    about.close()
    wait_until(lambda: not about.exists, timeout=10.0, description="the About box to go away")
    return about


def test_a_screenshot_of_a_closed_window_raises(closed_about):
    """It returned another window's picture instead, with no error.

    The agent resolved the dead handle as if none had been given, and grabbed the active window.
    Measured on Qt Linguist: a closed About box's screenshot was 26933 bytes at 1000x800, byte
    for byte the main window's.
    """
    with pytest.raises(StaleObjectError):
        closed_about.screenshot()


def test_typing_at_a_closed_window_raises_and_types_nowhere(closed_about, bookmarks):
    """It typed into whatever had focus instead, and reported success.

    The same fallback, in the keyboard's target: ``keyboard.type("zz")`` through the closed
    About box left the Bookmarks filter reading ``'zz'``.
    """
    bookmarks.fill("")
    bookmarks.click()
    with pytest.raises(StaleObjectError):
        closed_about.keyboard.type("zz")
    expect(bookmarks).to_have_text("")


def test_typing_ends_with_the_window_it_is_meant_for(about, bookmarks):
    """The Return closes the box. What came after it went to the window behind, or nowhere."""
    bookmarks.fill("")
    bookmarks.click(mode="synthetic")
    with pytest.raises(StaleObjectError, match="when 1 of the 4 characters had been typed"):
        about.keyboard.type("\nabc", delay=0.1)
    assert not about.exists
    expect(bookmarks).to_have_text("")
