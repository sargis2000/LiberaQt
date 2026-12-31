"""Dragging and dropping: rows between lists, a widget onto a form, a text into another window.

What is dropped somewhere is carried by a ``QDrag``, and ``QDrag::exec()`` runs an event loop of
its own until the drop. On Windows that loop is the system's, which waits for the real mouse. So
``drag_to()`` on such a thing never came back: the agent could not answer, the thing hung from the
user's own pointer, and it was dropped wherever that was clicked next. The agent carries the drag
out itself now, and what is dropped, and what a target makes of it, is still up to the application.

Every test here fails on an agent from before that, except the one that says it is a control.
"""

from __future__ import annotations

import pytest

from liberaqt import LiberaQtError, NotActionableError
from liberaqt.waits import wait_until


def _rows(view) -> list[str]:
    return [next(iter(row.values())) for row in view.to_records()]


# ------------------------------------------------------------------ rows


@pytest.mark.parametrize("mode", ["native", "synthetic"])
def test_a_row_is_dragged_into_another_list(form, mode):
    source, target = form.locator("#source"), form.locator("#target")
    source.item("second").drag_to(target, mode=mode)
    assert _rows(target) == ["here already", "second"]
    assert _rows(source) == ["first", "second", "third"], "it is copied, unless Shift is held"


def test_a_key_held_during_a_drag_says_what_the_drop_does(form):
    """Shift moves a row instead of copying it, whether it is held before the drag or during it."""
    source, target = form.locator("#source"), form.locator("#target")
    form.keyboard.down("Shift")
    source.item("first").drag_to(target)
    form.keyboard.up("Shift")
    assert (_rows(source), _rows(target)) == (["second", "third"], ["here already", "first"])

    source.item("second").hover()
    form.mouse.down()
    source.item("third").hover()
    target.hover()
    form.keyboard.down("Shift")
    form.mouse.up()
    form.keyboard.up("Shift")
    assert (_rows(source), _rows(target)) == (["third"], ["here already", "first", "second"])


def test_a_row_is_dragged_to_another_place_in_its_list(form):
    order = form.locator("#order")
    order.item("one").drag_to(order.item("three"))
    assert _rows(order) == ["two", "three", "one", "four"]


def test_a_drop_somewhere_out_of_sight_is_refused(form):
    """A user could not drop it there either, and the row went to whatever was in that place."""
    row, far = form.locator("#source").item("third"), form.locator("#far")
    with pytest.raises(LiberaQtError) as excinfo:
        row.drag_to(far, timeout=0)
    why = excinfo.value.__cause__
    assert isinstance(why, NotActionableError), repr(why)
    assert "nothing can be dropped on the target" in str(why)
    assert "scrolled out of view in QScrollArea 'area'" in str(why)

    far.scroll_into_view()
    row.drag_to(far)
    assert _rows(far) == ["third"]


# ------------------------------------------------------------------ a text


def test_a_text_is_dragged_into_another_window(form, form_designer):
    text = form.locator("#text")
    text.fill("words " * 100)                # enough to have some in the middle, where it begins
    text.click()
    text.press("Ctrl+A")
    main = next(w for w in form_designer.windows if "Designer" in w.title)
    field = main.locator("qdesigner_internal::PropertyEditor QLineEdit:visible").first
    text.drag_to(field)
    try:
        assert field.text.startswith("words words") and not text["plainText"], "it is moved there"
    finally:
        field.fill("")


# ------------------------------------------------------------------ nothing to drop


@pytest.mark.parametrize("mode", ["native", "synthetic"])
def test_a_slider_follows_a_drag(form, mode):
    """Control in native mode. In the other one the events went to the window, not the slider."""
    slider = form.locator("#slider")
    x, y, width, height = slider.geometry
    middle = y + height // 2
    form.mouse.drag((x + 5, middle), (x + width // 2, middle), mode=mode)
    assert 40 <= slider["value"] <= 60


# ------------------------------------------------------------------ a drag of the application's own


@pytest.fixture
def drawing(driver, qt_tool):
    """Designer with an empty form, and a push button in its widget box to drag onto that."""
    app = driver.launch(str(qt_tool("designer")), timeout=90.0)
    dialog = app.wait_for_window(title="New Form", timeout=60.0)
    dialog.locator("QTreeWidget#treeWidget").item("Widget").click()
    dialog.locator("QPushButton[text='Create']").click()
    wait_until(lambda: not dialog.exists, timeout=20.0, description="the form to be made")
    main = next(w for w in app.windows if "Designer" in w.title)
    if main.geometry[2] < 1200:              # as wide as a small screen, where the docks beside
        main.resize(1200, 800)               # the form leave next to nothing of it in sight
    box = main.locator("qdesigner_internal::WidgetBox")
    box.locator("QLineEdit").fill("push")
    yield app, main
    app.kill()


def _button(main):
    return main.locator("qdesigner_internal::WidgetBoxCategoryListView:visible").first.item(
        "Push Button")


def _on_the_form(main) -> int:
    return main.locator("QWidget#Form QPushButton").count


def test_a_widget_is_dragged_onto_a_form(drawing):
    """Designer begins its drag as the button goes down, so even a click on it never came back."""
    _, main = drawing
    _button(main).click()
    assert _on_the_form(main) == 0, "nothing was moved, so nothing may be dropped"
    _button(main).drag_to(main.locator("QWidget#Form"))
    assert _on_the_form(main) == 1


def test_a_drag_by_hand_ends_as_the_test_says(drawing):
    """Escape calls it off, as for a user, and letting go of the button drops it."""
    _, main = drawing
    for escape, dropped in ((True, 0), (False, 1)):
        _button(main).hover()
        main.mouse.down()
        main.locator("QWidget#Form").hover()
        if escape:
            main.keyboard.press("Escape")
        main.mouse.up()
        assert _on_the_form(main) == dropped


def test_a_client_that_goes_away_drops_nothing(drawing, driver):
    """A test that ends in the middle of a drag must not leave the application hanging in it."""
    app, main = drawing
    title = main.title
    _button(main).hover()
    main.mouse.down()
    main.locator("QWidget#Form").hover()
    app._session.transport.close()

    again = driver.connect(port=app._session.transport.port, token=app.token)
    main = next(w for w in again.windows if w.title == title)
    assert _on_the_form(main) == 0
    _button(main).drag_to(main.locator("QWidget#Form"))
    assert _on_the_form(main) == 1
    again.close()
