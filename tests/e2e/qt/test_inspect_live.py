"""What `liberaqt inspect` and `Window.inspect()` suggest, held to the engine that runs them.

A suggestion is only worth pasting if it finds its object, and keeps finding it. Measured on Qt
Assistant 6.7.3 before this was reworked, 113 rows of which:

* 20 were `QScrollBar:nth(0..19)`, the scroll bars of every scroll area, numbered across the
  window;
* the Index field was `QLineEdit:nth(0)` of five, and the address bar was suggested by the URL it
  showed;
* the search history buttons and the result pager were `QToolButton:nth(N)` though each has a
  tool tip, and a line edit's clear button was given "set an objectName" advice;
* Designer's New Form dialog was printed twice, the second time with every position counted
  across the main window.

Nothing here hardcodes a count: the tree depends on Qt version, window size and which docks are
open. Each test asserts a relationship, with a control that shows the thing it rules out exists.
"""

from __future__ import annotations

import subprocess
import sys
import time

import pytest

from liberaqt import LiberaQt
from liberaqt.errors import LiberaQtError
from liberaqt.session import ObjectMap
from liberaqt.suggest import QT_PRIVATE_CLASSES, walk


@pytest.fixture(scope="module")
def settled(win):
    """Assistant's main window, which may still be indexing its documentation.

    Indexing shows a label and a progress bar in the status bar and deletes both when it is
    done: Assistant 6.7.3 within a few seconds, 6.5.3 after more than a minute. Waiting for it
    cost that minute, so :func:`_wrong` passes over what has gone or changed instead.
    """
    return win


def _wrong(window, inspection) -> list[str]:
    """Suggestions that do not resolve to the object they were made for.

    An object that is gone since, or whose text has changed, is passed over: the application
    changed it, which says nothing about the suggestion.
    """
    wrong = []
    for item in inspection:
        try:
            got = window.locator(item.selector).resolve(timeout=0)
        except LiberaQtError as exc:
            got = f"{type(exc).__name__}"
        if got != item.node["handle"]:
            wrong.append((item, got))
    if not wrong:
        return []
    now = {node["handle"]: node for _, node in walk(window.tree())}
    return [f"{item.selector!r} -> {got} (wanted {item.node['handle']})" for item, got in wrong
            if item.node["handle"] in now and now[item.node["handle"]]["text"] == item.text]


def test_every_suggestion_resolves_to_the_object_it_was_made_for(settled):
    result = settled.inspect()
    assert len(result) > 20, f"inspect found almost nothing:\n{result}"
    assert not _wrong(settled, result)


def test_the_index_field_is_found_beneath_its_dock_not_by_position(settled):
    field = settled.locator("QDockWidget#IndexWindow QLineEdit").resolve()
    suggestion = next(s for s in settled.inspect() if s.node["handle"] == field)
    assert suggestion.unique and suggestion.scoped, suggestion
    assert ":nth(" not in suggestion.selector
    assert "IndexWindow" in suggestion.anchor
    assert settled.locator("QLineEdit").count > 1, "control: the field is not the only one"


def test_scroll_bars_and_qts_private_parts_are_left_out_unless_asked_for(settled):
    shown = settled.inspect()
    classes = {s.node["class"] for s in shown}
    assert "QScrollBar" not in classes
    assert not classes & QT_PRIVATE_CLASSES, classes & QT_PRIVATE_CLASSES
    assert shown.internal > 0

    everything = settled.inspect(include_internal=True)
    assert "QScrollBar" in {s.node["class"] for s in everything}, "control: there are some"
    assert len(everything) >= len(shown) + shown.internal


def test_no_suggestion_is_built_from_what_a_field_holds(settled):
    address = settled.locator("QToolBar#AddressToolBar QLineEdit")
    assert address.text.startswith("qthelp://"), "control: the address bar holds a URL"
    assert not [s.selector for s in settled.inspect() if "qthelp" in s.selector]


def test_a_tool_tip_tells_apart_buttons_that_have_nothing_else(settled):
    """Needs an agent that reports tool tips in object.tree; an older one fails here."""
    result = settled.inspect()
    by_tip = [s for s in result if s.by == "toolTip"]
    assert by_tip, "no suggestion uses a tool tip: is the agent older than this test?"
    for item in by_tip:
        assert settled.locator(item.selector).resolve(timeout=0) == item.node["handle"]
    previous = settled.locator("QToolButton[toolTip='Previous search']").resolve()
    assert any(s.node["handle"] == previous and s.by == "toolTip" for s in result)


def test_a_closed_menu_is_marked_hidden_and_the_menu_bar_is_not(settled):
    result = settled.inspect()
    file_menu = next(s for s in result if s.selector == "QMenu[text='File']")
    menu_bar = next(s for s in result if s.node["class"] == "QMenuBar")
    assert file_menu.hidden and "hidden" in file_menu.status
    assert not menu_bar.hidden


def test_a_dialog_opened_from_a_script_is_inspected_on_its_own(assistant, settled):
    """`liberaqt inspect` sees the windows open at startup; a dialog needs Window.inspect()."""
    settled.menu("Edit > Preferences...").trigger()
    dialog = assistant.wait_for_window(title="Preferences", timeout=10.0)
    try:
        result = dialog.inspect()
        assert len(result) > 10 and any(s.unique for s in result), str(result)
        assert not _wrong(dialog, result)

        main = settled.inspect()
        assert [n["handle"] for n in main.skipped] == [dialog.resolve()]
        assert "is a window of its own" in main.summary()
        inside = {s.node["handle"] for s in result}
        assert not inside & {s.node["handle"] for s in main}, "the dialog is in both tables"
    finally:
        dialog.keyboard.press("Escape")
        deadline = time.monotonic() + 10.0
        while (any(w.title == "Preferences" for w in assistant.windows)
               and time.monotonic() < deadline):
            time.sleep(0.2)
    assert not any(w.title == "Preferences" for w in assistant.windows), "it did not close"


# ------------------------------------------------------------------ Qt Designer

@pytest.fixture(scope="module")
def designer(qt_tool):
    """Qt Designer with its New Form dialog open, as it starts."""
    with LiberaQt(default_timeout=15.0) as lq:
        app = lq.launch(str(qt_tool("designer")), timeout=90.0)
        app.wait_for_window(title="New Form", timeout=60.0)
        app.wait_for_idle(timeout=30.0)
        yield app


def _main(app):
    return next(w for w in app.windows if w.title.endswith("Designer"))


def test_the_new_form_dialog_is_left_out_of_the_main_windows_table(designer):
    main = _main(designer)
    dialog = designer.window(title="New Form")

    result = main.inspect()

    assert [n["handle"] for n in result.skipped] == [dialog.resolve()]
    create = dialog.locator("QPushButton[text='Create']").resolve()
    assert create not in {s.node["handle"] for s in result}
    assert create in {s.node["handle"] for s in dialog.inspect()}
    assert not _wrong(main, result)


def test_a_field_is_found_by_its_placeholder(designer):
    """Designer's filter fields say "Filter" only as a placeholder; their text is empty."""
    main = _main(designer)
    result = main.inspect()
    fields = [s for s in result if "placeholderText='Filter'" in s.selector]
    assert fields, "no suggestion uses a placeholder: is the agent older than this test?"
    assert len(fields) > 1, "control: several, each told apart by where it is"
    for item in fields:
        assert item.by == "placeholderText" and item.unique
        assert main.locator(item.selector).resolve(timeout=0) == item.node["handle"]


def _cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "liberaqt.cli", *args], capture_output=True,
                          text=True, timeout=300.0)


def test_inspect_writes_an_object_map_that_validates(qt_tool, tmp_path):
    pytest.importorskip("yaml")
    exe = str(qt_tool("designer"))
    path = tmp_path / "designer.yaml"

    written = _cli("inspect", exe, "--map", str(path))
    assert written.returncode == 0, written.stdout[-500:] + written.stderr
    entries = len(list(ObjectMap.load(str(path)).items()))
    assert entries > 20, path.read_text(encoding="utf-8")[:500]
    assert f"wrote {entries} entries to" in written.stdout
    # Its first dialog opens a moment after the start, and Qt 6.12 is idle before that.
    assert "\nnew_form:" in path.read_text(encoding="utf-8")

    checked = _cli("inspect", exe, "--validate", str(path))
    assert checked.returncode == 0, checked.stdout[-1500:] + checked.stderr
    assert f"{entries}/{entries} entries resolve uniquely" in checked.stdout


def test_inspect_picks_a_window_and_filters_its_rows(qt_tool):
    result = _cli("inspect", str(qt_tool("designer")), "--window", "new form", "--grep", "create")
    assert result.returncode == 0, result.stdout[-500:] + result.stderr
    assert "<Window 'New Form'>" in result.stdout
    assert "Designer'>" not in result.stdout          # Qt 6.8 calls it "Qt Widgets Designer"
    assert "QPushButton[text='Create']" in result.stdout
    assert "rows mention 'create'" in result.stdout
