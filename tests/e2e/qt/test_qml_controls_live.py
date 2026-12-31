"""Qt Quick Controls, driven against Qt's own Layouts example under Qt's `qml` runtime.

qmleasing has no Qt Quick Controls in it, and Controls are where an item's QObject parent and its
visual parent part ways. A control's children are declared on it but drawn inside its
`contentItem`, and an `ApplicationWindow`'s inside its own, so the engine, which follows both
relationships, reaches each of them along more than one path. That is the bug pinned here, and
every form of it reported something plausible rather than failing:

* The example's four TextFields were matched 16 times, each handle up to four times over.
* A strict selector for one of them -- by its placeholder text, about as specific as a selector
  gets -- raised `AmbiguousSelectorError` between four copies of the same object.
* `TextField:nth(1)` named the same field as `:nth(0)`.
* A rootless `QQuickItem TextField` found 72 matches for the four, because a descendant step is
  searched beneath every scope the step before it matched and a field sits inside many items.
* `object.tree` listed 417 nodes for 123 objects, so `liberaqt inspect` printed the same field
  up to four times.

The example is Qt's, found through the same installation's `qmake`, so `--liberaqt-qt-bin`
selects the Qt for both the runtime and the example. Qt 5.15's version of it uses Qt Quick
Controls 1, which is a different implementation of the same controls; every assertion here holds
for both. Counts are relationships, never exact numbers.
"""

from __future__ import annotations

import pytest

from liberaqt import LiberaQt, LiberaQtError
from liberaqt import selectors as sel
from liberaqt.locator import Locator

PLACEHOLDER = "This wants to grow horizontally"
FIELD = f"TextField[placeholderText='{PLACEHOLDER}']"


@pytest.fixture(scope="module")
def layouts(qt_tool, qt_example):
    """The Layouts example, run by the chosen Qt's own `qml`, settled."""
    example = qt_example("quick/layouts/layouts.qml")
    with LiberaQt(default_timeout=10.0) as lq:
        app = lq.launch(str(qt_tool("qml")), args=[str(example)], timeout=90.0)
        app.wait_for_window(title="Basic layouts", timeout=60.0)
        app.wait_for_idle(timeout=30.0)
        yield app


@pytest.fixture(scope="module")
def scene(layouts):
    """The example's one window, an `ApplicationWindow`, which is a QQuickWindow."""
    return layouts.window(title="Basic layouts")


def _handles(locator) -> list[str]:
    return [loc.resolve() for loc in locator.all()]


def _nodes(node: dict) -> list[str]:
    """Every handle in a tree dump, once per time it appears."""
    out = [node["handle"]]
    for child in node.get("children", []):
        out += _nodes(child)
    return out


def _shape(node: dict, depth: int) -> tuple:
    """A dump's structure down to `depth`, as `object.tree(depth=depth)` would report it."""
    if depth == 0:
        return (node["handle"], node["class"])
    children = tuple(_shape(child, depth - 1) for child in node.get("children", []))
    return (node["handle"], node["class"], children)


def _repeated(handles: list[str]) -> dict[str, int]:
    return {h: handles.count(h) for h in dict.fromkeys(handles) if handles.count(h) > 1}


# ------------------------------------------------------------------ matching


def test_the_scene_is_qt_quick_controls(scene):
    """Without this the rest could pass against a scene that has no Controls in it at all."""
    assert scene.kind == "quick"
    assert scene.locator("TextField").count > 1, "no TextFields: this is not the Layouts example"
    assert scene.locator("GroupBox").count > 1


def test_each_text_field_is_matched_once(scene):
    """Four fields matched 16 times: once per path from the window to each of them."""
    fields = _handles(scene.locator("TextField"))
    assert not _repeated(fields), f"matched more than once: {_repeated(fields)}"


def test_a_strict_selector_for_one_field_resolves(scene):
    """It raised AmbiguousSelectorError, listing the same field four times."""
    field = scene.locator(FIELD)
    assert field.count == 1
    assert field.resolve(timeout=0) == scene.locator("TextField").first.resolve()


def test_nth_steps_through_distinct_fields(scene):
    """`:nth(1)` named the same object as `:nth(0)`, because the list it indexed had repeats."""
    fields = _handles(scene.locator("TextField"))
    by_index = [scene.locator(f"TextField:nth({i})").resolve(timeout=0)
                for i in range(len(fields))]
    assert by_index == fields
    assert len(set(by_index)) == len(by_index), f":nth() repeated itself: {by_index}"


def test_a_descendant_step_reports_each_field_once(scene):
    """Every item around a field is a scope for the next step, and each one found it again."""
    nested = _handles(scene.locator("QQuickItem TextField"))
    assert not _repeated(nested), f"matched more than once: {_repeated(nested)}"
    assert nested == _handles(scene.locator("TextField"))


def test_a_rootless_search_reports_each_field_once(layouts):
    """Measured at 72 matches for the four fields, rootless and through a descendant step."""
    session = layouts._session
    for text in ("TextField", "QQuickItem TextField"):
        found = [loc.resolve() for loc in Locator(session, sel.coerce(text), None).all()]
        assert found, f"a rootless {text!r} found nothing"
        assert not _repeated(found), f"rootless {text!r} matched more than once: {_repeated(found)}"


def test_a_near_miss_is_listed_once(scene):
    """Near misses are ranked from the same search, so the closest one filled the list.

    A typo in the placeholder ranks the field that has one first; it took four of the five places,
    once per path to it.
    """
    with pytest.raises(LiberaQtError) as excinfo:
        scene.locator(f"TextField[placeholderText='{PLACEHOLDER}y']").resolve(timeout=0)
    error = excinfo.value
    while error.__cause__ is not None:
        error = error.__cause__
    texts = [miss.get("text") for miss in error.near_misses]
    assert texts and texts[0] == PLACEHOLDER, f"the closest field is not ranked first: {texts}"
    assert texts.count(PLACEHOLDER) == 1, f"the same field was listed more than once: {texts}"


# ------------------------------------------------------------------ the tree


@pytest.mark.parametrize("visual_only", [True, False])
def test_the_tree_lists_each_object_once(scene, visual_only):
    """417 nodes for 123 objects, so `liberaqt inspect` printed a field up to four times."""
    nodes = _nodes(scene.tree(depth=-1, visual_only=visual_only))
    assert not _repeated(nodes), f"listed more than once: {_repeated(nodes)}"


def test_the_tree_and_the_engine_hold_the_same_objects(scene):
    """One walk serves both, so `*` and an unfiltered tree must agree object for object.

    The window is in its tree but never inside its own subtree, so `*` does not find it.
    """
    tree = scene.tree(depth=-1, visual_only=False)
    nodes = _nodes(tree)
    found = _handles(scene.locator("*"))
    assert sorted(nodes) == sorted([tree["handle"], *found])


def test_a_depth_limited_tree_is_the_top_of_the_whole_tree(scene):
    """An object is placed where the walk first reaches it, whatever the depth limit.

    A guard on the fix, which this passed before as well: listing each object once means placing
    it on one of its paths, and a limit that cut the first path off must not move the object to a
    shallower one the whole tree does not put it on.
    """
    whole = scene.tree(depth=-1)
    for depth in (1, 2, 3, 5):
        assert _shape(scene.tree(depth=depth), depth) == _shape(whole, depth), f"depth {depth}"


# ------------------------------------------------------------------ input


def test_typing_into_the_field_a_strict_selector_names(scene):
    """The practical consequence: the selector a user writes for one field drives it."""
    field = scene.locator(FIELD)
    assert field["text"] == "", "the example's field is not empty to begin with"
    field.type("abc")
    try:
        assert field["text"] == "abc"
    finally:
        # In one command: Qt 5 drops the selection when another program takes the focus in between.
        field.press("Ctrl+A, Delete")
    assert field["text"] == ""
