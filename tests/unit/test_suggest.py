"""Selector suggestion: ranking, verification, and the fallbacks.

No agent needed. Candidate generation is pure, and verification goes through a resolver callable
that these tests fake -- which is the whole reason it is a callable.

The trees are shaped after what ``liberaqt inspect`` printed for Qt Assistant and Qt Designer
before this was reworked: twenty scroll bars numbered across Assistant's window, its Index field
as ``QLineEdit:nth(0)`` of five, its address bar suggested by the URL it showed, its search
buttons only by position, and Designer's New Form dialog listed twice.
"""

import pytest

from liberaqt.session import ObjectMap
from liberaqt.suggest import (
    MAX_WIDTH,
    Suggestion,
    candidates,
    format_table,
    object_map,
    quote,
    suggest,
    suggest_all,
    summarize,
    walk,
)


def node(cls, name="", text="", handle="o1", children=None, **extra):
    return {"class": cls, "objectName": name, "text": text, "handle": handle,
            "children": children or [], **extra}


class FakeEngine:
    """Resolves selectors against a fixed mapping, recording what was asked."""

    def __init__(self, mapping):
        self.mapping = mapping
        self.asked = []

    def __call__(self, selector):
        self.asked.append(selector)
        return self.mapping.get(selector, [])


# ------------------------------------------------------------------ candidates

def test_objectname_outranks_text_outranks_type():
    assert candidates(node("QPushButton", name="okButton", text="OK")) == [
        "QPushButton#okButton",
        "QPushButton[text='OK']",
        "QPushButton",
    ]


def test_text_is_used_when_there_is_no_objectname():
    assert candidates(node("QLabel", text="User")) == ["QLabel[text='User']", "QLabel"]


def test_a_long_caption_is_offered_by_its_start():
    caption = "Show the documentation for the selected keyword in a new tab"
    assert candidates(node("QLabel", text=caption)) == [
        "QLabel[text^='Show the documentation for the selected']",
        "QLabel",
    ]


def test_a_start_too_short_to_tell_anything_apart_is_not_offered():
    assert candidates(node("QLabel", text="Hi " + "x" * 40)) == ["QLabel"]


def test_text_on_several_lines_is_not_offered():
    """Designer's property editor has a tool tip that is filled in once a form is open.

    "Object:" and "Class:" on two lines, offered collapsed, found nothing as soon as it was.
    """
    assert candidates(node("QLabel", text="two\nlines")) == ["QLabel"]
    assert candidates(node("QWidget", toolTip="Object: \nClass: ")) == ["QWidget"]


def test_rich_text_is_not_offered():
    assert candidates(node("QLabel", text="<img src=':/find.png'>")) == ["QLabel"]
    assert candidates(node("QLabel", text="<b>" + "word " * 20 + "</b>")) == ["QLabel"]


def test_whitespace_is_collapsed_as_the_engine_collapses_it():
    assert candidates(node("QLabel", text="Look   for:"))[0] == "QLabel[text='Look for:']"


def test_apostrophes_are_escaped():
    assert quote("it's") == "'it\\'s'"
    assert candidates(node("QLabel", text="it's"))[0] == "QLabel[text='it\\'s']"


def test_missing_class_falls_back_to_wildcard():
    assert candidates({"handle": "o1"}) == ["*"]


def test_an_input_is_never_found_by_what_was_typed_into_it():
    """Assistant's address bar was suggested as the URL it was showing."""
    url = "qthelp://org.qt-project.qtassistant.673/qtassistant/index.html"
    assert candidates(node("QLineEdit", text=url)) == ["QLineEdit"]
    assert candidates(node("QComboBox", text="Unfiltered")) == ["QComboBox"]
    # From an agent that does not say, Qt's own input classes are known by name.
    assert candidates(node("QSpinBox", text="500")) == ["QSpinBox"]


def test_the_agent_says_which_objects_are_inputs():
    """Libero's line edits are namespaced subclasses, which no list of Qt's classes names."""
    assert candidates(node("Aqwidget::AQLineEdit", text="top", input=True)) == [
        "Aqwidget::AQLineEdit"]


def test_a_field_is_found_by_its_placeholder():
    """An empty field reports its placeholder as its text; only the placeholder is certain."""
    field = node("QLineEdit", text="Filter", placeholderText="Filter", input=True)
    assert candidates(field) == ["QLineEdit[placeholderText='Filter']", "QLineEdit"]


def test_descriptions_come_after_the_caption_in_a_fixed_order():
    button = node("QToolButton", text="Back", accessibleName="Navigate back",
                  toolTip="Go to the previous page", placeholderText="")
    assert candidates(button) == [
        "QToolButton[text='Back']",
        "QToolButton[accessibleName='Navigate back']",
        "QToolButton[toolTip='Go to the previous page']",
        "QToolButton",
    ]


def test_a_description_that_repeats_the_caption_is_not_offered_twice():
    """Qt gives a tool button its action's text as its tool tip."""
    assert candidates(node("QToolButton", text="Home", toolTip="Home")) == [
        "QToolButton[text='Home']", "QToolButton"]


def test_a_caption_with_a_digit_is_tried_after_the_type():
    assert candidates(node("QLabel", text="0 - 0 of 0 Hits")) == [
        "QLabel", "QLabel[text='0 - 0 of 0 Hits']"]


def test_an_objectname_with_a_digit_is_still_tried_first():
    assert candidates(node("QLabel", name="label_2", text="Screen Size:")) == [
        "QLabel#label_2", "QLabel[text='Screen Size:']", "QLabel"]


# ------------------------------------------------------------------ verification

def test_first_uniquely_resolving_candidate_wins():
    target = node("QPushButton", name="okButton", text="OK", handle="o7")
    engine = FakeEngine({"QPushButton#okButton": ["o7"]})

    result = suggest(target, 1, engine)

    assert result.selector == "QPushButton#okButton"
    assert result.unique
    assert engine.asked == ["QPushButton#okButton"], "should stop at the first that works"


def test_falls_through_to_text_when_the_objectname_is_not_unique():
    target = node("QLabel", name="dup", text="User", handle="o3")
    engine = FakeEngine({"QLabel#dup": ["o3", "o9"], "QLabel[text='User']": ["o3"]})

    assert suggest(target, 1, engine).selector == "QLabel[text='User']"


def test_a_candidate_matching_a_different_object_is_rejected():
    """One match is not enough -- it has to be *this* object."""
    target = node("QLabel", text="User", handle="o3")
    engine = FakeEngine({"QLabel[text='User']": ["o8"], "QLabel": ["o8", "o3"]})

    result = suggest(target, 1, engine)

    assert result.positional
    assert result.selector == "QLabel:nth(1)", "index is this object's place in engine order"


def test_positional_fallback_uses_engine_ordering():
    target = node("QScrollBar", handle="o5")
    engine = FakeEngine({"QScrollBar": ["o2", "o4", "o5", "o7"]})

    result = suggest(target, 1, engine)

    assert result.selector == "QScrollBar:nth(2)"
    assert result.matches == 4
    assert not result.unique


def test_unresolvable_object_does_not_crash():
    result = suggest(node("QLabel", handle="ghost"), 1, FakeEngine({}))
    assert result.selector == "QLabel"
    assert result.matches == 0
    assert result.status.startswith("not found")


def test_a_tool_tip_tells_apart_buttons_that_have_nothing_else():
    """Assistant's search history buttons were QToolButton:nth(1) and :nth(2)."""
    target = node("QToolButton", toolTip="Previous search", handle="o2")
    engine = FakeEngine({"QToolButton[toolTip='Previous search']": ["o2"]})

    result = suggest(target, 1, engine)

    assert result.selector == "QToolButton[toolTip='Previous search']"
    assert result.unique and result.by == "toolTip"


def test_a_caption_that_may_change_is_still_better_than_a_position():
    target = node("QLabel", text="0 - 0 of 0 Hits", handle="o2")
    engine = FakeEngine({"QLabel": ["o2", "o3"], "QLabel[text='0 - 0 of 0 Hits']": ["o2"]})

    assert suggest(target, 1, engine).selector == "QLabel[text='0 - 0 of 0 Hits']"


def test_suggest_asks_about_each_selector_once():
    target = node("QLabel", handle="o3")
    engine = FakeEngine({"QLabel": ["o1", "o3"], "QDialog#d QLabel": ["o2", "o3"]})

    assert suggest(target, 1, engine, anchor="QDialog#d").selector == "QDialog#d QLabel:nth(1)"
    assert sorted(engine.asked) == sorted(set(engine.asked))


# ------------------------------------------------------------------ scoping

def test_an_object_unique_beneath_its_anchor_is_scoped_to_it():
    """Qt Assistant's Index field was QLineEdit:nth(0) of five across the window."""
    tree = node("W", handle="w", children=[
        node("QDockWidget", name="IndexWindow", text="Index", handle="o1", children=[
            node("QLineEdit", handle="o2"),
        ]),
        node("QLineEdit", handle="o3"),
    ])
    engine = FakeEngine({
        "QDockWidget#IndexWindow": ["o1"],
        "QLineEdit": ["o2", "o3"],
        "QDockWidget#IndexWindow QLineEdit": ["o2"],
    })

    field = suggest_all(tree, engine)[1]

    assert field.selector == "QDockWidget#IndexWindow QLineEdit"
    assert field.unique and field.scoped
    assert field.anchor == "QDockWidget#IndexWindow"


def test_position_is_counted_inside_the_anchor_before_across_the_tree():
    tree = node("W", handle="w", children=[
        node("QToolButton", handle="o4"),
        node("QHelpSearchResultWidget", handle="o1", children=[
            node("QToolButton", handle="o2"),
            node("QToolButton", handle="o3"),
        ]),
    ])
    engine = FakeEngine({
        "QHelpSearchResultWidget": ["o1"],
        "QToolButton": ["o4", "o2", "o3"],
        "QHelpSearchResultWidget QToolButton": ["o2", "o3"],
    })

    results = suggest_all(tree, engine)

    last = results[3]
    assert last.selector == "QHelpSearchResultWidget QToolButton:nth(1)"
    assert last.positional and last.matches == 2
    assert results[0].selector == "QToolButton:nth(0)", "no anchor: counted across the tree"


def test_a_scoped_ancestor_does_not_anchor_what_is_inside_it():
    """Only a selector unique on its own anchors, or every step down would add a step."""
    tree = node("W", handle="w", children=[
        node("QDockWidget", name="dock", handle="o1", children=[
            node("QGroupBox", handle="o2", children=[node("QLineEdit", handle="o3")]),
        ]),
        node("QGroupBox", handle="o4"),
        node("QLineEdit", handle="o5"),
    ])
    engine = FakeEngine({
        "QDockWidget#dock": ["o1"],
        "QGroupBox": ["o2", "o4"],
        "QDockWidget#dock QGroupBox": ["o2"],
        "QLineEdit": ["o3", "o5"],
        "QDockWidget#dock QLineEdit": ["o3"],
    })

    results = suggest_all(tree, engine)

    assert results[1].selector == "QDockWidget#dock QGroupBox"
    assert results[2].selector == "QDockWidget#dock QLineEdit"
    assert not any(s.startswith("QDockWidget#dock QGroupBox ") for s in engine.asked)


def test_the_nearest_ancestor_unique_on_its_own_is_the_anchor():
    tree = node("W", handle="w", children=[
        node("QDockWidget", name="dock", handle="o1", children=[
            node("QGroupBox", name="options", handle="o2", children=[
                node("QLineEdit", handle="o3")]),
        ]),
        node("QLineEdit", handle="o5"),
    ])
    engine = FakeEngine({
        "QDockWidget#dock": ["o1"],
        "QGroupBox#options": ["o2"],
        "QLineEdit": ["o3", "o5"],
        "QGroupBox#options QLineEdit": ["o3"],
        "QDockWidget#dock QLineEdit": ["o3"],
    })

    assert suggest_all(tree, engine)[2].selector == "QGroupBox#options QLineEdit"


def test_a_lasting_selector_beneath_an_ancestor_beats_a_caption_that_will_change():
    """Assistant's hit count reads '0 - 0 of 0 Hits' until the first search, and no longer."""
    tree = node("W", handle="w", children=[
        node("QHelpSearchResultWidget", handle="o1", children=[
            node("QLabel", text="0 - 0 of 0 Hits", handle="o2"),
        ]),
        node("QLabel", text="Address:", handle="o3"),
    ])
    engine = FakeEngine({
        "QHelpSearchResultWidget": ["o1"],
        "QLabel": ["o2", "o3"],
        "QLabel[text='Address:']": ["o3"],
        "QLabel[text='0 - 0 of 0 Hits']": ["o2"],
        "QHelpSearchResultWidget QLabel": ["o2"],
    })

    assert suggest_all(tree, engine)[1].selector == "QHelpSearchResultWidget QLabel"


# ------------------------------------------------------------------ walking

def test_walk_is_depth_first_with_depths():
    tree = node("A", handle="a", children=[
        node("B", handle="b", children=[node("C", handle="c")]),
        node("D", handle="d"),
    ])
    assert [(d, n["handle"]) for d, n in walk(tree)] == [
        (0, "a"), (1, "b"), (2, "c"), (1, "d")
    ]


def test_walk_handles_an_empty_tree():
    assert list(walk(None)) == []
    assert list(walk({})) == []


def test_root_is_skipped_because_a_window_is_not_inside_itself():
    tree = node("LoginWindow", handle="w", children=[node("QLabel", name="a", handle="o1")])
    engine = FakeEngine({"QLabel#a": ["o1"]})

    results = suggest_all(tree, engine)

    assert [r.node["handle"] for r in results] == ["o1"]
    assert not any("LoginWindow" in s for s in engine.asked)


def test_qt_internals_are_hidden_unless_asked_for():
    tree = node("W", handle="w", children=[
        node("QWidget", name="qt_scrollarea_viewport", handle="o1"),
        node("QLabel", name="real", handle="o2"),
    ])
    engine = FakeEngine({"QLabel#real": ["o2"], "QWidget#qt_scrollarea_viewport": ["o1"]})

    assert [r.node["handle"] for r in suggest_all(tree, engine)] == ["o2"]
    assert len(suggest_all(tree, engine, include_internal=True)) == 2


def test_a_scroll_areas_scroll_bars_are_left_out_and_what_it_shows_is_kept():
    """Twenty of the 113 rows inspect printed for Assistant were scroll bars like these."""
    tree = node("W", handle="w", children=[
        node("QScrollArea", handle="o1", children=[
            node("QWidget", name="qt_scrollarea_viewport", handle="o2", children=[
                node("QLabel", name="inside", handle="o3"),
            ]),
            node("QWidget", name="qt_scrollarea_hcontainer", handle="o4", children=[
                node("QScrollBar", handle="o5")]),
            node("QWidget", name="qt_scrollarea_vcontainer", handle="o6", children=[
                node("QScrollBar", handle="o7")]),
        ]),
    ])
    engine = FakeEngine({"QScrollArea": ["o1"], "QLabel#inside": ["o3"]})

    result = suggest_all(tree, engine)

    assert [r.node["handle"] for r in result] == ["o1", "o3"]
    assert result.internal == 5
    assert not any("QScrollBar" in s for s in engine.asked), "not even asked about"
    assert len(suggest_all(tree, engine, include_internal=True)) == 7


def test_qts_private_parts_are_left_out_with_everything_inside_them():
    """Inspect used to advise giving a line edit's clear button an objectName."""
    tree = node("W", handle="w", children=[
        node("QLineEdit", handle="o1", children=[node("QLineEditIconButton", handle="o2")]),
        node("QToolBar", handle="o3", children=[
            node("QToolBarSeparator", handle="o4"), node("QToolBarExtension", handle="o5")]),
        node("QComboBox", handle="o6", children=[
            node("QComboBoxPrivateContainer", handle="o7", children=[
                node("QComboBoxListView", handle="o8")])]),
    ])
    engine = FakeEngine({"QLineEdit": ["o1"], "QToolBar": ["o3"], "QComboBox": ["o6"]})

    result = suggest_all(tree, engine)

    assert [r.node["handle"] for r in result] == ["o1", "o3", "o6"]
    assert result.internal == 5
    assert "objectName in the application" not in result.summary()


def test_a_window_inside_the_window_is_left_out_and_named_in_the_summary():
    """Qt Designer's New Form dialog is a child of its main window, and was listed in both."""
    tree = node("W", handle="w", children=[
        node("QLabel", name="a", handle="o1"),
        node("NewForm", text="New Form", handle="d1", children=[
            node("QPushButton", text="Create", handle="o2")]),
    ])
    engine = FakeEngine({"QLabel#a": ["o1"], "QPushButton[text='Create']": ["o2"]})

    result = suggest_all(tree, engine, skip={"d1"})

    assert [r.node["handle"] for r in result] == ["o1"]
    assert [n["handle"] for n in result.skipped] == ["d1"]
    assert "NewForm 'New Form' inside it is a window of its own" in result.summary()
    assert not any("Create" in s for s in engine.asked)


def test_each_selector_is_asked_about_once_however_many_objects_need_it():
    tree = node("W", handle="w", children=[node("QLabel", handle=f"o{i}") for i in range(4)])
    engine = FakeEngine({"QLabel": ["o0", "o1", "o2", "o3"]})

    result = suggest_all(tree, engine)

    assert [r.selector for r in result] == [f"QLabel:nth({i})" for i in range(4)]
    assert engine.asked == ["QLabel"]


# ------------------------------------------------------------------ presentation

def test_summary_does_not_tell_you_to_name_qts_own_widgets():
    tree = node("W", handle="w", children=[
        node("QScrollBar", handle="o1"),
        node("QLabel", name="named", handle="o2"),
    ])
    engine = FakeEngine({"QLabel#named": ["o2"], "QScrollBar": ["o1", "o9"]})

    text = summarize(suggest_all(tree, engine))

    assert "1 by objectName" in text
    assert "objectName in the application" not in text, "QScrollBar is not the user's to name"


def test_summary_does_advise_naming_your_own_widgets():
    tree = node("W", handle="w", children=[node("MyCustomThing", handle="o1")])
    engine = FakeEngine({"MyCustomThing": ["o1", "o2"]})

    assert "objectName in the application" in summarize(suggest_all(tree, engine))


def test_the_summary_counts_each_way_an_object_was_told_apart():
    tree = node("W", handle="w", children=[
        node("QDockWidget", name="Open Pages", handle="o1", children=[
            node("QLineEdit", handle="o9")]),
        node("QPushButton", name="add", handle="o2"),
        node("QLabel", text="Look for:", handle="o3"),
        node("QToolButton", toolTip="Next search", handle="o4"),
        node("QProgressBar", handle="o5"),
        node("QMenu", text="File", handle="o6", visible=False),
        node("MyThing", handle="o7"),
        node("MyThing", handle="o8"),
        node("QLineEdit", text="typed", handle="o10"),
    ])
    engine = FakeEngine({
        "QDockWidget[objectName='Open Pages']": ["o1"],
        "QLineEdit": ["o9", "o10"],
        "QDockWidget[objectName='Open Pages'] QLineEdit": ["o9"],
        "QPushButton#add": ["o2"],
        "QLabel[text='Look for:']": ["o3"],
        "QToolButton[toolTip='Next search']": ["o4"],
        "QProgressBar": ["o5"],
        "QMenu[text='File']": ["o6"],
        "MyThing": ["o7", "o8"],
    })

    result = suggest_all(tree, engine)
    lines = result.summary().splitlines()

    # An objectName that needs the quoted form counts as one: it used to be missed.
    assert lines[0] == ("10 objects: 7 uniquely addressable (2 by objectName, 2 by text, 1 by a "
                        "placeholder, accessible name or tool tip, 2 by type), 3 only by position")
    assert lines[1].startswith("1 of the unique ones is unique only beneath an ancestor")
    assert lines[2].startswith("1 is hidden right now")
    # Typed text does not count as something that tells a field apart.
    assert lines[3].startswith("3 can be told apart only by position")
    assert "unique, hidden" in result.table()


def test_the_summary_says_what_it_left_out():
    tree = node("W", handle="w", children=[
        node("QLineEdit", name="find", handle="o1", children=[
            node("QLineEditIconButton", handle="o2")]),
    ])

    text = suggest_all(tree, FakeEngine({"QLineEdit#find": ["o1"]})).summary()

    assert text.splitlines()[0].startswith("1 object: 1 uniquely addressable")
    assert "1 of Qt's own internal parts is not listed" in text
    assert "--all, or include_internal=True, lists them" in text


def test_table_lists_every_suggestion_with_its_status():
    tree = node("W", handle="w", children=[
        node("QLabel", name="a", text="Hello", handle="o1"),
        node("QScrollBar", handle="o2"),
    ])
    engine = FakeEngine({"QLabel#a": ["o1"], "QScrollBar": ["o2", "o3"]})

    table = format_table(suggest_all(tree, engine))

    assert "QLabel#a" in table and "Hello" in table and "unique" in table
    assert "QScrollBar:nth(0)" in table and "positional" in table


def test_empty_table_says_so():
    assert format_table([]) == "no objects found"


def test_the_table_is_as_wide_as_its_longest_selector():
    rows = [Suggestion(node("QLabel", handle="o1"), 1, "QLabel#a", 1),
            Suggestion(node("QLabel", handle="o2"), 1, "QDockWidget#IndexWindow QLabel", 1)]

    lines = format_table(rows).splitlines()

    status = len("QDockWidget#IndexWindow QLabel") + 2 + 20 + 2
    assert [line.find("STATUS") if i == 0 else line.find("unique")
            for i, line in enumerate(lines)] == [status, status, status]


def test_a_selector_longer_than_the_cap_does_not_widen_every_row():
    long = ("qdesigner_internal::WidgetBoxTreeWidget "
            "qdesigner_internal::WidgetBoxCategoryListView:nth(7)")
    rows = [Suggestion(node("QLabel", handle="o1"), 1, "QLabel#a", 1),
            Suggestion(node("X", handle="o2"), 1, long, 8, positional=True)]

    lines = format_table(rows).splitlines()

    assert lines[0].find("STATUS") == lines[1].find("unique") == MAX_WIDTH + 2 + 20 + 2


def test_an_inspection_prints_as_its_table_and_summary():
    tree = node("W", handle="w", children=[node("QLabel", name="a", text="Hello", handle="o1")])

    result = suggest_all(tree, FakeEngine({"QLabel#a": ["o1"]}))

    assert isinstance(result, list) and result[0].selector == "QLabel#a"
    assert str(result) == f"{result.table()}\n\n{result.summary()}"
    assert repr(result) == str(result), "a REPL shows the table, not a list of dataclasses"


def test_objectname_that_is_not_an_identifier_uses_the_attribute_form():
    """Qt Linguist names widgets things like 'comment/context view', which cannot follow a '#'."""
    assert candidates(node("FormWidget", name="comment/context view"))[0] == (
        "FormWidget[objectName='comment/context view']"
    )


def test_objectname_with_a_space_uses_the_attribute_form():
    assert candidates(node("MessageEditor", name="scroll area"))[0] == (
        "MessageEditor[objectName='scroll area']"
    )


def test_bare_objectname_still_uses_the_hash_form():
    assert candidates(node("QPushButton", name="okButton"))[0] == "QPushButton#okButton"


def test_every_suggested_selector_parses():
    """Suggestions must always parse -- emitting one that did not broke `inspect` on real apps."""
    from liberaqt.selectors import parse

    for name in ("okButton", "comment/context view", "scroll area", "a.b", "with-dash"):
        for selector in candidates(node("QWidget", name=name)):
            parse(selector)
    described = node("QToolButton", text="it's \\ here", toolTip='say "hi"',
                     accessibleName="a [b] c", placeholderText="x:y")
    for selector in candidates(described):
        parse(selector)


# ------------------------------------------------------------------ object maps

def _assistant():
    """What inspect finds in a corner of Qt Assistant, in tree order."""
    tree = node("QMainWindow", handle="w", children=[
        node("QDockWidget", name="IndexWindow", text="Index", handle="o1", children=[
            node("QLineEdit", text="", handle="o2"),
        ]),
        node("QToolBar", name="AddressToolBar", text="Address Toolbar", handle="o3", children=[
            node("QLineEdit", text="qthelp://org.qt-project.qtassistant/index.html", handle="o4"),
        ]),
        node("QPushButton", text="Yes", handle="o5"),
        node("QToolButton", handle="o6"),
        node("QToolButton", handle="o7"),
    ])
    engine = FakeEngine({
        "QDockWidget#IndexWindow": ["o1"],
        "QLineEdit": ["o2", "o4"],
        "QDockWidget#IndexWindow QLineEdit": ["o2"],
        "QToolBar#AddressToolBar": ["o3"],
        "QToolBar#AddressToolBar QLineEdit": ["o4"],
        "QPushButton[text='Yes']": ["o5"],
        "QToolButton": ["o6", "o7"],
    })
    return suggest_all(tree, engine)


def test_an_object_map_skeleton_loads_back_as_what_inspect_found(tmp_path):
    pytest.importorskip("yaml")
    text = object_map([("Qt\nAssistant", _assistant())], source="assistant.exe")
    path = tmp_path / "objects.yaml"
    path.write_text(text, encoding="utf-8")

    entries = dict(ObjectMap.load(str(path)).items())

    assert entries == {
        "qt_assistant.index_window": "QDockWidget#IndexWindow",
        "qt_assistant.index_window_line_edit": "QDockWidget#IndexWindow QLineEdit",
        "qt_assistant.address_tool_bar": "QToolBar#AddressToolBar",
        "qt_assistant.address_tool_bar_line_edit": "QToolBar#AddressToolBar QLineEdit",
        "qt_assistant.yes": "QPushButton[text='Yes']",
    }
    assert "qt_assistant:   # Qt Assistant" in text, "the title is one line in its comment"
    assert '"yes": ' in text, "a bare yes would load as True"
    assert "  # QToolButton:nth(1)    (positional (2 of this type))" in text


def test_a_window_with_nothing_unique_is_an_empty_section_not_a_null_entry(tmp_path):
    pytest.importorskip("yaml")
    tree = node("QDialog", handle="w", children=[node("QFrame", handle="o1"),
                                                 node("QFrame", handle="o2")])
    only_positions = suggest_all(tree, FakeEngine({"QFrame": ["o1", "o2"]}))
    path = tmp_path / "objects.yaml"
    path.write_text(object_map([("Splash", only_positions), ("Qt Assistant", _assistant())]),
                    encoding="utf-8")

    entries = dict(ObjectMap.load(str(path)).items())

    assert "splash" not in entries
    assert all(isinstance(selector, str) for selector in entries.values())
    assert len(entries) == 5


def test_object_map_keys_never_come_from_what_was_typed():
    text = object_map([("Qt Assistant", _assistant())])
    keys = [line.split(":")[0].strip() for line in text.splitlines()
            if line.startswith("  ") and not line.strip().startswith("#")]
    assert keys and not any("qthelp" in key for key in keys)


# ------------------------------------------------------------------ from a window or a locator

class InspectSession:
    """Answers window.list, object.tree and object.find as an agent does, per root."""

    def __init__(self, windows, trees, found):
        from liberaqt.selectors import parse
        from liberaqt.waits import TimeoutPolicy

        self.timeouts = TimeoutPolicy(0.5)
        self.slowmo = 0.0
        self.windows = windows
        self.trees = trees
        self.found = {root: {_key(parse(s).to_json()): handles for s, handles in found.items()}
                      for root, found in found.items()}
        self.calls = []

    def call(self, cmd, params=None, timeout=None, selector=None):
        params = params or {}
        self.calls.append(cmd)
        if cmd == "window.list":
            return [{"handle": handle, "title": title} for handle, title in self.windows]
        if cmd == "object.tree":
            return self.trees[params["root"]]
        if cmd == "object.find":
            return {"handles": self.found[params["root"]].get(_key(params["selector"]), [])}
        raise AssertionError(f"unexpected command {cmd}")

    def wait_for_idle(self, **kw):
        pass


def _key(query):
    import json
    return json.dumps(query, sort_keys=True)


def _designer_session():
    dialog = node("NewForm", text="New Form", handle="d1", children=[
        node("QPushButton", text="Create", handle="o3")])
    dock = node("QDockWidget", name="IndexWindow", handle="o1", children=[
        node("QLineEdit", handle="o2")])
    return InspectSession(
        windows=[("w1", "Qt Designer"), ("d1", "New Form")],
        trees={"w1": node("QMainWindow", handle="w1", children=[dock, dialog]),
               "o1": dock},
        found={"w1": {"QDockWidget#IndexWindow": ["o1"], "QLineEdit": ["o2"],
                      "QPushButton[text='Create']": ["o3"]},
               "o1": {"QLineEdit": ["o2"]}},
    )


def test_a_window_inspects_itself_and_leaves_the_other_windows_out():
    """A dialog reached from a script used to need a private attribute to be inspected."""
    from liberaqt.window import Window

    session = _designer_session()

    result = Window(session, "w1").inspect()

    assert [s.selector for s in result] == ["QDockWidget#IndexWindow", "QLineEdit"]
    assert [n["handle"] for n in result.skipped] == ["d1"]
    assert "QDockWidget#IndexWindow" in str(result)
    assert "window.list" in session.calls, "the other windows are asked for, not guessed"


def test_a_locator_inspects_what_is_inside_the_object_it_resolves_to():
    from liberaqt.locator import Locator
    from liberaqt.selectors import parse

    result = Locator(_designer_session(), parse("QDockWidget#IndexWindow"), "w1").inspect()

    assert [s.selector for s in result] == ["QLineEdit"], "a selector to chain off the dock"
    assert result[0].unique
