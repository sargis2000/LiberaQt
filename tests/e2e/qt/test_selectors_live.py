"""Selector semantics, checked against a real widget tree rather than a parsed string.

`tests/test_selectors.py` covers the grammar: what the mini-language parses into. Nothing there
runs the matcher, because the matcher is C++ in the agent. This file is the other half -- what a
selector actually *matches* when a live application is on the other end.

The four rules `docs/SELECTORS.md` calls out as the ones that trip people up each get a test,
because all four are invisible until you meet them:

* type matching walks the inheritance chain,
* a window is never inside its own subtree,
* a class name may be namespaced,
* an objectName is not necessarily an identifier.

Counts are asserted as relationships, never as exact numbers: the tree depends on window size,
Qt version and which docks are open, and a test that hardcodes 158 is one that fails on somebody
else's screen for no reason at all.
"""

from __future__ import annotations

import re
import time

import pytest
from qt_ui import FILTER, refusal, show_dock

from liberaqt import expect
from liberaqt.errors import InvalidSelectorError, LiberaQtError

# ------------------------------------------------------------------ the four rules


def test_type_matching_walks_the_inheritance_chain(win):
    """`QWidget` matches every widget, and a base class matches its subclasses.

    This is why uniqueness cannot be computed from an `object.tree` dump and has to be asked of
    the engine: the dump records each object's own class, not the several it also answers to.
    """
    everything = win.locator("*").count
    widgets = win.locator("QWidget").count
    assert widgets > 1, "QWidget matched almost nothing; type matching is not walking upwards"
    assert widgets < everything, (
        "QWidget matched as much as '*', so non-widget QObjects are being counted as widgets"
    )

    # Assistant's tab bar is a QTabBar subclass called TabBar. The base must match both.
    base = win.locator("QTabBar").count
    derived = win.locator("TabBar").count
    assert derived >= 1, "Assistant's TabBar subclass was not found at all"
    assert base > derived, (
        f"QTabBar ({base}) did not match more than its subclass TabBar ({derived})"
    )


def test_a_window_is_never_inside_its_own_subtree(win):
    """A search rooted at a window excludes the window, so its own type matches zero.

    Reach windows through `app.window(title=...)`, never through a locator.
    """
    assert win.locator("QMainWindow").count == 0, (
        "the window matched inside its own subtree; rooting is wrong"
    )


def test_a_namespaced_class_name_lexes(win):
    """`ns::Class` has to parse as a type, not as a type followed by a pseudo-class.

    Only `::` followed by an identifier continues the name; a single `:` still starts a
    pseudo-class. Real applications need this, because `QMetaObject::className()` reports the
    qualified name.
    """
    tree = win.locator("BookmarkManager::BookmarkTreeView")
    assert tree.count == 1
    assert tree.first.class_name == "BookmarkManager::BookmarkTreeView"


def test_an_objectname_that_is_not_an_identifier(win):
    """`#name` cannot carry a space, so `[objectName='...']` is the fallback that must work."""
    dock = win.locator("QDockWidget[objectName='Open Pages']")
    assert dock.count == 1
    assert dock.first.object_name == "Open Pages"


# ------------------------------------------------------------------ attribute operators


@pytest.mark.parametrize(
    ("selector", "why"),
    [
        ("QPushButton[text='Search']", "exact match"),
        ("QPushButton[text*='earc']", "contains"),
        ("QPushButton[text^='Sear']", "starts with"),
        ("QPushButton[text$='rch']", "ends with"),
    ],
)
def test_attribute_operators_find_the_same_button(win, selector, why):
    """Every operator in the grammar, aimed at one button whose caption is known."""
    assert win.locator(selector).count >= 1, f"{why} matched nothing"


def test_negation_excludes_exactly_the_match(win):
    """`!=` is the complement of `=` over the same candidate set."""
    total = win.locator("QDockWidget").count
    named = win.locator("QDockWidget[objectName='Open Pages']").count
    others = win.locator("QDockWidget[objectName!='Open Pages']").count
    assert named == 1
    assert named + others == total, f"{named} + {others} != {total}"


# ------------------------------------------------------------------ pseudo-classes


def _handles(locator) -> set[str]:
    return {found.resolve() for found in locator.all()}


def test_visible_is_what_is_on_the_screen(win):
    """A dock behind another one's tab counted as visible, and so did every field in it.

    Qt says so of each, and has moved it to where no screen is.
    """
    field = win.locator("QDockWidget#IndexWindow QLineEdit")
    every = _handles(win.locator("QLineEdit"))
    for caption, there in (("Contents", False), ("Index", True)):
        show_dock(win, caption)
        assert field["visible"], "control: what Qt says of it, in front or not"
        shown = _handles(win.locator("QLineEdit:visible"))
        assert (field.is_visible, field.resolve() in shown) == (there, there)
        assert win.locator("QDockWidget#IndexWindow").is_visible == there
        (expect(field) if there else expect(field).not_).to_be_visible()

        # Each way of asking for the opposite finds the rest, and nothing else.
        assert _handles(win.locator(type="QLineEdit", visible=True)) == shown
        assert _handles(win.locator(type="QLineEdit", visible=False)) == every - shown
        assert _handles(win.locator("QLineEdit[visible!='true']")) == every - shown


def test_what_has_no_size_is_not_visible(fields):
    """A pane that is pushed shut is "visible" too, and what is in it, and a button of no size."""
    side, inside, save = (fields.locator(name) for name in ("#side", "#inside", "#save"))
    for shown in (side, inside, save):
        expect(shown).to_be_visible()
    fields.locator("QSplitterHandle").last.drag_to(fields.locator("#fruit"))
    save["maximumSize"] = [0, 0]
    expect(save).to_have_property("size", [0, 0])
    assert side.geometry[2] == 0, f"control: it is not shut: {side.geometry}"

    for hidden in (side, inside, save):
        assert hidden["visible"], "control: what Qt says of it"
        assert not hidden.is_visible
        expect(hidden).to_be_hidden()
    names = {found.object_name for found in fields.locator("QWidget:visible").all()}
    assert "notes" in names and not names & {"side", "inside", "save"}


def test_enabled_narrows_to_what_can_be_used(win):
    enabled = win.locator("QToolButton:enabled").count
    total = win.locator("QToolButton").count
    assert 0 < enabled <= total
    assert all(loc.is_enabled for loc in win.locator("QToolButton:enabled").all())


def test_nth_picks_one_deterministically(win):
    """The walk is insertion-ordered and depth-first, so nth is stable across calls."""
    first_pass = win.locator("QScrollBar:nth(2)").first.resolve()
    second_pass = win.locator("QScrollBar:nth(2)").first.resolve()
    assert first_pass == second_pass, "nth() is not returning a stable object"


# ------------------------------------------------------------------ hierarchy


def test_descendant_and_direct_child_differ(win):
    """A space means any depth; `>` means exactly one level."""
    deep = win.locator("QDockWidget QPushButton").count
    assert deep >= 2, "expected the Bookmarks dock's Add/Remove buttons at some depth"
    direct = win.locator("QDockWidget > QPushButton").count
    assert direct < deep, (
        f"direct-child ({direct}) matched as much as descendant ({deep}); '>' is not restricting"
    )


def test_a_descendant_step_reports_each_object_once(win):
    """`QWidget QLineEdit` found each field once for every QWidget it sits inside.

    A descendant step is searched beneath every object the step before it matched, and QWidget
    matches the dock, the panel inside it and the panel inside that, so a field inside all three
    was collected three times. Measured on Assistant: 10 matches for its 5 line edits, and
    `:nth(0)` and `:nth(1)` both named the index's search field.
    """
    # Not vacuous: some field really is inside more than one QWidget below the window.
    assert win.locator("QWidget QWidget QLineEdit").count > 0
    nested = [loc.resolve() for loc in win.locator("QWidget QLineEdit").all()]
    plain = [loc.resolve() for loc in win.locator("QLineEdit").all()]
    assert nested == plain, (
        f"'QWidget QLineEdit' found {nested}, 'QLineEdit' found {plain}: every field is inside "
        "a QWidget here, so the two must name the same objects in the same order"
    )
    first = win.locator("QWidget QLineEdit:nth(0)").resolve(timeout=0)
    second = win.locator("QWidget QLineEdit:nth(1)").resolve(timeout=0)
    assert first != second, f":nth(0) and :nth(1) both named {first}"


def test_has_filters_by_what_is_inside(win):
    """`:has()` keeps only the candidates containing a match for the inner selector.

    Regression cover for a silent drop: the client parsed `:has(...)` and put it on the wire as
    `node["has"]`, the agent's Step had no such field, and `matchesStep` never looked. The
    constraint vanished and the selector returned *more* than it was asked for -- with nothing
    to indicate anything had gone wrong.

    The negative control below is the assertion that catches that. Counting how many docks
    contain a button cannot: five-of-five is a plausible-looking answer.
    """
    total = win.locator("QDockWidget").count
    with_buttons = win.locator("QDockWidget:has(QPushButton)").count
    assert 0 < with_buttons < total, (
        f"expected some but not all docks to contain a button; got {with_buttons} of {total}"
    )

    impossible = win.locator("QDockWidget:has(NoSuchClassAtAll)").count
    assert impossible == 0, (
        f":has() matched {impossible} docks for a class that does not exist, so it is being "
        f"ignored rather than applied"
    )


def test_filter_has_and_has_not_go_through_the_same_path(win):
    """`filter(has=...)` folds into the same nested selector `:has(...)` uses."""
    docks = win.locator("QDockWidget")
    pseudo = win.locator("QDockWidget:has(QPushButton)").count
    assert docks.filter(has="QPushButton").count == pseudo
    assert docks.filter(has="NoSuchClassAtAll").count == 0


def test_has_not_is_the_complement_of_has(win):
    """`filter(has_not=...)` travelled as an attribute the agent skipped, and matched everything.

    So this once said "every dock" for both lines below; the sum is what catches it.
    """
    docks = win.locator("QDockWidget")
    with_buttons = docks.filter(has="QPushButton").count
    without_buttons = docks.filter(has_not="QPushButton").count
    assert 0 < without_buttons < docks.count
    assert with_buttons + without_buttons == docks.count
    assert docks.filter(has_not="NoSuchClassAtAll").count == docks.count


def test_focused_finds_the_field_that_has_focus(win):
    """`:focused` read a property named "focused" that no Qt class has, so it matched nothing."""
    show_dock(win, "Bookmarks")
    win.locator(FILTER).click()
    focused = win.locator("QLineEdit:focused")
    assert focused.count == 1
    assert focused.first.resolve() == win.locator(FILTER).resolve()
    assert win.locator(type="QLineEdit", focused=True).count == 1


def test_a_regex_character_class_survives_the_lexer(win):
    """A character class used to reach the agent without its backslash, matching nothing."""
    assert win.locator(r"QPushButton[text~='^S\w+h$']").count >= 1
    assert win.locator(r"QPushButton[text~='^\d']").count == 0


def test_parent_filters_by_what_is_above(win):
    """`:parent(...)` is the mirror of `:has(...)`, looking up the tree instead of down.

    Same silent-drop story as `:has()`: parsed by the client, sent as `node["parent"]`, and
    never read by the agent -- so the constraint evaporated and the selector matched everything.
    It has no prose in SELECTORS.md and had no test, which is how it stayed unnoticed.

    The negative control is again what does the work.
    """
    total = win.locator("QPushButton").count
    in_docks = win.locator("QPushButton:parent(QDockWidget)").count
    assert 0 < in_docks <= total, f"got {in_docks} of {total} buttons under a dock"

    impossible = win.locator("QPushButton:parent(NoSuchClassAtAll)").count
    assert impossible == 0, (
        f":parent() matched {impossible} buttons under a class that does not exist, so it is "
        f"being ignored rather than applied"
    )

    # And it agrees with the hierarchy form, which reaches the same objects the other way round.
    assert in_docks == win.locator("QDockWidget QPushButton").count


# ------------------------------------------------------------------ walking upwards


def test_parent_returns_the_object_one_level_up(win):
    """`parent()` is exactly one step, and the child must be among that object's children."""
    button = win.locator("QPushButton#add")
    parent = button.parent()
    kids = [k.resolve() for k in parent.child("*").all()]
    assert button.first.resolve() in kids, (
        "the object parent() returned does not list the button among its children"
    )


def test_ancestor_climbs_past_the_intermediate_widgets(win):
    """`ancestor()` keeps going where `parent()` stops, which is why it exists.

    Qt puts layouts, viewports and container widgets between a control and the thing it
    belongs to, so `parent()` on a dock's button lands on plumbing rather than on the dock.
    """
    button = win.locator("QPushButton#add")
    dock = button.ancestor("QDockWidget")
    assert dock.class_name == "QDockWidget"
    assert dock.object_name == "BookmarkWindow"

    assert button.parent().resolve() != dock.resolve(), (
        "the dock is the button's direct parent here, so this cannot show that ancestor() "
        "climbs further than one level; pick a more deeply nested target"
    )


def test_ancestor_never_matches_the_object_itself(win):
    """The walk starts at the parent, so a dock asked for a dock ancestor looks above itself."""
    dock = win.locator("QDockWidget[objectName='BookmarkWindow']")
    with pytest.raises(LiberaQtError):
        dock.ancestor("QDockWidget[objectName='BookmarkWindow']")


def test_a_missing_ancestor_names_the_chain_it_walked(win):
    """The diagnosis is the feature: show how far up it went and what was there."""
    with pytest.raises(LiberaQtError) as excinfo:
        win.locator("QPushButton#add").ancestor("NoSuchClassAtAll")
    message = str(excinfo.value) + str(excinfo.value.__cause__ or "")
    assert "walked up through" in message, message
    assert "QDockWidget" in message, "the chain should name the real ancestors it passed"


def test_ancestor_and_the_parent_pseudo_class_agree(win):
    """Two views of the same relationship: navigate up, or filter by what is up."""
    buttons = win.locator("QPushButton:parent(QDockWidget)").all()
    assert buttons, "no buttons reported a dock ancestor"
    for button in buttons:
        assert button.ancestor("QDockWidget").class_name == "QDockWidget"


# ------------------------------------------------------------------ scoped chaining


def test_chaining_off_first_searches_only_inside_that_object(win):
    """Regression cover: chaining off a narrowed locator must scope, not re-run the search.

    `.first.locator(X)` used to append a step and search from the window again, so it returned
    every X under every match instead of the ones inside the object `.first` had chosen. The
    per-dock counts here must therefore sum to the window-wide total, and at least one dock must
    differ from it -- otherwise the scoping is not doing anything.
    """
    window_wide = win.locator("QDockWidget QPushButton").count
    per_dock = [d.locator("QPushButton").count for d in win.locator("QDockWidget").all()]

    assert sum(per_dock) == window_wide, (
        f"per-dock counts {per_dock} sum to {sum(per_dock)}, but the window holds {window_wide}"
    )
    assert any(n != window_wide for n in per_dock), (
        f"every dock reported the window-wide total {window_wide}; chaining is not scoping"
    )


def test_every_step_further_down_stays_in_that_object(win, assistant):
    """The second step below ``.first`` forgot it, and searched every window of the application."""
    dock = win.locator("QDockWidget#IndexWindow").first
    fields = dock.locator("QWidget").locator("QLineEdit")
    assert _handles(fields) == _handles(dock.locator("QLineEdit"))
    assert 0 < fields.count < win.locator("QLineEdit").count
    assert _handles(dock.child("QWidget").locator("QLineEdit")) == _handles(fields)


def test_a_scoped_chain_stays_lazy(win):
    """Building a chain must not talk to the agent; only resolving it does."""
    chain = win.locator("QDockWidget").first.locator("QPushButton").first
    assert chain is not None  # nothing above should have raised, resolved or blocked


# ------------------------------------------------------------------ chaining and strictness


def test_chaining_scopes_the_search(win):
    """A chained locator searches inside its parent, not across the whole window."""
    dock = win.locator("BookmarkManager::BookmarkWidget#BookmarkWidget")
    inside = dock.locator("QPushButton").count
    everywhere = win.locator("QPushButton").count
    assert inside > 0, "the Bookmarks dock should contain Add and Remove"
    assert inside < everywhere, (
        f"chaining did not narrow anything: {inside} inside vs {everywhere} in the window"
    )


def test_an_ambiguous_selector_is_refused_rather_than_guessed(win):
    """Strictness is the point: acting on 1-of-20 silently is how a test comes to lie."""
    with pytest.raises(LiberaQtError) as excinfo:
        win.locator("QScrollBar").click(timeout=0)
    # retry() re-raises as a timeout carrying the real reason, so assert on the cause.
    cause = excinfo.value.__cause__ or excinfo.value
    assert "matched" in str(cause).lower() or "ambiguous" in type(cause).__name__.lower()


def test_first_and_nth_and_last_resolve_an_ambiguous_selector(win):
    """The documented escape hatches from strictness."""
    assert win.locator("QScrollBar").first.exists
    assert win.locator("QScrollBar").nth(1).exists
    assert win.locator("QScrollBar").last.exists


def test_filter_narrows_by_text(win):
    """`filter(has_text=)` means containing, applied after the type match."""
    buttons = win.locator("QPushButton")
    assert buttons.count > 1
    assert buttons.filter(has_text="Search").count == 1


def test_a_missing_object_reports_what_was_really_there(win):
    """The diagnosis is the feature: a wrong predicate should name the near misses."""
    with pytest.raises(LiberaQtError) as excinfo:
        win.locator("QPushButton[text='NoSuchButtonAnywhere']").click(timeout=0)
    message = str(excinfo.value) + str(excinfo.value.__cause__ or "")
    assert "QPushButton" in message


def _near_misses(win, selector: str) -> list[dict]:
    return refusal(lambda: win.locator(selector).resolve(timeout=0)).near_misses


def test_near_misses_put_the_closest_first(win):
    """Ranked by closeness, not taken in tree order.

    Measured before the fix: for `text='Zoom inn'` the five near misses were Assistant's first
    five tool buttons -- three of them without any text -- and the "Zoom in" button, the 23rd in
    tree order, was not among them.
    """
    texts = [b.text for b in win.locator("QToolButton").all()]
    assert "Zoom in" in texts, f"Assistant has no 'Zoom in' tool button here: {texts}"
    assert texts.index("Zoom in") >= 5, "the test needs the button past the first five"

    misses = _near_misses(win, "QToolButton[text='Zoom inn']")
    assert misses[0]["text"] == "Zoom in", misses


def test_a_name_typo_reports_the_objectname_predicate(win):
    """`#name` used to be dropped from the report: every candidate showed no failed predicate."""
    misses = _near_misses(win, "QDockWidget#IndexWindw")
    assert misses[0]["objectName"] == "IndexWindow", misses
    assert all("objectName" in m["failed_predicates"] for m in misses), misses


def test_a_type_typo_leads_with_the_nearest_class(win):
    """A typo'd class used to list whatever came first in the tree -- layouts, here."""
    misses = _near_misses(win, "QToolButon[text='Zoom in']")
    assert misses[0]["class"] == "QToolButton", misses
    assert misses[0]["text"] == "Zoom in", misses
    assert misses[0]["failed_predicates"] == ["type"], misses


@pytest.mark.parametrize("selector, step, close, failed", [
    # The field is there, further down. Nothing was said of that.
    ("QDockWidget#IndexWindow > QLineEdit", "QLineEdit", "QLineEdit", [">"]),
    ("QDockWidget#IndexWindow:nth(1)", None, "IndexWindow", [":nth"]),
    # The last step was blamed, and near misses for it came from the whole window.
    ("QDockWidget#IndexWindw QLineEdit", "#IndexWindw", "IndexWindow", ["objectName"]),
])
def test_a_miss_says_what_was_there_and_what_was_wrong(win, selector, step, close, failed):
    why = refusal(lambda: win.locator(selector).resolve(timeout=0))
    nearest = why.near_misses[0]
    assert close in (nearest["class"], nearest["objectName"]), why.near_misses
    assert nearest["failed_predicates"] == failed, why.near_misses
    assert step is None or step in str(why).splitlines()[0], str(why)


@pytest.mark.parametrize("selector", [
    "QToolButton[text~='(']", "QToolBar:has(QToolButton[text~='('])"])
def test_a_broken_regular_expression_is_the_fault_of_the_selector(win, selector):
    """It matched nothing, for the whole timeout, and the error then spoke of no such object."""
    began = time.monotonic()
    with pytest.raises(InvalidSelectorError, match=r"\[text~='\('\] is not a regular expression"):
        win.locator(selector).click(timeout=10)
    assert time.monotonic() - began < 5, "it can only be waited for in vain"


def test_an_empty_menu_says_so(win):
    """It used to end on "there is: " and nothing else, which reads as a truncated message.

    Qt 6.8 stopped showing an empty menu, and both calls below ended in "a menu did not appear
    after being clicked".
    """
    toolbar = "Bookmarks > Bookmarks Toolbar"
    try:
        listed = win.menu(toolbar).entries()
        with pytest.raises(LiberaQtError) as excinfo:
            win.menu(f"{toolbar} > No Such Entry").trigger()
    finally:
        for _ in range(3):
            win.keyboard.press("Escape")
    message = str(excinfo.value)
    # Entries after "there is:" mean the profile has toolbar bookmarks. Nothing after it is the
    # bug itself, so that must fail rather than skip.
    if re.search(r"there is: \S", message):
        pytest.skip(f"this Assistant profile has toolbar bookmarks, so the menu is not empty: "
                    f"{message}")
    assert "the menu is empty" in message, message
    assert listed == []
