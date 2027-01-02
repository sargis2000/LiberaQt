"""Locator error diagnostics.

Regression cover for a client/agent protocol mismatch: the ambiguity diagnostic used to ask
``object.info`` for a plural ``handles`` list, while PROTOCOL.md defines it as singular
``handle``. The agent resolved the missing key to an empty handle and raised StaleObjectError,
which then replaced the AmbiguousSelectorError it was supposed to describe.

These use ``timeout=0``, which the retry engine documents as exactly one attempt, so each test
observes a single pass rather than however many the poll loop happens to fit in.
"""

import pytest

from liberaqt.errors import AmbiguousSelectorError, StaleObjectError
from liberaqt.errors import TimeoutError as LiberaQtTimeoutError
from liberaqt.locator import Locator
from liberaqt.selectors import parse
from liberaqt.waits import TimeoutPolicy
from liberaqt.window import Window


class RecordingSession:
    """Answers object.find with fixed handles and records every call it receives."""

    def __init__(self, handles, info_fails=False):
        self.timeouts = TimeoutPolicy(0.5)
        self.slowmo = 0.0
        self.calls = []
        self._handles = handles
        self._info_fails = info_fails

    def call(self, cmd, params=None, timeout=None, selector=None):
        self.calls.append((cmd, params or {}))
        if cmd == "object.find":
            return {"handles": list(self._handles)}
        if cmd == "object.info":
            if self._info_fails:
                raise StaleObjectError("handle no longer refers to a live object")
            return {"handle": params["handle"], "class": "QPushButton",
                    "text": f"button {params['handle']}"}
        raise AssertionError(f"unexpected command {cmd}")

    def info_params(self):
        return [params for cmd, params in self.calls if cmd == "object.info"]


def _resolve_once(session):
    """Resolve with a single attempt, returning the underlying (unwrapped) error."""
    with pytest.raises(LiberaQtTimeoutError) as exc:
        Locator(session, parse("QPushButton"), None).resolve(timeout=0)
    return exc.value.__cause__


class NothingFound(RecordingSession):
    """Finds nothing, and says which step of the selector nothing satisfied."""

    def __init__(self, failed_step, near_misses=()):
        super().__init__([])
        self._answer = {"handles": [], "failed_step": failed_step, "near_misses": near_misses}

    def call(self, cmd, params=None, timeout=None, selector=None):
        assert cmd == "object.find"
        return self._answer


@pytest.mark.parametrize("failed, part", [
    (0, "QDialog[text='Preferences']"), (1, "QGroupBox#fonts"), (2, "QPushButton:enabled")])
def test_the_part_of_a_selector_that_failed_is_named(failed, part):
    """The near misses were those of the last step: buttons, for a dialog that was not open."""
    selector = "QDialog[text='Preferences'] > QGroupBox#fonts QPushButton:enabled"
    session = NothingFound(failed, [{"class": "QDialog", "text": "Find"}])
    with pytest.raises(LiberaQtTimeoutError) as excinfo:
        Locator(session, parse(selector), "w1").resolve(timeout=0)
    message = str(excinfo.value.__cause__)
    assert f"no object matched selector: {selector}\n  nothing matched its part {part}\n" in message
    assert "'text': 'Find'" in message


def test_a_selector_of_one_part_needs_no_such_line():
    with pytest.raises(LiberaQtTimeoutError) as excinfo:
        Locator(NothingFound(0), parse("QPushButton#ko"), "w1").resolve(timeout=0)
    assert "its part" not in str(excinfo.value)


def test_a_message_says_in_what_was_searched():
    """``no object matched selector: QPushButton`` left out in which window, row or match."""
    session = NothingFound(0)
    window = Window(session, "w1", {"title": "Find and Replace"})
    found = Locator(session, parse("QGroupBox"), None).nth(2)
    for scope, where in ((window, "window 'Find and Replace'"), (found, "QGroupBox:nth(2)")):
        assert repr(scope.locator("QPushButton#ko")) == f"<Locator QPushButton#ko in {where}>"
    with pytest.raises(LiberaQtTimeoutError, match="QPushButton#ko in window 'Find and Replace'"):
        window.locator("QPushButton#ko").resolve(timeout=0)
    assert repr(Window(session, "w1")) == "<Window 'w1'>"


def test_the_text_of_a_password_field_is_not_among_what_tells_objects_apart():
    session = RecordingSession(["o1", "o2"])
    session.call = lambda cmd, params=None, timeout=None, selector=None: (
        {"handles": ["o1", "o2"]} if cmd == "object.find"
        else {"class": "QLineEdit", "text": "hunter2", "secret": params["handle"] == "o1",
              "field": True})
    message = str(_resolve_once(session))
    assert message.count("hunter2") == 1, message
    assert "{'handle': 'o1', 'class': 'QLineEdit'}" in message


def test_ambiguous_selector_describes_each_candidate_singly():
    session = RecordingSession(["o1", "o2", "o3"])
    cause = _resolve_once(session)

    assert isinstance(cause, AmbiguousSelectorError)
    params = session.info_params()
    assert len(params) == 3, "each candidate needs its own object.info call"
    # The whole point: singular `handle`, per PROTOCOL.md -- never a plural `handles` list.
    assert all("handles" not in p and "handle" in p for p in params)
    assert [p["handle"] for p in params] == ["o1", "o2", "o3"]

    message = str(cause)
    assert "matched 3 objects" in message
    assert "button o2" in message, "candidate descriptions belong in the message"


def test_failing_diagnostic_does_not_replace_the_real_error():
    """A broken diagnostic must not mask the failure it exists to explain."""
    session = RecordingSession(["o1", "o2"], info_fails=True)
    cause = _resolve_once(session)

    assert isinstance(cause, AmbiguousSelectorError), "ambiguity must survive a failing describe"
    assert "matched 2 objects" in str(cause)


def test_candidate_list_is_capped_but_the_count_is_not():
    session = RecordingSession([f"o{i}" for i in range(12)])
    cause = _resolve_once(session)

    message = str(cause)
    assert "matched 12 objects" in message, "the reported count is real, not the display cap"
    assert "... and 4 more" in message
    assert len(session.info_params()) == 8, "only the shown candidates are fetched"


def test_nth_selects_without_asking_for_diagnostics():
    session = RecordingSession(["o1", "o2", "o3"])
    assert Locator(session, parse("QPushButton"), None).nth(1).resolve(timeout=0) == "o2"
    assert not session.info_params(), "nth() is unambiguous; no diagnostics needed"