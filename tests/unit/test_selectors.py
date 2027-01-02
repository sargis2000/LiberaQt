"""Unit tests for the client. No Qt, no agent, no display required."""

import pytest

from liberaqt import selectors as S
from liberaqt.errors import InvalidSelectorError


def test_type_and_object_name():
    node = S.parse("QPushButton#ok").to_json()
    assert node["steps"] == [{"type": "QPushButton", "objectName": "ok"}]


def test_descendant_and_child_combinators():
    steps = S.parse("QDialog#settings > QPushButton QLabel").to_json()["steps"]
    assert len(steps) == 3
    assert steps[1]["direct_child"] is True
    assert "direct_child" not in steps[2]


@pytest.mark.parametrize("op", ["=", "*=", "^=", "$=", "~=", "!="])
def test_all_attribute_operators(op):
    step = S.parse(f"QLabel[text{op}'x']").to_json()["steps"][0]
    assert step["attrs"] == [{"key": "text", "op": op, "value": "x"}]


def test_quoted_value_with_spaces_and_escapes():
    step = S.parse(r"QPushButton[text='Log\'s in now']").to_json()["steps"][0]
    assert step["attrs"][0]["value"] == "Log's in now"


def test_state_pseudos():
    step = S.parse("QPushButton:visible:enabled").to_json()["steps"][0]
    assert step["states"] == ["visible", "enabled"]


def test_index_pseudos():
    assert S.parse("QLabel:first").to_json()["steps"][0]["index"] == 0
    assert S.parse("QLabel:last").to_json()["steps"][0]["index"] == -1
    assert S.parse("QLabel:nth(3)").to_json()["steps"][0]["index"] == 3


@pytest.mark.parametrize("position", ["x", "", "1.5", "QLabel"])
def test_a_position_that_is_no_number_is_a_selector_error(position):
    """It was a ValueError from int(), which nothing that handles bad selectors catches."""
    with pytest.raises(InvalidSelectorError, match="takes a number") as excinfo:
        S.parse(f"QLabel:nth({position})")
    assert str(excinfo.value).splitlines()[2] == "  " + " " * len("QLabel:nth") + "^"
    with pytest.raises(InvalidSelectorError, match="index= takes a number"):
        S.from_kwargs(type="QLabel", index=position)


def test_exact_type_bang():
    assert S.parse("QPushButton!").to_json()["steps"][0]["exact_type"] is True


def test_has_pseudo_nests_a_selector():
    step = S.parse("QListView:has(QLabel[text='Inbox'])").to_json()["steps"][0]
    assert step["has"]["steps"][0]["type"] == "QLabel"


def test_an_escaped_quote_does_not_end_the_text_inside_has():
    """The parentheses were counted from the quote on, so this was "unbalanced parentheses"."""
    step = S.parse(r"QDialog:has(QLabel[text='it\'s (1)']):visible").to_json()["steps"][0]
    assert step["has"]["steps"][0]["attrs"][0]["value"] == "it's (1)"
    assert step["states"] == ["visible"]
    path = S.parse(r"QDialog:has(QLabel[text='C:\\'])").to_json()["steps"][0]
    assert path["has"]["steps"][0]["attrs"][0]["value"] == "C:\\"


def test_pseudo_is_not_swallowed_into_the_identifier():
    """Regression: ':' must not be part of an identifier, or ':visible:nth(2)' is one name."""
    step = S.parse("QLineEdit:visible:nth(2)").to_json()["steps"][0]
    assert step["states"] == ["visible"]
    assert step["index"] == 2


def test_from_kwargs():
    node = S.from_kwargs(type="QPushButton", text="OK").to_json()
    assert node["steps"][0]["type"] == "QPushButton"
    assert node["steps"][0]["attrs"] == [{"key": "text", "op": "=", "value": "OK"}]


@pytest.mark.parametrize("keyword, expected", [
    ({"visible": True}, {"states": ["visible"]}),
    ({"focused": True}, {"states": ["focused"]}),
    # Each of these was dropped, or compared with "True" and "False", which Qt never says.
    ({"enabled": False}, {"attrs": [{"key": "enabled", "op": "=", "value": "false"}]}),
    ({"checkable": True}, {"attrs": [{"key": "checkable", "op": "=", "value": "true"}]}),
    ({"maximum": 9}, {"attrs": [{"key": "maximum", "op": "=", "value": "9"}]}),
    # And these were states that no object is in.
    ({"first": True}, {"index": 0}),
    ({"last": True}, {"index": -1}),
    ({"index": 2}, {"index": 2}),
])
def test_a_keyword_means_what_it_says(keyword, expected):
    """``locator(type="QPushButton", enabled=False)`` found the buttons that are enabled too."""
    assert S.from_kwargs(type="QWidget", **keyword).to_json()["steps"] == [
        {"type": "QWidget", **expected}]
    assert S.coerce({"type": "QWidget", **keyword}).to_json() == S.from_kwargs(
        type="QWidget", **keyword).to_json()


@pytest.mark.parametrize("keyword", [
    {"text": None}, {"visible": None}, {"focused": False}, {"first": False}, {"last": False}])
def test_a_keyword_that_says_nothing_is_refused(keyword):
    """``text=None`` looked for the text "None", which is what a variable that is not set gives."""
    with pytest.raises(InvalidSelectorError, match="says nothing to look for"):
        S.from_kwargs(type="QWidget", **keyword)


def test_a_selector_made_of_keywords_reads_like_one_that_was_written():
    """What an error says of it can be pasted into ``locator()``, and means the same."""
    made = S.from_kwargs(type="QPushButton", objectName="ok", text="It's on", enabled=False,
                         visible=True, index=1)
    assert str(made) == """QPushButton#ok[text="It's on"][enabled='false']:visible:nth(1)"""
    assert S.parse(str(made)).to_json() == made.to_json()


def test_coerce_accepts_every_form():
    assert S.coerce("QLabel").to_json() == S.coerce({"type": "QLabel"}).to_json()
    assert S.coerce(type="QLabel").to_json() == S.coerce("QLabel").to_json()
    already = S.parse("QLabel")
    assert S.coerce(already) is already


def test_join_concatenates_steps():
    joined = S.join(S.parse("QDialog"), S.parse("QPushButton"))
    assert [s["type"] for s in joined.to_json()["steps"]] == ["QDialog", "QPushButton"]


@pytest.mark.parametrize("bad", [
    "",
    "QPushButton[text 'x']",
    "QPushButton[text='x'",
    "QPushButton:bogus",
    "QDialog >",
])
def test_invalid_selectors_raise_with_position(bad):
    with pytest.raises(InvalidSelectorError) as excinfo:
        S.parse(bad)
    assert "offset" in str(excinfo.value)


@pytest.mark.parametrize("name, selector", [
    ("error-message", "QLabel#error-message"),
    ("page/2", "QLabel#page/2:visible"),
    ("2nd", "#2nd"),
])
def test_a_name_that_cannot_follow_a_hash_is_shown_how_to_be_written(name, selector):
    """``#error-message`` failed as "expected a combinator", which names no way to write it."""
    with pytest.raises(InvalidSelectorError) as excinfo:
        S.parse(selector)
    assert f"[objectName='{name}']" in str(excinfo.value)
    assert isinstance(excinfo.value, ValueError)


def test_namespaced_type_name():
    """QMetaObject::className() is qualified, so real applications need '::' to lex."""
    node = S.parse("qdesigner_internal::NewFormWidget").to_json()
    assert node["steps"] == [{"type": "qdesigner_internal::NewFormWidget"}]


def test_namespaced_type_still_splits_at_a_pseudo_class():
    steps = S.parse("ns::Widget:visible").to_json()["steps"]
    assert steps[0]["type"] == "ns::Widget"
    assert "visible" in str(steps[0])


def test_namespaced_types_on_both_sides_of_a_combinator():
    steps = S.parse("ns::Outer ns::Inner#field").to_json()["steps"]
    assert [s["type"] for s in steps] == ["ns::Outer", "ns::Inner"]
    assert steps[1]["objectName"] == "field"
