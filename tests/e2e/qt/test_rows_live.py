"""Rows and cells of item views: each is what was asked for, wherever that has got to.

A row is not a QObject, so its handle names it through its view. That handle used to be a bare
position. Once a filter or a sort put another row there, the handle meant that one; once nothing
was there, it meant the view itself, whose middle then took the click and whose picture came back
for the row's. None of it raised: a test clicked a row it had not asked for and was told it
worked. Every test here fails on an agent from before that was fixed.

Nor is a view its model. It may show one branch of a bigger one, as Qt's file dialog shows one
folder of the whole disk. Rows were counted from the top of the model all the same, and looking for
one that is not there loaded every folder there is. Finding one opened the branch that it was in.

Several of Qt's own programs, because none has it all: Assistant's index is long and has a filter,
Linguist's list of contexts has several columns and sorts by any of them, and Designer's widget
box keeps widgets inside its rows.
"""

from __future__ import annotations

import struct
import sys
import time

import pytest
from qt_ui import refusal, show_dock

from liberaqt import (
    AmbiguousSelectorError,
    NotActionableError,
    ObjectNotFoundError,
    StaleObjectError,
    UnsupportedOperationError,
    expect,
)
from liberaqt.protocol import Cmd
from liberaqt.waits import wait_until

#: Linguist's contexts, in the order the file lists them.
CONTEXTS = ["Mango", "Apple", "Peach", "Banana", "Cherry"]


def _captions(view) -> list[str]:
    """What each of a view's rows reads in its first column, up to the first 100 rows."""
    return [str(next(iter(row.values()))) for row in view.to_records(max_rows=100)]


def _selected(view, rows: int) -> list[int]:
    """The rows that are selected. A tree's header has a selection model as well as its view."""
    models = view.locator("QItemSelectionModel").all()
    return [i for i in range(rows) if any(m.invoke("isRowSelected", i) for m in models)]


def _size(png: bytes) -> tuple[int, int]:
    """Width and height from a PNG's header."""
    return struct.unpack(">II", png[16:24])


def _translations(path, contexts: dict[str, list[str]]):
    """Write a file of untranslated texts, by context, for Linguist to open."""
    path.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE TS>\n'
        '<TS version="2.1" language="fr_FR">\n' + "".join(
            f"<context><name>{name}</name>" + "".join(
                f'<message><source>{text}</source><translation type="unfinished"></translation>'
                "</message>" for text in texts) + "</context>\n"
            for name, texts in contexts.items()) + "</TS>\n", encoding="utf-8")
    return path


# ------------------------------------------------------------------ a list that is filtered


@pytest.fixture
def index(win, assistant):
    """Assistant's keyword index, and a function that filters it and returns what is left."""
    show_dock(win, "Index")
    dock = win.locator("QDockWidget#IndexWindow")
    view, field = dock.locator("QHelpIndexWidget"), dock.locator("QLineEdit")
    view.row(index=50).resolve()             # the index is read in the background

    def narrow(text: str) -> list[str]:
        field.fill(text)
        assistant.wait_for_idle()
        return _captions(view)

    if "QTabBar" not in narrow("qtabbar"):
        pytest.skip("this Assistant has no Qt Widgets documentation to look things up in")
    yield view, narrow
    field.fill("")


def test_a_row_that_has_gone_is_refused(index, driver):
    """Row 50 of a list with 16 rows is no row, whatever is asked of it."""
    view, narrow = index
    narrow("")
    looked_for = view.row(index=50)
    [found] = looked_for.all()
    for row in (looked_for, found):
        assert row.exists and row.count == 1 and row.text

    left = len(narrow("qtabbar::"))
    assert 0 < left <= 50, "control: the filter leaves no row 50"
    view.row(index=0).click()

    assert looked_for.all() == []
    for row, error in ((looked_for, ObjectNotFoundError), (found, StaleObjectError)):
        assert not row.exists
        assert row.count == 0
        expect(row).to_be_hidden(timeout=1.0)
        for use in (row.click, row.hover, lambda at=row: at.press("Down"),
                    lambda at=row: at.wheel(dy=-1), lambda at=row: at.text, row.to_records,
                    lambda at=row: at.locator("*").text, row.screenshot):
            with driver.timeout(0.1):
                why = refusal(use)
            assert isinstance(why, error), repr(why)
            assert f"row 50 is out of range; the view has {left}" in str(why)
    assert _selected(view, left) == [0], "a call that was refused still selected something"


def test_a_row_found_by_its_text_is_that_row(index):
    """The one that took its place is another row, and it is itself again wherever it turns up."""
    view, narrow = index
    left = narrow("qtabbar")
    looked_for, first = view.item("QTabBar"), view.row(index=left.index("QTabBar"))
    [found] = looked_for.all()
    assert found.text == looked_for.text == first.text == "QTabBar"

    left = narrow("qtabbar::")
    assert "QTabBar" not in left, "control: the filter takes the row out"
    assert first.text == left[0], "a row asked for by position is whichever is there now"
    view.row(index=3).click()
    for row, error in ((looked_for, ObjectNotFoundError), (found, StaleObjectError)):
        assert not row.exists
        why = refusal(lambda at=row: at.click(timeout=0))
        assert isinstance(why, error) and "'QTabBar'" in str(why), repr(why)
    assert _selected(view, len(left)) == [3], "the refused click selected something"

    left = narrow("tabbar")
    at = left.index("QTabBar")
    assert at > 0, "control: the row has moved"
    for row in (looked_for, found):
        view.row(index=0).click()
        assert row.exists and row.text == "QTabBar"
        row.click()
        assert _selected(view, len(left)) == [at]


def test_a_click_position_is_counted_from_the_row(index):
    """It was counted from the view, so (10, 5) in row 6 was a click on row 0."""
    view, narrow = index
    left = len(narrow("qtabbar"))
    row = view.row(index=6)
    row.click(position=(10, 5))
    assert _selected(view, left) == [6]

    below = row.geometry[3] + 5
    why = refusal(lambda: row.click(position=(10, below), timeout=0))
    assert isinstance(why, NotActionableError), repr(why)
    assert _selected(view, left) == [6]


# ------------------------------------------------------------------ a tree longer than its view


def test_a_drag_starts_on_the_row_it_was_given(win):
    """Scrolling down to the drop target moved another row under the pointer before the press."""
    show_dock(win, "Contents")
    tree = win.locator("QHelpContentWidget")
    rows = len(_captions(tree))
    fitting = tree.geometry[3] // tree.row(index=0).geometry[3]
    if rows < 2 * fitting:
        pytest.skip(f"{rows} rows are too few to scroll through, with {fitting} in view at once")

    expected = {"from": fitting - 3, "to": fitting + 3}
    dragged, target = (tree.row(index=row) for row in expected.values())
    tree.row(index=0).click()                # back to the top, where the target is out of view
    ends = win._session.call(Cmd.DRAG, {"handle": dragged.resolve(),
                                        "to_handle": target.resolve()})
    left, top = win.geometry[:2]
    for end, row in expected.items():
        # The view has not scrolled since, so a click there shows which row the pointer was on.
        win.mouse.click(ends[end][0] - left, ends[end][1] - top)
        assert _selected(tree, rows) == [row], f"the drag's {end!r} end was on another row"

    why = refusal(lambda: tree.row(index=0).drag_to(tree.row(index=rows - 1), timeout=0))
    assert isinstance(why, NotActionableError), repr(why)
    assert "do not fit in the view together" in str(why)


# ------------------------------------------------------------------ several columns, any order


@pytest.fixture
def contexts(driver, qt_tool, tmp_path):
    """Linguist's list of the contexts in a file: four columns, one of them the name."""
    source = _translations(tmp_path / "fruit.ts", {name: [name] for name in CONTEXTS})
    app = driver.launch(str(qt_tool("linguist")), args=[str(source)], timeout=90.0)
    app.wait_for_idle(timeout=30.0)
    main = next(w for w in app.windows if "Linguist" in w.title)
    # Since Qt 6.11 a list of labels comes first, hidden while a file has none.
    view = main.locator("QTreeView:visible").first
    assert "Context" in view.headers(), view.headers()
    yield view
    app.kill()      # close() would have it save this layout and this file for its next start


def _order(contexts) -> list[str]:
    return [row["Context"] for row in contexts.to_records()]


def _picked(contexts) -> list[str]:
    order = _order(contexts)
    return [order[row] for row in _selected(contexts, len(order))]


def test_a_row_is_followed_through_a_sort(contexts):
    """Found by its text it is the same row in either order; by position, whichever is there."""
    apple, second = contexts.item("Apple"), contexts.cell(1, "Context")
    header = contexts.locator("QHeaderView").first
    orders = []
    for _ in range(2):
        x, _, width, _ = contexts.cell(0, "Context").geometry
        header.click(position=(x + width // 2, 5))
        orders.append(_order(contexts))
        assert apple.text == "Apple"
        apple.click()
        assert _picked(contexts) == ["Apple"]
        assert second.text == orders[-1][1]
    assert orders == [sorted(CONTEXTS), sorted(CONTEXTS, reverse=True)] or \
        orders == [sorted(CONTEXTS, reverse=True), sorted(CONTEXTS)], orders


def test_a_row_found_by_its_text_goes_on_reading_it(contexts):
    """An application may write other text into a row it has, rather than replace the row.

    Linguist counts what is translated in the row itself, so the first context found by "0/1" is
    not that one any more once its message is done: it is the next one that still reads it.
    """
    order = _order(contexts)
    untouched = contexts.item("0/1").first
    untouched.click()
    assert _picked(contexts) == [order[0]]
    contexts.press("Ctrl+Return")                      # its message is done
    assert contexts.cell(0, "Items").text == "1/1", "control: the row reads something else now"

    contexts.item(order[-1]).click()
    untouched.click()
    assert _picked(contexts) == [order[1]]


def test_a_row_is_all_of_its_cells_and_pictured_alone(contexts):
    """A row's geometry and picture take in every column, a cell's one, and neither the view."""
    at = _order(contexts).index("Mango")
    row = contexts.item("Mango")
    cells = [contexts.cell(at, column) for column in range(len(contexts.headers()))]
    widths = [cell.geometry[2] for cell in cells]
    assert row.geometry[2] == sum(widths) > max(widths), (row.geometry, widths)

    scale = _size(contexts.screenshot())[0] / contexts.geometry[2]
    for item in (row, contexts.cell(at, "Context")):
        expected = tuple(side * scale for side in item.geometry[2:])
        assert _size(item.screenshot()) == pytest.approx(expected, abs=1)
    assert row.screenshot() != contexts.item("Apple").screenshot()


def test_a_row_is_reached_through_a_column_that_shows(contexts):
    """Linguist hides the column its rows start with, and a click on a row went nowhere."""
    assert contexts.cell(2, 0).geometry[2] == 0, "control: the first column is hidden"
    contexts.row(index=2).click()
    assert _picked(contexts) == [_order(contexts)[2]]

    apple = contexts.item("Apple")
    contexts.invoke("hideColumn", contexts.headers().index("Context"))
    apple.click()
    assert _picked(contexts) == ["Apple"], "the column it was found in is hidden, the row is not"

    why = refusal(lambda: contexts.cell(3, 0).click(timeout=0))
    assert isinstance(why, NotActionableError) and "hidden" in str(why), repr(why)
    assert _picked(contexts) == ["Apple"]


def test_keys_at_a_row_that_is_not_the_current_one_are_refused(contexts):
    """A view gives keys to its current row, so those aimed at another row were that one's."""
    order = _order(contexts)
    first, last = contexts.row(index=0), contexts.item(order[-1])
    first.click()
    for aimed in (last, contexts.cell(len(order) - 1, "Context"), contexts.cell(0, "Items")):
        for keys in (lambda at=aimed: at.press("Down", timeout=0),
                     lambda at=aimed: at.type("x", timeout=0)):
            why = refusal(keys)
            assert isinstance(why, NotActionableError) and order[0] in str(why), repr(why)
    assert _picked(contexts) == [order[0]], "keys that were refused still moved something"

    last.click()
    last.press("Up")
    assert _picked(contexts) == [order[-2]]


def test_a_header_is_clicked_by_its_caption(contexts):
    orders = []
    for _ in range(2):
        contexts.click_header("Context")
        orders.append(_order(contexts))
    assert sorted(orders) == [sorted(CONTEXTS), sorted(CONTEXTS, reverse=True)]

    hidden = refusal(lambda: contexts.click_header(0, timeout=0))
    assert isinstance(hidden, NotActionableError) and "hidden" in str(hidden), repr(hidden)
    unknown = refusal(lambda: contexts.click_header("Contxt", timeout=0))
    assert isinstance(unknown, ObjectNotFoundError) and "Context" in str(unknown), repr(unknown)


# ------------------------------------------------------------------ a view of one branch


@pytest.fixture
def strings(driver, qt_tool, tmp_path):
    """Linguist's list of the texts in one context, and what its editor shows of the chosen one.

    One model holds the texts of every context, and the list is told which branch of it to show.
    """
    source = _translations(tmp_path / "menu.ts", {"Toolbar": ["Cancel", "Retry"],
                                                  "Menu": ["Open", "Close", "Save"]})
    app = driver.launch(str(qt_tool("linguist")), args=[str(source)], timeout=90.0)
    app.wait_for_idle(timeout=30.0)
    main = next(w for w in app.windows if "Linguist" in w.title)
    main.locator("QTreeView:visible").first.item("Menu").click()     # as in `contexts`
    yield (main.locator("QDockWidget#StringsDockWidget QTreeView"),
           lambda: main.locator("MessageEditor FormatTextEdit:visible").first["plainText"])
    app.kill()      # as above


def test_a_view_of_one_branch_counts_from_what_it_shows(strings):
    """Rows were counted from the top of the model, so row 0 was a context, not a text."""
    view, chosen = strings
    assert [row["Source text"] for row in view.to_records()] == ["Open", "Close", "Save"]
    assert view.cell(1, "Source text").text == "Close"
    for row, text in ((view.row(index=2), "Save"), (view.item("Open"), "Open")):
        row.click()
        assert row.cell("Source text").text == chosen() == text
    view.select_item(row=1)
    assert chosen() == "Close"
    why = refusal(lambda: view.item("Cancel").resolve(timeout=0))
    assert isinstance(why, ObjectNotFoundError), "that one is in the context which is not shown"


@pytest.fixture
def files(driver, qt_tool, tmp_path):
    """The list in Qt's own file dialog, showing a folder with two files."""
    for name in ("one.ts", "two.ts"):
        _translations(tmp_path / name, {"Main": ["Hello"]})
    qt_dialogs = ({"QT_QPA_PLATFORM": "windows:dialogs=none"} if sys.platform == "win32"
                  else {"XDG_CURRENT_DESKTOP": "X-Generic"})
    app = driver.launch(str(qt_tool("linguist")), env=qt_dialogs, timeout=90.0)
    app.wait_for_idle(timeout=30.0)
    main = next(w for w in app.windows if "Linguist" in w.title)
    main.menu("File > Open...").trigger()
    dialog = app.wait_for_window(title="Open Translation Files", timeout=20.0)
    name = dialog.locator("QLineEdit#fileNameEdit")
    name.fill(str(tmp_path))
    name.press("Return")
    yield dialog.locator("QTreeView#treeView"), name
    app.kill()


def test_a_file_dialog_lists_the_folder_it_shows(files):
    """Its list is a view of the whole disk, and gave the drives for the files in the folder."""
    view, name = files
    wait_until(lambda: _captions(view) == ["one.ts", "two.ts"], timeout=10.0,
               description=f"the two files; it lists {_captions(view)[:5]}")
    view.row(has_text="two").click()
    expect(name).to_have_text("two.ts")


def test_a_file_that_is_not_there_is_not_looked_for_everywhere(files):
    """Looking for it loaded one folder of the disk after the other, for minutes at a time."""
    view, _ = files
    view.item("two.ts").resolve()
    began = time.monotonic()
    missing = view.item("three.ts")
    assert isinstance(refusal(lambda: missing.resolve(timeout=1.0)), ObjectNotFoundError)
    assert time.monotonic() - began < 6


# ------------------------------------------------------------------ a branch that is closed


def test_looking_for_a_row_does_not_open_its_branch(form):
    """So a test changed what it was looking at, and nothing in a closed branch was ever hidden."""
    tree = form.locator("#tree")

    def shown() -> bool:
        top = tree.accessible(depth=1)["root"]["children"]
        return "leaf" in [child["name"] for child in top]

    leaf = tree.item("leaf")
    assert leaf.exists and leaf.text == "leaf" and leaf.cell("Amount").text == "4"
    assert not leaf.is_visible
    expect(leaf).to_be_hidden()
    assert not shown()

    leaf.click()
    assert shown() and leaf.is_visible, "control: a click has to be able to reach it"


def test_a_cell_is_edited_in_place(form):
    """As the plugin's recipe has it: the text goes to the editor that the double click opens."""
    tree = form.locator("#tree")
    cell = tree.item("leaf").cell("Name [2]")
    assert cell.text == "Blatt"

    cell.double_click()
    tree.locator("QLineEdit:visible").type("<Ctrl+A>Laub<Return>")
    expect(cell).to_have_text("Laub")
    expect(tree.locator("QLineEdit:visible")).to_have_count(0)


def test_typing_goes_on_in_the_view_when_its_editor_has_closed(form):
    """The Return ends the editing, and the keys after it were refused with the editor gone."""
    tree = form.locator("#tree")
    cell = tree.item("leaf").cell("Name [2]")
    cell.double_click()
    tree.locator("QLineEdit:visible").type("<Ctrl+A>Laub<Return><F2><Ctrl+A>Zweig<Return>")
    expect(cell).to_have_text("Zweig")


def test_a_cell_that_is_being_edited_takes_the_keys(form):
    """The view took them, which closed the editor, and then looked for a row that reads so."""
    tree = form.locator("#tree")
    leaf = tree.item("leaf")
    cell, editor = leaf.cell("Name [2]"), tree.locator("QLineEdit:visible")
    why = refusal(lambda: cell.fill("Laub", timeout=0))
    assert isinstance(why, NotActionableError) and "double-click" in str(why), repr(why)

    cell.double_click()
    for beside in (tree.row(index=0), leaf.cell("Name")):
        assert isinstance(refusal(lambda at=beside: at.type("x", timeout=0)), NotActionableError)
    cell.press("Ctrl+A")
    cell.type("Laub")
    assert editor.text == "Laub" and cell.text == "Blatt", "control: it is not entered yet"
    leaf.press("Return")
    expect(cell).to_have_text("Laub")
    expect(editor).to_have_count(0)

    cell.double_click()
    cell.fill("Nadel")
    cell.press("Return")
    expect(cell).to_have_text("Nadel")


def test_a_row_has_nothing_to_read_or_call_by_name(form):
    """Its view answered for it: ``row["enabled"]`` was the view's, ``row.invoke("clear")`` too."""
    tree = form.locator("#tree")

    def uses(item):
        return (lambda: item["enabled"], lambda: item.__setitem__("toolTip", "of a row"),
                item.properties, item.methods, item.accessible,
                lambda: item.invoke("clear"), lambda: item.call_native("none", "none", ""),
                lambda: item.wait_for_signal("clicked", timeout=0.5))

    for use in (*uses(tree.row("in part")), *uses(tree.cell(0, "Amount"))):
        why = refusal(use)
        assert isinstance(why, UnsupportedOperationError) and "its view" in str(why), repr(why)
    assert tree["toolTip"] == "" and len(_captions(tree)) == 3, "it was done to the view"


def test_above_a_row_is_the_view_it_is_in(form):
    """It was whatever the view itself is in, so nothing led from a row to its view."""
    tree = form.locator("#tree")
    leaf, view = tree.item("leaf"), tree.resolve()
    for item in (leaf, leaf.cell("Amount"), tree.row(index=0)):
        assert item.parent().resolve() == view
        assert item.ancestor("QTreeView").resolve() == view
    assert leaf.parent().ancestor("QWidget").resolve() == tree.ancestor("QWidget").resolve() != view

    with pytest.raises(ObjectNotFoundError, match="a row of QTreeWidget.*QTreeWidget -> "):
        leaf.ancestor("QTableView")


def test_two_rows_that_read_the_same_are_told_apart(fields):
    """The first of them was taken, by locators and by ``select_item()``, and nothing said so."""
    fruit = fields.locator("#fruit")
    apple, pie = fruit.item("Apple"), fruit.row("Apple")
    assert (apple.count, pie.count, fruit.item("Pear").count) == (2, 3, 0)
    for use, which in ((lambda: apple.click(timeout=0), "read 'Apple': row 0 ('Apple') and row 3"),
                       (lambda: apple.resolve(timeout=0), "row 0 ('Apple') and row 3 ('Apple')"),
                       (lambda: fruit.select_item("Apple", timeout=0), "read 'Apple': row 0"),
                       (lambda: pie.click(timeout=0), "contain 'Apple': row 0 ('Apple'), "
                                                      "row 1 ('Apple pie') and row 3 ('Apple')")):
        why = refusal(use)
        assert isinstance(why, AmbiguousSelectorError) and which in str(why), repr(why)
    assert fruit["currentRow"] == -1, "a call that was refused still selected something"

    for row, place in ((apple.first, 0), (apple.last, 3), (apple.nth(1), 3), (pie.nth(1), 1),
                       (apple.all()[1], 3), (pie.nth(-1), 3)):
        row.click()
        assert fruit["currentRow"] == place, repr(row)
    assert [row.text for row in pie.all()] == ["Apple", "Apple pie", "Apple"]
    assert isinstance(refusal(lambda: apple.nth(2).click(timeout=0)), ObjectNotFoundError)


def test_a_row_that_cannot_be_selected_is_refused(fields):
    """It was clicked, nothing came of that, and ``select_item()`` reported success."""
    fruit = fields.locator("#fruit")
    fruit["selectionMode"] = 0                  # QAbstractItemView::NoSelection
    for mode in ("native", "synthetic"):
        why = refusal(lambda m=mode: fruit.select_item("Banana", mode=m, timeout=0))
        assert isinstance(why, NotActionableError) and "nothing be selected" in str(why), repr(why)
    assert fruit["currentRow"] == -1
    fruit.item("Banana").click()                # which is still a click, as a person's is
    assert fruit["currentRow"] == 2


def test_two_columns_of_one_name_are_told_apart(form):
    """The second one replaced the first in ``to_records()``, and no name led to it."""
    tree = form.locator("#tree")
    assert tree.headers() == ["Name", "Amount", "Name [2]"]
    assert tree.to_records(max_rows=1) == [{"Name": "in part", "Amount": "1",
                                            "Name [2]": "teilweise"}]
    assert tree.cell(0, "Name").text == "in part"
    assert tree.row("branch").cell("Name [2]").text == "Zweig"


# ------------------------------------------------------------------ a cell wider than its view


@pytest.fixture
def inspector(driver, qt_tool):
    """Designer's object inspector, showing a new dialog: one row, with columns to resize."""
    app = driver.launch(str(qt_tool("designer")), timeout=90.0)
    form = app.wait_for_window(title="New Form", timeout=60.0)
    form.locator("QPushButton[text='Create']").click()
    app.wait_for_idle(timeout=30.0)
    main = next(w for w in app.windows if w.title.endswith("Designer"))
    yield main.locator("QDockWidget[windowTitle='Object Inspector'] QTreeView").first
    app.kill()      # as above: the next start should not find the column this wide


def test_a_click_lands_on_the_part_of_a_cell_that_shows(inspector):
    """The middle of a cell wider than its view is outside the view, on whatever is beside it."""
    header, cell = inspector.locator("QHeaderView").first, inspector.cell(0, 0)
    x, _, width, _ = cell.geometry
    edge, view_width = x + width - 1, inspector.geometry[2]
    call = inspector._session.call
    call(Cmd.DRAG, {"handle": header.resolve(), "from_pos": [edge, 5],
                    "to_pos": [edge + 3 * view_width, 5]})
    assert cell.geometry[2] > 2 * view_width, "control: the column has not become wider"
    for item in (cell, inspector.row(index=0)):
        clicked, _ = call(Cmd.CLICK, {"handle": item.resolve(), "button": "left"})["pos"]
        assert 0 <= clicked < view_width, f"clicked at x={clicked} in a view {view_width} wide"


# ------------------------------------------------------------------ rows of different heights


def test_a_row_below_the_edge_of_its_tree_is_scrolled_to(widget_box):
    """A tree counts at its end how many rows it has room for, and the first ones may be higher.

    It then takes a row just below its edge for one that shows, and does not scroll. Clicking that
    one was refused, for a point nobody had named, and select_item() clicked outside the view and
    reported success. Libero's Catalog did this with two cores of 266.
    """
    first, third = widget_box.row(index=0), widget_box.row(index=2)
    inside = third.locator("qdesigner_internal::WidgetBoxCategoryListView")
    viewport = widget_box.locator("QWidget#qt_scrollarea_viewport").first
    widget_box.invoke("collapseAll")
    for i in range(3):                          # what is inside these is higher than a row
        widget_box.row(index=i).click()
    begins = third.geometry[1]
    widget_box["verticalScrollMode"] = 0        # by rows, as a tree does unless told otherwise
    widget_box["maximumHeight"] = begins - 2
    wait_until(lambda: viewport.geometry[3] < begins, timeout=10.0, description="the box to shrink")

    for click in (third.click, lambda: widget_box.select_item(row=2)):
        assert first.geometry[1] == 0, "control: it is scrolled back to its first row"
        _, y, _, height = third.geometry
        assert 0 <= y and y + height <= viewport.geometry[3], (y, height, viewport.geometry)
        assert first.geometry[1] == 0
        was_open = inside.is_visible
        click()                                 # opens the group, or closes it
        assert inside.is_visible != was_open, "the click went somewhere else"


# ------------------------------------------------------------------ widgets inside rows


def test_a_row_is_searched_for_the_widgets_in_it(widget_box):
    """A search chained off a row used to find what every other row holds as well."""
    lists = "qdesigner_internal::WidgetBoxCategoryListView"
    every = {found.resolve() for found in widget_box.locator(lists).all()}
    assert len(every) > 1, "control: other categories have a list of their own"

    first, second = (widget_box.row(index=i).locator(lists) for i in range(2))
    assert first.count == second.count == 1
    assert first.resolve() != second.resolve()
    assert {first.resolve(), second.resolve()} <= every
