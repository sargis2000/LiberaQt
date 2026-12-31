"""A locator that already stands for one object answers about that object, not its selector.

``.all()``, ``.row()``, ``.item()``, ``.cell()``, ``parent()`` and ``ancestor()`` return locators
bound to a handle, and a ``Window`` is one too. Each of them inherited ``first``, ``last``,
``nth``, ``all``, ``count`` and ``exists`` from the search locator, and those re-ran the selector
the handle came from -- so they answered for every object it matches, silently.

Measured against Qt Assistant while the bug was live::

    buttons = win.locator("QToolButton").all()
    buttons[2].resolve()         'o5'
    buttons[2].first.resolve()   'o3'    # a different button
    buttons[2].last.resolve()    'o32'
    buttons[2].count             30      # one object, counted as thirty

and in Libero, ``catalog.item("Tamper").last`` returned the whole view. ``exists`` is ``count >
0``, so a row that had gone still "existed" for as long as anything matched its selector.
"""

import pytest

from liberaqt.errors import StaleObjectError
from liberaqt.locator import Locator
from liberaqt.selectors import parse
from liberaqt.waits import TimeoutPolicy
from liberaqt.window import Window


class ScriptedSession:
    """Answers object.find from a queue, and what exists or is shown from sets of handles."""

    def __init__(self, *finds, alive=(), hidden=()):
        self.timeouts = TimeoutPolicy(0.5)
        self.slowmo = 0.0
        self.calls = []
        self._finds = list(finds)
        self.alive = set(alive)
        self.hidden = set(hidden)

    def call(self, cmd, params=None, timeout=None, selector=None):
        params = params or {}
        self.calls.append((cmd, params))
        if cmd == "object.find":
            return {"handles": list(self._finds.pop(0))}
        if cmd == "object.exists":
            return {"exists": params["handle"] in self.alive}
        if cmd == "object.info":
            if params["handle"] not in self.alive:
                raise StaleObjectError(f"{params['handle']} is gone")
            return {"visible": params["handle"] not in self.hidden}
        if cmd == "widget.item_rect":
            return {"handle": "view~3/2~0"}
        raise AssertionError(f"unexpected command {cmd}")

    def wait_for_idle(self, **kw):
        pass

    def commands(self):
        return [cmd for cmd, _ in self.calls]


def _third_of_five():
    session = ScriptedSession(["b1", "b2", "b3", "b4", "b5"], alive={"b3"})
    return session, Locator(session, parse("QToolButton"), "win").all()[2]


def test_first_and_last_of_one_object_are_that_object():
    session, button = _third_of_five()
    assert button.first.resolve() == "b3"
    assert button.last.resolve() == "b3"
    assert button.nth(0).resolve() == "b3"
    assert session.commands() == ["object.find"], "only the original .all() should search"


def test_nth_past_one_object_is_an_error_not_another_match():
    _, button = _third_of_five()
    with pytest.raises(IndexError, match="one object"):
        button.nth(1)


def test_count_asks_about_the_handle_not_the_selector():
    session, button = _third_of_five()
    assert button.count == 1
    assert session.calls[-1] == ("object.exists", {"handle": "b3"})


def test_an_object_that_has_gone_counts_zero_and_does_not_exist():
    session, button = _third_of_five()
    session.alive.clear()
    assert button.count == 0
    assert not button.exists
    assert button.all() == []


def test_all_of_one_object_is_that_object():
    _, button = _third_of_five()
    assert [b.resolve() for b in button.all()] == ["b3"]


def test_filtering_one_object_is_refused_rather_than_widened():
    """It used to rebuild a search from the selector, so it matched every sibling again."""
    _, button = _third_of_five()
    with pytest.raises(TypeError, match="already one object"):
        button.filter(has_text="x")


def test_an_item_view_row_is_bound_too():
    session = ScriptedSession(["view"], alive={"view~3/2~0"})
    row = Locator(session, parse("QTreeView"), "win").row(index=2)
    assert row.first.resolve() == "view~3/2~0"
    assert row.count == 1
    assert "object.find" not in session.commands()[1:], "a row must not re-run the view's search"


def test_a_closed_window_does_not_exist_rather_than_raising():
    """``dlg.exists`` after the dialog closed raised StaleObjectError instead of saying False."""
    session = ScriptedSession(alive={"w1"})
    dlg = Window(session, "w1")
    assert dlg.exists
    session.alive.clear()
    assert not dlg.exists
    assert dlg.count == 0
    assert dlg.first is dlg


def test_a_dialog_that_was_hidden_is_closed_too():
    """Many an application hides a dialog to show it again, and its object lives on.

    Measured on Qt Linguist's Find dialog: ``not dlg.exists``, which the guide teaches, was never
    true, because ``exists`` asked whether the object was alive.
    """
    session = ScriptedSession(alive={"w1"}, hidden={"w1"})
    dlg = Window(session, "w1")
    assert not dlg.exists
    assert dlg.count == 0
    session.hidden.clear()                  # shown again
    assert dlg.exists
