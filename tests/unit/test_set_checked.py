"""``check()`` says it worked only when the state really changed.

It used to click and leave it at that. Measured on Qt's own tools and on Libero::

    preferences.locator("FontPanel#m_fontPanel").check()    # a tick box in a group's title
    filters.row(index=1).check()                            # a tick box in a row

clicked the middle of the group and of the row, ticked nothing in either input mode, and
returned. The agent now says where such a tick box is, which only a live test can prove
(``tests/e2e/qt/test_check_live.py``); these pin what the client does with it.
"""

import time

import pytest

from liberaqt.errors import NotActionableError, StaleObjectError, UnsupportedOperationError
from liberaqt.errors import TimeoutError as LiberaQtTimeoutError
from liberaqt.locator import Locator
from liberaqt.selectors import parse
from liberaqt.waits import TimeoutPolicy


class Tickable:
    """One object with a state, which a click changes after ``delay`` more reads -- or never.

    Args:
        checked: Its state, or None for an object that has none.
        obeys: Whether a click changes it.
        delay: How many reads after the click still give the old state.
        check_point: Where its tick box is, for an object that says so.
        closes: Whether the click destroys it.
    """

    def __init__(self, checked=False, *, obeys=True, delay=0, check_point=None, closes=False):
        self.timeouts = TimeoutPolicy(0.3)
        self.slowmo = 0.0
        self.calls = []
        self.found = ["box1"]
        self._checked, self._obeys, self._delay = checked, obeys, delay
        self._check_point, self._closes = check_point, closes
        self._gone = False

    def call(self, cmd, params=None, timeout=None, selector=None):
        params = params or {}
        self.calls.append((cmd, params))
        if cmd == "object.find":
            return {"handles": list(self.found)}
        if cmd == "object.info":
            if self._gone:
                raise StaleObjectError("object box1 has been destroyed")
            if params["handle"] != "box1":
                return {"checked": False}
            info = {} if self._checked is None else {"checked": self._state()}
            if self._check_point:
                info["check_point"] = self._check_point
            return info
        if cmd == "input.click":
            if self._obeys:
                self._checked = not self._checked
            self._gone = self._closes
            self._pending = self._delay
            return {"pos": [1, 1]}
        raise AssertionError(f"unexpected command {cmd}")

    def _state(self):
        if getattr(self, "_pending", 0):
            self._pending -= 1
            return not self._checked
        return self._checked

    def wait_for_idle(self, **kw):
        pass

    @property
    def clicks(self):
        return [params for cmd, params in self.calls if cmd == "input.click"]


class ThreeStates(Tickable):
    """A box that shows a dash between unchecked and checked. Each click takes it to the next one.

    Qt's own ``checked`` property is true at the dash as well, and so is what the agent says.

    Args:
        state: ``"unchecked"``, ``"dash"`` or ``"checked"``.
        stuck_at: The state that no click takes it out of.
    """

    ORDER = ["unchecked", "dash", "checked"]

    def __init__(self, state, stuck_at=None):
        super().__init__()
        self.state, self._stuck_at = state, stuck_at

    def call(self, cmd, params=None, timeout=None, selector=None):
        if cmd == "object.info":
            self.calls.append((cmd, params))
            return {"checked": self.state != "unchecked", "partially_checked": self.state == "dash"}
        if cmd == "input.click" and self.state != self._stuck_at:
            self.state = self.ORDER[(self.ORDER.index(self.state) + 1) % 3]
        return super().call(cmd, params, timeout, selector)


def _box(session, selector="QCheckBox"):
    return Locator(session, parse(selector))


@pytest.mark.parametrize("was", [False, True])
def test_a_click_that_changes_the_state_is_enough(was):
    session = Tickable(was)
    _box(session).set_checked(not was)
    assert len(session.clicks) == 1


@pytest.mark.parametrize("state", [False, True])
def test_nothing_is_clicked_when_it_is_already_so(state):
    session = Tickable(state)
    _box(session).set_checked(state)
    assert session.clicks == []


@pytest.mark.parametrize("was", [False, True])
def test_a_click_that_changes_nothing_is_an_error(was):
    session = Tickable(was, obeys=False)
    with pytest.raises(LiberaQtTimeoutError) as excinfo:
        _box(session, "QGroupBox#fonts").set_checked(not was)

    said, why = str(excinfo.value), excinfo.value.__cause__
    assert isinstance(why, NotActionableError)
    assert f"still {'checked' if was else 'unchecked'}" in said and "QGroupBox#fonts" in said
    assert len(session.clicks) == 1, "a click that may only be slow must not be made again"


@pytest.mark.parametrize("state, wanted, clicks", [
    ("unchecked", True, 2), ("dash", True, 1), ("checked", True, 0),
    ("checked", False, 1), ("dash", False, 2), ("unchecked", False, 0),
])
def test_a_box_with_three_states_is_clicked_as_often_as_it_takes(state, wanted, clicks):
    """One click left it at the dash, which ``check()`` took for checked."""
    session = ThreeStates(state)
    _box(session).set_checked(wanted)
    assert session.state == ("checked" if wanted else "unchecked")
    assert len(session.clicks) == clicks


def test_a_box_that_never_gets_past_the_dash_is_an_error():
    session = ThreeStates("unchecked", stuck_at="dash")
    with pytest.raises(LiberaQtTimeoutError, match="still partially checked"):
        _box(session).check()
    assert len(session.clicks) == 2, "no third one: it would only go round again"


@pytest.mark.parametrize("state, checked, partially", [
    ("unchecked", False, False), ("dash", False, True), ("checked", True, False)])
def test_the_dash_reads_as_neither_checked_nor_unchecked(state, checked, partially):
    box = _box(ThreeStates(state))
    assert (box.is_checked, box.is_partially_checked) == (checked, partially)


def test_a_state_that_follows_the_click_late_is_waited_for():
    session = Tickable(delay=3)
    _box(session).check()
    assert len(session.clicks) == 1


def test_the_click_goes_where_the_tick_box_is():
    """A row's tick box is a small part of it, and a click on the rest selects the row."""
    session = Tickable(check_point=[9, 12])
    _box(session, "QListWidget").check(mode="synthetic")
    assert session.clicks[0]["pos"] == [9, 12]
    assert session.clicks[0]["mode"] == "synthetic"

    asked = [params for cmd, params in session.calls if cmd == "object.info"]
    assert asked[0]["reveal"], "a row has a place only once it is scrolled into view"


def test_without_one_the_agent_picks_the_point():
    session = Tickable()
    _box(session).check()
    assert "pos" not in session.clicks[0]


def test_something_with_no_state_is_refused_before_it_is_clicked():
    session = Tickable(None)
    with pytest.raises(UnsupportedOperationError, match="no such state"):
        _box(session, "QLabel").check()
    assert session.clicks == []


def test_the_state_is_read_from_the_object_that_was_clicked():
    """``QCheckBox[checked=false]`` finds another box, still unticked, once this one is ticked."""
    session = Tickable()
    call = session.call

    def and_the_search_moves_on(cmd, params=None, **kw):
        answer = call(cmd, params, **kw)
        if cmd == "input.click":
            session.found = ["box2"]
        return answer

    session.call = and_the_search_moves_on
    _box(session, "QCheckBox[checked=false]").first.check()


def test_a_click_that_closes_the_dialog_is_not_a_failure():
    session = Tickable(closes=True)
    _box(session).check()
    assert len(session.clicks) == 1


@pytest.mark.parametrize("wrong", ["no", 0, None])
def test_the_state_wanted_is_true_or_false(wrong):
    """``set_checked("no")`` ticked the box, since a text that is not empty is true."""
    session = Tickable(checked=True)
    with pytest.raises(TypeError, match=f"takes True or False, not {wrong!r}"):
        _box(session).set_checked(wrong)
    assert not session.calls


def test_the_box_is_waited_for_as_long_as_was_asked():
    """The timeout was for the click alone; to find the box took the session's."""
    session = Tickable()
    session.found = []
    session.timeouts = TimeoutPolicy(30.0)
    started = time.monotonic()
    with pytest.raises(LiberaQtTimeoutError):
        _box(session).check(timeout=0.1)
    assert time.monotonic() - started < 5.0
