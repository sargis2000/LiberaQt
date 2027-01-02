"""The widget-level library, driven through Libero's own dialogs and cancelled every time.

Everything a test does to a widget -- fill and type, choose, check, read a table, assert, wait for
a signal, and the errors that say why something cannot be done -- against Libero SoC 2026.1
(Qt 5.15, MSVC, 32-bit), the ABI the Qt suites cannot reach. Three dialogs carry it, each opened
and cancelled, so nothing is written:

* **Project > New Project**, a ``QWizard``. Page 1: two ``QLineEdit``s, a ``QTextEdit``, a
  ``QComboBox`` (Verilog/VHDL) and a ``QCheckBox``, with *Next* disabled until a name is given.
  Page 2: six filter combos, a part search field and ``Selpartui::CustomizedTreeView#partView``,
  25 columns of devices. Every page exists from the start, hidden until shown: 17 combos, 1
  visible on page 1.
* **Project > Preferences...**, a navigation tree over nine pages of check and radio buttons.
* **Project > Tool Profiles...**, a ``QTableWidget`` of tool profiles and icon-only buttons
  known only by their tooltips.

Measured behaviour the assertions rest on:

* **Real ambiguity, three kinds.** Tool Profiles has six ``QTableWidget#profilesTable`` widgets,
  one per stacked page, five hidden; the device page shows two tree views with the same headers;
  page 1 has two line edits. Each is resolved with ``:visible`` or an objectName.
* **fill() writes, typing edits.** The part search filters on Qt's user-edit signal, which a
  written text does not emit: after typing ``TQ144``, ``fill("")`` empties the field and leaves
  the eight-row filter in place. Clearing it takes keys.
* **Reset filters keeps the family.** It sets die, package and the rest back to "All" and leaves
  IGLOO2 chosen.
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from libero_ui import LiberoApp, root_cause  # noqa: E402

from liberaqt import (  # noqa: E402
    AmbiguousSelectorError,
    InvalidSelectorError,
    LiberaQt,
    LiberaQtTimeoutError,
    NotActionableError,
    ObjectNotFoundError,
    UnsupportedOperationError,
    expect,
)
from liberaqt.waits import wait_until  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _asked_for_by_path(request):
    """Refuse to launch Libero unless the live-suite gate let this file through."""
    consented = getattr(request.config, "_liberaqt_live_consent", frozenset())
    if Path(request.node.path).resolve() not in consented:
        pytest.skip("Libero runs only when asked for by path: pytest tests/e2e/libero")


@pytest.fixture(scope="module")
def libero():
    with LiberaQt(default_timeout=20.0) as lq:
        yield LiberoApp.launch(lq)


def _cancel(libero, dlg) -> None:
    """Cancel a dialog and prove it left nothing behind."""
    if dlg.exists:
        dlg.locator("QPushButton[text='Cancel']:visible").click()
    wait_until(lambda: not dlg.exists, timeout=15.0, description="the dialog to close")
    assert ".prjx" not in libero.main.title, "cancelling opened a project"


def _open(libero, path: str, title: str):
    libero.main.menu(path).trigger()
    return libero.app.wait_for_window(title=title, timeout=30.0)


@pytest.fixture
def wizard(libero):
    """Page 1 of the New Project wizard; cancelled afterwards."""
    dlg = _open(libero, "Project > New Project", "New project")
    yield dlg
    _cancel(libero, dlg)


@pytest.fixture
def devices(libero, wizard):
    """Page 2 of the wizard, its part list filled."""
    wizard.obj("wizard.project_name").fill("lqt_never_created")
    wizard.obj("wizard.next").click()
    wizard.obj("wizard.part_list").item("M2S005-1TQ144").resolve(timeout=60.0)
    return wizard


# ------------------------------------------------------------------ text


def test_fill_writes_and_typing_edits(wizard):
    name = wizard.obj("wizard.project_name")
    name.fill("lqt_fill")
    expect(name).to_have_text("lqt_fill")

    name.click()
    name.press("End")
    name.type("_x")
    expect(name).to_have_text("lqt_fill_x")
    name.type("<Ctrl+A>abc")                    # a chord inside the text replaces the selection
    expect(name).to_have_text("abc")
    expect(name).not_.to_have_text("lqt_fill_x")


def test_text_assertions_and_attribute_operators(wizard):
    name = wizard.obj("wizard.project_name")
    name.fill("lqt_ops_42")
    expect(name).to_contain_text("ops")
    expect(name).to_match_text(r"^lqt_\w+_\d+$")
    expect(name).to_have_property("text", "lqt_ops_42")

    field = "QLineEdit#projectNamelineEdit"
    for operator, value in (("=", "lqt_ops_42"), ("^=", "lqt_o"), ("$=", "_42"), ("*=", "ops_4"),
                            ("~=", r"^lqt_o.s_\d+$"), ("!=", "something else")):
        assert wizard.locator(f"{field}[text{operator}'{value}']").count == 1, operator
    for operator, value in (("=", "lqt"), ("^=", "ops"), ("$=", "lqt"), ("*=", "nope"),
                            ("~=", r"^\d"), ("!=", "lqt_ops_42")):
        assert wizard.locator(f"{field}[text{operator}'{value}']").count == 0, operator


def test_focused_is_the_field_typing_goes_to(wizard):
    """:focused read a property no Qt class has, so it matched nothing at all."""
    name, location = wizard.obj("wizard.project_name"), wizard.obj("wizard.project_location")
    location.click()
    expect(wizard.locator("QLineEdit:focused")).to_have_count(1)
    assert wizard.locator("QLineEdit:focused").first.object_name == "projLocationLineEdit"
    name.click()
    assert wizard.locator("QLineEdit:focused").first.object_name == "projectNamelineEdit"
    assert wizard.locator(type="QLineEdit", focused=True).count == 1


def test_has_not_keeps_what_does_not_contain(devices):
    """filter(has_not=...) was dropped on the way to the agent and matched everything."""
    groups = devices.locator("QGroupBox:visible")
    with_family = groups.filter(has="QComboBox#familyComboBox")
    without_family = groups.filter(has_not="QComboBox#familyComboBox")
    assert with_family.count == 1
    assert without_family.count == groups.count - 1
    assert with_family.first.resolve() not in {g.resolve() for g in without_family.all()}


def test_a_text_edit_keeps_its_lines(wizard):
    description = wizard.locator("QTextEdit#descriptionTextEdit")
    description.fill("line one\nline two")
    assert description["plainText"] == "line one\nline two"
    expect(description).to_contain_text("line two")
    description.click()
    description.type("<Ctrl+End>\nline three")
    assert description["plainText"].splitlines() == ["line one", "line two", "line three"]


def test_properties_methods_and_invoke(wizard):
    name = wizard.obj("wizard.project_name")
    assert name.class_name == "QLineEdit" and name.object_name == "projectNamelineEdit"
    names = {p["name"] for p in name.properties()}
    assert {"text", "readOnly", "maxLength", "placeholderText"} <= names
    assert {p["name"] for p in name.properties(declared_only=True)} <= names

    name["text"] = "lqt_property"
    expect(name).to_have_text("lqt_property")
    assert "clear" in {m["name"] for m in name.methods(callable_only=True)}
    name.invoke("clear")
    expect(name).to_have_text("")


def test_accessibility_describes_the_field(wizard):
    tree = wizard.obj("wizard.project_name").accessible(depth=0)
    assert tree["supported"]
    assert tree["root"]["role"] == 42, tree["root"]             # QAccessible::EditableText
    assert "SetFocus" in tree["root"]["actions"]


# ------------------------------------------------------------------ state


def test_next_waits_for_a_name(wizard):
    name, next_ = wizard.obj("wizard.project_name"), wizard.obj("wizard.next")
    expect(next_).to_be_disabled()
    expect(next_).not_.to_be_enabled()
    assert wizard.locator("QPushButton[text='Next >']:enabled").count == 0

    with pytest.raises(LiberaQtTimeoutError) as excinfo:
        next_.click(timeout=1.0)
    cause = root_cause(excinfo.value)
    assert isinstance(cause, NotActionableError) and "disabled" in str(cause), cause

    name.fill("lqt_named")
    expect(next_).to_be_enabled()
    assert wizard.locator("QPushButton[text='Next >']:enabled").count == 1
    name.fill("")
    expect(next_).to_be_disabled()


def test_a_checkbox_checks_and_unchecks(wizard):
    box = wizard.locator("QCheckBox#enableblockCheckBox")
    assert not box.is_checked
    box.check()
    expect(box).to_be_checked()
    assert wizard.locator("QCheckBox:checked").count == 1
    assert wizard.locator(type="QCheckBox", checked=True).count == 1     # the keyword form
    box.uncheck()
    expect(box).to_be_checked(False)
    expect(box).not_.to_be_checked()
    box.set_checked(True, mode="synthetic")
    assert box.is_checked
    box.set_checked(False)
    assert wizard.locator("QCheckBox:checked").count == 0


def test_a_combo_lists_and_chooses(wizard):
    combo = wizard.locator("QComboBox#languageComboBox")
    assert combo.options() == ["Verilog", "VHDL"]
    combo.select_option("VHDL")
    expect(combo).to_have_text("VHDL")
    assert combo["currentIndex"] == 1
    combo.select_option(index=0)
    expect(combo).to_have_text("Verilog")
    combo.select_option("VHDL", mode="synthetic")
    expect(combo).to_have_text("VHDL")

    with pytest.raises(LiberaQtTimeoutError) as excinfo:
        combo.select_option("SystemC", timeout=1.0)
    assert "Verilog" in str(root_cause(excinfo.value)), "the refusal should list the options"


def test_hidden_pages_exist_but_are_not_visible(wizard):
    search = wizard.locator("QLineEdit#searchLineEdit")      # on page 2
    expect(search).to_exist()
    expect(search).to_be_hidden()
    expect(wizard.obj("wizard.project_name")).to_be_visible()
    expect(wizard.locator("QComboBox:visible")).to_have_count(1)
    expect(wizard.locator("QComboBox")).to_have_count(17)
    expect(wizard.locator("QLineEdit#noSuchField")).not_.to_exist()
    assert not wizard.locator("QLineEdit#noSuchField").exists


# ------------------------------------------------------------------ signals


def test_a_signal_fired_during_the_wait_is_caught(wizard):
    combo = wizard.locator("QComboBox#languageComboBox")
    outcome: dict = {}

    def wait():
        try:
            combo.wait_for_signal("currentIndexChanged", timeout=15.0)
            outcome["ok"] = True
        except Exception as exc:  # noqa: BLE001 - reported below
            outcome["error"] = exc

    waiter = threading.Thread(target=wait)
    waiter.start()
    time.sleep(1.0)                                  # the connection is made before the change
    combo.select_option("VHDL")
    waiter.join(timeout=20.0)
    assert outcome.get("ok"), outcome


def test_a_signal_that_never_fires_times_out(wizard):
    combo = wizard.locator("QComboBox#languageComboBox")
    started = time.monotonic()
    with pytest.raises(LiberaQtTimeoutError):
        combo.wait_for_signal("currentIndexChanged", timeout=1.0)
    assert time.monotonic() - started < 5.0


def test_an_unknown_signal_is_named(wizard):
    with pytest.raises(UnsupportedOperationError) as excinfo:
        wizard.locator("QComboBox#languageComboBox").wait_for_signal("noSuchSignal", timeout=1.0)
    assert "currentIndexChanged" in str(excinfo.value), "the refusal should list the signals"


# ------------------------------------------------------------------ errors


def test_an_ambiguous_locator_lists_its_matches(wizard):
    with pytest.raises(LiberaQtTimeoutError) as excinfo:
        wizard.locator("QLineEdit:visible").click(timeout=1.0)
    cause = root_cause(excinfo.value)
    assert isinstance(cause, AmbiguousSelectorError), cause
    assert "projectNamelineEdit" in str(cause) and "projLocationLineEdit" in str(cause)


def test_a_near_miss_is_offered_for_a_typo(wizard):
    with pytest.raises(LiberaQtTimeoutError) as excinfo:
        wizard.locator("QLineEdit#projectNameLineEdit").resolve(timeout=0.5)   # 'L' not 'l'
    cause = root_cause(excinfo.value)
    assert isinstance(cause, ObjectNotFoundError), cause
    assert "projectNamelineEdit" in str(cause), f"no near miss offered: {cause}"


def test_a_malformed_selector_is_refused_at_once(wizard):
    with pytest.raises(InvalidSelectorError):
        wizard.locator("QLineEdit[text=")


def test_asking_a_widget_for_what_it_does_not_have_is_unsupported(wizard):
    name = wizard.obj("wizard.project_name")
    with pytest.raises(UnsupportedOperationError):
        name.options()
    with pytest.raises(UnsupportedOperationError):
        name.links()


def test_a_closed_dialog_no_longer_exists(libero):
    dlg = _open(libero, "Project > New Project", "New project")
    name = dlg.obj("wizard.project_name")
    assert name.exists
    _cancel(libero, dlg)
    assert not dlg.exists
    assert not name.exists


# ------------------------------------------------------------------ the device table


def test_the_part_table_reads_as_records(devices):
    parts = devices.obj("wizard.part_list")
    assert parts.headers()[:4] == ["Part Number", "4LUT", "DFF", "User I/Os"]
    records = parts.to_records(max_rows=5)
    assert len(records) == 5
    assert all(r["Part Number"].startswith("M2S") for r in records), records
    # Two parts contain this name: the industrial one is the same with an I at the end.
    assert parts.row(has_text="M2S005-1TQ144").first.text == "M2S005-1TQ144"
    assert parts.row(has_text="M2S005-1TQ144I").text == "M2S005-1TQ144I"
    assert parts.cell(0, "Part Number").text == records[0]["Part Number"]
    assert parts.cell(0, "4LUT").text == records[0]["4LUT"]
    assert parts.item("M2S005-1TQ144").text == "M2S005-1TQ144"
    parts.select_item(text="M2S005-1TQ144")


def test_two_views_share_the_headers_so_the_name_decides(devices):
    assert devices.locator("QTreeView:visible").count == 2
    assert devices.locator("QTreeView#partView").count == 1


def test_a_family_filter_changes_the_parts_and_dies(devices):
    family = devices.locator("QComboBox#familyComboBox")
    die = devices.locator("QComboBox#dieComboBox")
    parts = devices.obj("wizard.part_list")
    assert family.options() == ["SmartFusion2", "IGLOO2", "RTG4", "PolarFire", "PolarFireSoC"]
    family.select_option("IGLOO2")
    wait_until(lambda: parts.to_records(max_rows=1)[0]["Part Number"].startswith("M2GL"),
               timeout=15.0, description="IGLOO2 parts")
    assert die.options()[:2] == ["All", "M2GL005"]

    package = devices.locator("QComboBox#packageComboBox")
    package.select_option(index=2)
    expect(package).not_.to_have_text("All")
    devices.locator("QPushButton#clearFilterButton").click()
    expect(package).to_have_text("All")
    expect(die).to_have_text("All")
    expect(family).to_have_text("IGLOO2")          # Reset filters keeps the family


def test_typing_filters_and_fill_does_not(devices):
    parts = devices.obj("wizard.part_list")
    search = devices.locator("QLineEdit#searchLineEdit")
    everything = len(parts.to_records())
    search.click()
    search.type("TQ144")
    wait_until(lambda: len(parts.to_records()) < everything, timeout=15.0,
               description="the search to filter")
    filtered = parts.to_records()
    assert filtered and all("TQ144" in r["Part Number"] for r in filtered), filtered

    search.fill("")                                  # written, not typed: no user-edit signal
    time.sleep(1.0)
    assert len(parts.to_records()) == len(filtered), "fill() was expected not to refilter"
    search.click()
    search.type("x<Backspace>")                      # an edit, ending empty, refilters
    wait_until(lambda: len(parts.to_records()) == everything, timeout=15.0,
               description="the search to clear")


def test_the_wheel_scrolls_the_part_table(devices):
    parts = devices.obj("wizard.part_list")
    horizontal = devices.locator("QTreeView#partView QScrollBar:visible").first
    assert horizontal["maximum"] > 0
    before = horizontal["value"]
    parts.wheel(dx=3)                                # notches; positive scrolls right
    wait_until(lambda: horizontal["value"] != before, timeout=5.0,
               description="the table to scroll sideways")


def test_low_level_mouse_and_wheel_in_window_coordinates(devices):
    parts = devices.obj("wizard.part_list")
    horizontal = devices.locator("QTreeView#partView QScrollBar:visible").first
    rect = parts.accessible(depth=0)["root"]["rect"]           # screen coordinates
    x0, y0 = _window_origin(devices)
    x, y = rect[0] - x0 + rect[2] // 2, rect[1] - y0 + rect[3] // 2
    before = horizontal["value"]
    devices.mouse.wheel(x, y, dx=3)
    wait_until(lambda: horizontal["value"] != before, timeout=5.0,
               description="the table to scroll from a window-level wheel")


# ------------------------------------------------------------------ mouse and keys, low level


def _window_origin(dlg) -> tuple[int, int]:
    """Where the window's client area is on screen, read from its own accessible rectangle."""
    rect = dlg.accessible(depth=0)["root"]["rect"]
    return rect[0], rect[1]


def test_window_level_keys_hold_a_modifier_down(wizard):
    name = wizard.obj("wizard.project_name")
    name.fill("lqtmouse")
    name.click()
    wizard.keyboard.press("End")
    wizard.keyboard.down("Shift")
    wizard.keyboard.press("Left", count=3)          # Shift held: selects "use"
    wizard.keyboard.up("Shift")
    wizard.keyboard.type("XYZ")
    expect(name).to_have_text("lqtmoXYZ")


def test_window_level_mouse_click_lands_where_aimed(wizard):
    name = wizard.obj("wizard.project_name")
    location = wizard.obj("wizard.project_location")
    location.click()                                  # focus elsewhere first
    rect = name.accessible(depth=0)["root"]["rect"]
    x0, y0 = _window_origin(wizard)
    wizard.mouse.click(rect[0] - x0 + rect[2] // 2, rect[1] - y0 + rect[3] // 2)
    wizard.keyboard.type("lqt_clicked")
    expect(name).to_have_text("lqt_clicked")


def test_window_level_drag_selects_text(wizard):
    name = wizard.obj("wizard.project_name")
    name.fill("lqt_dragged_over")
    rect = name.accessible(depth=0)["root"]["rect"]
    x0, y0 = _window_origin(wizard)
    left, mid_y = rect[0] - x0 + 3, rect[1] - y0 + rect[3] // 2
    right = rect[0] - x0 + rect[2] - 3
    wizard.mouse.move(left, mid_y)
    wizard.mouse.down()
    wizard.mouse.move(right, mid_y)
    wizard.mouse.up()
    wizard.keyboard.type("Q")                         # replaces the selection
    expect(name).to_have_text("Q")
    name.fill("lqt_dragged_again")
    wizard.mouse.drag((left, mid_y), (right, mid_y))
    wizard.keyboard.type("R")
    expect(name).to_have_text("R")


# ------------------------------------------------------------------ the window itself


def test_a_dialog_moves_resizes_and_reports_itself(wizard):
    expect(wizard).to_have_title("New project")
    wizard.activate()
    expect(wizard).to_be_active()
    assert wizard.is_active
    x, y, w, h = wizard.geometry                      # the client area
    frame_x, frame_y = wizard["pos"]                  # move() places the frame
    wizard.move(frame_x + 40, frame_y + 30)
    wait_until(lambda: wizard.geometry[:2] == (x + 40, y + 30), timeout=5.0,
               description="the dialog to move")
    assert wizard["pos"] == [frame_x + 40, frame_y + 30]
    wizard.resize(w + 60, h + 40)
    wait_until(lambda: wizard.geometry[2:] == (w + 60, h + 40), timeout=5.0,
               description="the dialog to resize")


def test_screenshots_and_highlight(wizard):
    whole = wizard.screenshot()
    field = wizard.obj("wizard.project_name").screenshot()
    assert whole.startswith(b"\x89PNG") and field.startswith(b"\x89PNG")
    assert len(field) < len(whole)
    wizard.obj("wizard.project_name").highlight(duration=0.2)


# ------------------------------------------------------------------ Preferences


@pytest.fixture
def preferences(libero):
    dlg = _open(libero, "Project > Preferences...", "Preferences")
    yield dlg
    _cancel(libero, dlg)


PAGES = ["Software update", "Log window", "Startup", "Internet Access", "Text editor", "IP Cores",
         "Design Flow", "License Options", "Proxy"]


def test_the_navigation_tree_switches_pages(preferences):
    tree = preferences.locator("QTreeView")
    assert [next(iter(r.values())) for r in tree.to_records()] == PAGES
    tree.select_item(text="Startup")
    expect(preferences.locator("QCheckBox[text^='Open the most recently used']")).to_be_visible()
    tree.select_item(text="Proxy")
    expect(preferences.locator("QCheckBox[text='Use a proxy server']")).to_be_visible()
    expect(preferences.locator("QCheckBox[text^='Open the most recently used']")).to_be_hidden()


def test_radio_buttons_are_exclusive_and_cancel_discards(libero, preferences):
    preferences.locator("QTreeView").select_item(text="Software update")
    auto, remind = (preferences.locator("QRadioButton#autoChoice"),
                    preferences.locator("QRadioButton#remindChoice"))
    original = remind.is_checked
    auto.check()
    expect(auto).to_be_checked()
    expect(remind).not_.to_be_checked()
    assert preferences.locator("QRadioButton:visible:checked").count == 1
    _cancel(libero, preferences)

    again = _open(libero, "Project > Preferences...", "Preferences")
    try:
        again.locator("QTreeView").select_item(text="Software update")
        assert again.locator("QRadioButton#remindChoice").is_checked == original, \
            "Cancel kept a change"
    finally:
        _cancel(libero, again)


# ------------------------------------------------------------------ Tool Profiles


@pytest.fixture
def profiles(libero):
    dlg = _open(libero, "Project > Tool Profiles...", "Tool Profiles")
    yield dlg
    if dlg.exists:
        dlg.locator("QPushButton#cancelButton:visible").click()
    wait_until(lambda: not dlg.exists, timeout=15.0, description="Tool Profiles to close")


def test_hidden_duplicates_are_ambiguous_until_narrowed(profiles):
    with pytest.raises(LiberaQtTimeoutError) as excinfo:
        profiles.locator("QTableView#profilesTable").resolve(timeout=0.5)
    cause = root_cause(excinfo.value)
    assert isinstance(cause, AmbiguousSelectorError) and "6 objects" in str(cause), cause
    assert profiles.locator("QTableView#profilesTable:visible").count == 1


def test_a_table_widget_reads_by_header(profiles):
    table = profiles.locator("QTableView#profilesTable:visible")
    assert table.headers() == ["Active", "1", "Name", "Path"]
    assert table.to_records()[0]["Name"] == "SoftConsole"
    assert table.cell(0, "Path").text == "eclipse.exe"
    assert table.row(has_text="SoftConsole").text == "SoftConsole"


def test_icon_buttons_are_found_by_tooltip(profiles):
    for tip in ("Add profile", "Edit selected profile", "Remove selected profile"):
        assert profiles.locator(f"QPushButton[toolTip='{tip}']:visible").count == 1, tip


def test_hovering_shows_the_tooltip(libero, profiles):
    """A tooltip is a window of its own; Qt may show a QRollEffect for its animation first."""
    with libero.app.expect_opened(kind="window", timeout=10.0):
        profiles.locator("QPushButton[toolTip='Add profile']:visible").hover()

    def tooltip():
        return next((w for w in libero.app.windows
                     if w.class_name == "QTipLabel" and w.text == "Add profile"), None)
    wait_until(lambda: tooltip() is not None, timeout=10.0, description="the Add profile tooltip")
