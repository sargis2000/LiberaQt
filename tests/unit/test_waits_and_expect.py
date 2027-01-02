"""Retry engine and assertion behaviour, exercised with fake locators."""

import re
import time

import pytest

from liberaqt.errors import (
    ConnectionLostError,
    InvalidArgumentError,
    LiberaQtError,
    ObjectNotFoundError,
    StaleObjectError,
    UnsupportedOperationError,
)
from liberaqt.errors import TimeoutError as LiberaQtTimeoutError
from liberaqt.expect import _root_cause, expect
from liberaqt.locator import Locator
from liberaqt.selectors import parse
from liberaqt.waits import TimeoutPolicy, retry, wait_until


class FakeSession:
    def __init__(self):
        self.timeouts = TimeoutPolicy(0.5)


class FakeLocator:
    """Becomes visible / gains text after N reads, to model an async UI."""

    def __init__(self, ready_after=0, text="Done"):
        self._session = FakeSession()
        self._reads = 0
        self._ready_after = ready_after
        self._text = text

    def _ready(self):
        self._reads += 1
        return self._reads > self._ready_after

    def _info(self):
        ready = self._ready()
        return {"visible": ready, "enabled": ready, "text": self._text if ready else ""}

    @property
    def text(self):
        return self._info()["text"]

    @property
    def count(self):
        return 1 if self._ready() else 0

    def __repr__(self):
        return "<FakeLocator>"


def test_retry_succeeds_after_transient_failures():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise LiberaQtError("not yet")
        return "ok"

    assert retry(flaky, timeout=2.0, poll=0.01) == "ok"
    assert calls["n"] == 3


def test_retry_attempts_at_least_once_with_zero_timeout():
    calls = {"n": 0}

    def once():
        calls["n"] += 1
        return "ok"

    assert retry(once, timeout=0) == "ok"
    assert calls["n"] == 1


def test_retry_raises_timeout_with_the_last_error_attached():
    def always_fails():
        raise LiberaQtError("boom")

    with pytest.raises(LiberaQtTimeoutError) as excinfo:
        retry(always_fails, timeout=0.1, poll=0.01, description="thing")
    assert "boom" in str(excinfo.value)
    assert "thing" in str(excinfo.value)


def test_wait_until():
    start = time.monotonic()
    state = {"ready": False}

    def flip():
        if time.monotonic() - start > 0.05:
            state["ready"] = True
        return state["ready"]

    wait_until(flip, timeout=1.0, poll=0.01)
    assert state["ready"]


def test_expect_waits_for_an_async_ui():
    expect(FakeLocator(ready_after=3)).to_be_visible()


def test_expect_failure_message_contains_actual_and_timeout():
    with pytest.raises(AssertionError) as excinfo:
        expect(FakeLocator(ready_after=10**6)).to_be_visible(timeout=0.1)
    message = str(excinfo.value)
    assert "actual" in message and "timeout" in message


def test_expect_text_normalises_whitespace_and_mnemonics():
    loc = FakeLocator(text="  Log   in  ")
    expect(loc).to_have_text("Log in")


def test_expect_negation():
    expect(FakeLocator(ready_after=10**6)).not_.to_be_visible()


def test_timeout_policy_override():
    policy = TimeoutPolicy(5.0)
    with policy.override(1.0):
        assert policy.resolve(None) == 1.0
    assert policy.resolve(None) == 5.0
    assert policy.resolve(2.0) == 2.0


# ------------------------------------------------------- the timeout is the one you asked for


class SlowResolvingLocator:
    """A locator whose reads honour the *session* timeout, as a real one does.

    A real ``is_visible`` goes through ``resolve()``, which retries for the session timeout.
    That is the thing that used to make a per-assertion ``timeout=`` cosmetic: one poll blocked
    for the session default before the assertion's own deadline was ever consulted.
    """

    def __init__(self, session_timeout=2.0):
        self._session = FakeSession()
        self._session.timeouts = TimeoutPolicy(session_timeout)
        self.blocked_for = None

    def _read(self):
        # However long the session currently allows -- which the assertion must drive to 0.
        self.blocked_for = self._session.timeouts.default
        raise ObjectNotFoundError("no object matched selector: QPushButton#nope")

    def _info(self):
        return self._read()

    @property
    def count(self):
        return self._read()

    def __repr__(self):
        return "<Locator QPushButton#nope>"


def test_a_per_assertion_timeout_is_not_outlasted_by_one_poll():
    loc = SlowResolvingLocator(session_timeout=30.0)
    started = time.time()
    with pytest.raises(AssertionError):
        expect(loc).to_be_visible(timeout=0.3)
    elapsed = time.time() - started

    assert elapsed < 5, f"asked for 0.3s, took {elapsed:.1f}s"
    assert loc.blocked_for == 0, (
        "the probe must resolve with one attempt and let the assertion do the waiting; "
        f"it was allowed {loc.blocked_for}s"
    )


def test_the_session_timeout_is_restored_afterwards():
    loc = SlowResolvingLocator(session_timeout=7.0)
    with pytest.raises(AssertionError):
        expect(loc).to_be_visible(timeout=0.1)
    assert loc._session.timeouts.default == 7.0


# ------------------------------------------------------- the diagnostic survives to the message


def test_the_failure_message_carries_the_agents_diagnostic():
    """The near-miss list is the most useful thing in a red run; a type name alone threw it away."""
    loc = SlowResolvingLocator()
    with pytest.raises(AssertionError) as excinfo:
        expect(loc).to_be_visible(timeout=0.1)

    message = str(excinfo.value)
    assert "no object matched selector: QPushButton#nope" in message
    assert "ObjectNotFoundError" in message, "the root cause, not the TimeoutError wrapping it"


def test_the_root_cause_is_reported_not_the_wrapper():
    root = ObjectNotFoundError("gone")
    wrapped = LiberaQtTimeoutError("timed out")
    wrapped.__cause__ = root
    outer = LiberaQtTimeoutError("timed out again")
    outer.__cause__ = wrapped

    assert _root_cause(outer) is root


def test_root_cause_survives_a_cyclic_chain():
    a = LiberaQtError("a")
    b = LiberaQtError("b")
    a.__cause__ = b
    b.__cause__ = a
    assert _root_cause(a) in (a, b)


# ------------------------------------------------------- hidden and not-visible must agree


class VanishedLocator:
    def __init__(self):
        self._session = FakeSession()

    def _info(self):
        raise StaleObjectError("[stale] handle 'o4' no longer refers to a live object")

    def __repr__(self):
        return "<Locator QProgressBar>"


def test_a_destroyed_object_is_hidden():
    """`to_be_hidden` and `not_.to_be_visible` are read as synonyms; they must behave alike."""
    expect(VanishedLocator()).to_be_hidden(timeout=0.2)
    expect(VanishedLocator()).not_.to_be_visible(timeout=0.2)


def test_a_visible_object_is_not_hidden():
    with pytest.raises(AssertionError):
        expect(FakeLocator()).to_be_hidden(timeout=0.2)


# ------------------------------------------------------- what could not be read proves nothing


class OneLabel:
    """An agent whose application has a label, and only that, under ``QLabel#there``.

    Args:
        info: What it says about the label, over an ordinary one.
        appears_after: Searches that find nothing before the label is there.
        dead: Whether the application has crashed.
    """

    def __init__(self, info=None, appears_after=0, dead=False):
        self.timeouts = TimeoutPolicy(0.06)         # a second attempt, and no more
        self.calls = []
        self.info = {"class": "QLabel", "text": "Ready", "visible": True, "enabled": True,
                     **(info or {})}
        self.appears_after = appears_after
        self.dead = dead

    def call(self, cmd, params=None, timeout=None, selector=None):
        self.calls.append(cmd)
        if self.dead:
            raise ConnectionLostError("the connection to the agent was lost")
        if cmd == "object.find":
            if self.appears_after > 0:
                self.appears_after -= 1
                return {"handles": [], "near_misses": []}
            step = params["selector"]["steps"][0]
            if step.get("objectName") == "there":
                return {"handles": ["o1"]}
            if step.get("objectName") is None:
                return {"handles": ["o1", "o2"]}
            return {"handles": [], "near_misses": ["QLabel#there (name differs)"]}
        if cmd == "object.info":
            return self.info
        if cmd == "object.get_property":
            known = params["name"] in self.info
            hidden = self.info.get("secret") and params["name"] == "text"
            return {"value": self.info.get(params["name"]), "exists": known,
                    **({"secret": True} if hidden else {})}
        if cmd == "object.list_properties":
            return {"properties": [{"name": name} for name in self.info]}
        raise AssertionError(f"unexpected command {cmd}")

    def locator(self, selector):
        return Locator(self, parse(selector), "win")


#: Everything that has to read the object before it can say yes or no.
READS_THE_OBJECT = {
    "to_be_enabled": (),
    "to_be_disabled": (),
    "to_be_checked": (),
    "to_be_partially_checked": (),
    "to_have_text": ("Error",),
    "to_contain_text": ("Error",),
    "to_match_text": ("Err",),
    "to_have_property": ("text", "Error"),
    "to_have_value": (5,),
}


@pytest.mark.parametrize("name", READS_THE_OBJECT)
@pytest.mark.parametrize("negated", [False, True])
def test_nothing_is_asserted_about_an_object_that_is_not_there(name, negated):
    """`not_` used to pass at once: every error of reading the object counted as "not so".

    A misspelt selector, or a label that a new version of the application no longer has, made
    each negated assertion pass for ever.
    """
    checks = expect(OneLabel().locator("QLabel#statsu"))
    with pytest.raises(AssertionError) as excinfo:
        getattr(checks.not_ if negated else checks, name)(*READS_THE_OBJECT[name])
    message = str(excinfo.value)
    assert "no object matched selector: QLabel#statsu" in message
    assert "QLabel#there" in message, "the near misses are what shows the typo"


@pytest.mark.parametrize("name", ["to_be_visible", "to_be_hidden", *READS_THE_OBJECT])
@pytest.mark.parametrize("negated", [False, True])
def test_nothing_is_asserted_about_one_object_of_several(name, negated):
    checks = expect(OneLabel().locator("QLabel"))
    with pytest.raises(AssertionError, match="matched 2 objects"):
        getattr(checks.not_ if negated else checks, name)(*READS_THE_OBJECT.get(name, ()))


@pytest.mark.parametrize("name", ["to_be_visible", "to_be_hidden", "to_exist", "to_have_count",
                                  *READS_THE_OBJECT])
@pytest.mark.parametrize("negated", [False, True])
def test_a_crashed_application_fails_every_assertion_at_once(name, negated):
    """Both senses, and without waiting: nothing the application has can change any more."""
    arguments = {**READS_THE_OBJECT, "to_have_count": (0,)}.get(name, ())
    session = OneLabel(dead=True)
    checks = expect(session.locator("QLabel#there"))
    with pytest.raises(AssertionError, match="the connection to the agent was lost"):
        getattr(checks.not_ if negated else checks, name)(*arguments)
    assert len(session.calls) == 1, "it asked a dead application again"


def test_a_property_that_is_not_there_is_an_error_and_not_nothing():
    """``assert not box["chekced"]`` passed on every box, because a misspelt name read as None."""
    label = OneLabel().locator("QLabel#there")
    with pytest.raises(UnsupportedOperationError, match="has no property 'enbled'.*'enabled'"):
        label["enbled"]


def test_what_is_not_there_is_hidden_and_absent():
    """The assertions that are about its being there take an absent object for an answer."""
    missing = expect(OneLabel().locator("QLabel#statsu"))
    missing.to_be_hidden()
    missing.not_.to_be_visible()
    missing.not_.to_exist()
    missing.to_have_count(0)
    missing.not_.to_have_count(1)
    for there in (missing.to_be_visible, missing.not_.to_be_hidden, missing.to_exist,
                  missing.not_.to_have_count):
        with pytest.raises(AssertionError):
            there(*((0,) if there.__name__ == "to_have_count" else ()))


def test_a_negated_assertion_waits_for_the_object_to_appear():
    """What it reads once the object is there decides, not that it was missing before."""
    session = OneLabel(appears_after=2)
    expect(session.locator("QLabel#there"), timeout=10).not_.to_have_text("Error")
    assert session.calls.count("object.find") == 3


def test_an_assertion_about_a_state_the_object_lacks_fails_both_ways():
    """A label is neither checked nor unchecked, and has no value that could differ from 5."""
    label = expect(OneLabel().locator("QLabel#there"))
    for sense in (label, label.not_):
        with pytest.raises(AssertionError, match="cannot be checked"):
            sense.to_be_checked()
        with pytest.raises(AssertionError, match="cannot be checked"):
            sense.to_be_checked(False)
        with pytest.raises(AssertionError, match="no value"):
            sense.to_have_value(5)

    # A layout, say: Qt has no such property for it, so the agent sends null.
    neither = expect(OneLabel({"visible": None, "enabled": None}).locator("QLabel#there"))
    for sense in (neither, neither.not_):
        for name in ("to_be_visible", "to_be_hidden", "to_be_enabled", "to_be_disabled"):
            with pytest.raises(AssertionError, match="is neither"):
                getattr(sense, name)()


@pytest.mark.parametrize("checked, partially, passes", [
    (False, False, "unchecked"), (True, True, "dash"), (True, False, "checked")])
def test_a_box_that_shows_a_dash_is_neither_checked_nor_unchecked(checked, partially, passes):
    """Qt's ``checked`` property is true at the dash, so ``to_be_checked()`` passed on one."""
    box = expect(OneLabel({"checked": checked, "partially_checked": partially})
                 .locator("QLabel#there"))
    asserts = {"unchecked": lambda sense: sense.to_be_checked(False),
               "dash": lambda sense: sense.to_be_partially_checked(),
               "checked": lambda sense: sense.to_be_checked()}
    for state, assertion in asserts.items():
        right, wrong = (box, box.not_) if state == passes else (box.not_, box)
        assertion(right)
        with pytest.raises(AssertionError):
            assertion(wrong)


def test_a_misspelt_property_fails_both_ways_and_is_named():
    label = expect(OneLabel().locator("QLabel#there"))
    for sense in (label, label.not_):
        with pytest.raises(AssertionError, match="no property 'enbled'.*'enabled'"):
            sense.to_have_property("enbled", True)
    label.to_have_property("enabled", True)
    label.not_.to_have_property("enabled", False)
    label.to_have_property("enbled", None)          # the way to say that it is not set


# ------------------------------------------------------- texts, compared as each is read


def _passes(assertion, *arguments):
    """Whether an assertion holds, which its negation has to agree with."""
    outcomes = []
    for sense in (assertion.__self__, assertion.__self__.not_):
        try:
            getattr(sense, assertion.__name__)(*arguments)
        except AssertionError:
            outcomes.append(False)
        else:
            outcomes.append(True)
    assert outcomes[0] is not outcomes[1], "an assertion and its negation both held, or neither"
    return outcomes[0]


@pytest.mark.parametrize("field, holds, expected, passes", [
    (False, "Log  in\n now", "Log in now", True),       # a caption, however it is broken
    (False, " Log in ", "Log in", True),
    (True, "a  b", "a b", False),                       # what somebody typed is what counts
    (True, "a  b", "a  b", True),
    (True, " a", "a", False),
    (True, "one\ntwo", "one\ntwo", True),
    (True, "one\ntwo", "one two", False),
    (False, "Drag & Drop", "Drag & Drop", True),
    (False, "Drag & Drop", "Drag  Drop", False),        # an & was once dropped on both sides
    (False, "R&D", "RD", False),
    (True, "", "", True),
])
def test_a_field_is_compared_as_it_is_and_a_caption_as_it_reads(field, holds, expected, passes):
    thing = expect(OneLabel({"text": holds, "field": field}).locator("QLabel#there"))
    assert _passes(thing.to_have_text, expected) is passes


@pytest.mark.parametrize("field, holds, part, passes", [
    (False, "Log  in now", "in now", True),
    (True, "a  b", "a b", False),
    (True, "a  b", "  ", True),                         # two spaces are there to be found
    (False, "Ready", " ", False),                       # and say nothing about a caption
    (False, "Not ready", "  ", False),
    (False, "Drag & Drop", "&", True),
    (False, "Drag Drop", "&", False),
])
def test_a_part_of_a_text_is_looked_for_in_the_same_way(field, holds, part, passes):
    thing = expect(OneLabel({"text": holds, "field": field}).locator("QLabel#there"))
    assert _passes(thing.to_contain_text, part) is passes


def test_a_pattern_may_be_compiled_and_is_not_changed():
    field = expect(OneLabel({"text": "one\nTwo", "field": True}).locator("QLabel#there"))
    field.to_match_text(r"e\nT")
    field.to_match_text(re.compile("two", re.IGNORECASE))
    field.not_.to_match_text("^Two")                    # only (?m) makes ^ match at every line
    field.to_match_text("(?m)^Two$")
    with pytest.raises(AssertionError, match="expected: 'three'"):
        field.to_match_text(re.compile("three"))


#: Arguments that cannot be what the assertion means, whatever the object is like.
WRONG_TYPES = {
    "to_have_text": (None, 9, ["Ready"]),
    "to_contain_text": (None, 9),
    "to_match_text": (None, 9),
    "to_have_value": (None,),
    "to_have_count": ("3", True, None, 1.5),
    "to_be_checked": ("no", 0, None),
}


@pytest.mark.parametrize("name, argument", [
    (name, argument) for name, given in WRONG_TYPES.items() for argument in given])
@pytest.mark.parametrize("negated", [False, True])
def test_an_argument_of_the_wrong_type_is_a_mistake_and_no_verdict(name, argument, negated):
    """``to_have_text(None)`` passed on an empty label, and ``not_.to_have_text(9)`` on every one.

    ``to_have_value(None)`` passed on whatever has no value, and ``to_be_checked("no")`` asserted
    the opposite of what it says.
    """
    session = OneLabel({"text": "", "checked": True, "value": 9})
    checks = expect(session.locator("QLabel#there"))
    with pytest.raises(TypeError, match=re.escape(f"not {argument!r}")):
        getattr(checks.not_ if negated else checks, name)(argument)
    assert not session.calls, "it is wrong before anything is asked"


@pytest.mark.parametrize("name", ["to_contain_text", "to_match_text"])
def test_an_empty_text_is_contained_in_every_one(name):
    checks = expect(OneLabel().locator("QLabel#there"))
    for sense in (checks, checks.not_):
        with pytest.raises(InvalidArgumentError, match="everything contains"):
            getattr(sense, name)("")


def test_what_a_password_field_holds_is_in_no_message():
    """Reports of a test run are shown around: CI prints them, and a trace is uploaded."""
    session = OneLabel({"text": "hunter2", "field": True, "secret": True})
    field = expect(session.locator("QLabel#there"))
    field.to_have_text("hunter2")
    failing = [
        lambda: field.to_have_text("hunter3"),
        lambda: field.to_contain_text("unter3"),
        lambda: field.to_match_text("unter3$"),
        lambda: field.not_.to_have_text("hunter2"),
        lambda: field.to_have_property("text", "hunter3"),
        lambda: field.not_.to_have_property("text", "hunter2"),
    ]
    for assertion in failing:
        with pytest.raises(AssertionError) as excinfo:
            assertion()
        message = str(excinfo.value)
        assert "unter" not in message, message
        assert message.count("<the text of a password field, not shown>") == 2, message


# ------------------------------------------------------- one look at a time


@pytest.mark.parametrize("name", ["to_be_visible", "to_be_enabled", "to_be_checked"])
def test_an_attempt_reads_the_object_once(name):
    """The value compared and the value reported used to be two reads, which could differ."""
    session = OneLabel({"checked": True})
    getattr(expect(session.locator("QLabel#there")), name)()
    assert session.calls == ["object.find", "object.info"]


@pytest.mark.parametrize("read", ["Done", None, 3])
def test_what_was_read_from_an_object_cannot_be_asserted_about(read):
    """``expect(label.text)`` compared nothing: it timed out, or with ``not_`` passed at once."""
    with pytest.raises(TypeError, match="pass the object itself rather than what was read"):
        expect(read)
