"""An action is sent once, whatever becomes of the answer.

An agent answers an action when the application has handled it. One that is busy for longer than
the client waits leaves the client with no answer, and the action was then sent again for as long
as its ``timeout=`` allowed, while the first one was still being carried out.

Measured on Qt Designer (5.15.0) while this was live, with a session timeout of one second:
``field.type(4500 characters, timeout=20)`` raised a ``TimeoutError`` after 21.4 s, and the field
then held 9000 characters. The text had arrived twice.
"""

import time

import pytest

from liberaqt.errors import LiberaQtError, NotActionableError, StaleObjectError
from liberaqt.errors import TimeoutError as LiberaQtTimeoutError
from liberaqt.locator import Locator
from liberaqt.selectors import parse
from liberaqt.waits import TimeoutPolicy


def _no_answer(cmd):
    """What the transport raises when the reply to a command does not come."""
    return LiberaQtTimeoutError(f"no response to {cmd} within 5.5s", data={"unanswered": cmd},
                                hint="The GUI thread is probably blocked.")


class Application:
    """An application with one field, whose replies are scripted.

    Args:
        failures: For a command, the errors that answer it before it succeeds.
    """

    def __init__(self, **failures):
        self.timeouts = TimeoutPolicy(0.5)
        self.slowmo = 0.0
        self.calls = []
        self._failures = {cmd.replace("__", "."): errors for cmd, errors in failures.items()}

    def call(self, cmd, params=None, timeout=None, selector=None):
        self.calls.append((cmd, timeout))
        if self._failures.get(cmd):
            raise self._failures[cmd].pop(0)
        return {"handles": ["field"]} if cmd == "object.find" else {}

    def wait_for_idle(self, **kw):
        pass

    def sent(self, cmd):
        return [timeout for name, timeout in self.calls if name == cmd]

    @property
    def field(self):
        return Locator(self, parse("QLineEdit#name"), "win")


def test_an_action_without_an_answer_is_not_sent_again():
    app = Application(input__type_text=[_no_answer("input.type_text")] * 9)
    with pytest.raises(LiberaQtTimeoutError) as excinfo:
        app.field.type("hello", timeout=3)

    assert len(app.sent("input.type_text")) == 1
    message = str(excinfo.value)
    assert "input.type_text on QLineEdit#name was sent" in message
    assert "may still be" in message, "the caller has to know that it may have happened"
    assert "GUI thread is probably blocked" in message


@pytest.mark.parametrize("use", [
    lambda there, missing: there.drag_to(missing, timeout=0.1),
    lambda there, missing: missing.wait_for_signal("finished", timeout=0.1),
], ids=["what to drop on", "what emits a signal"])
def test_what_an_action_needs_is_waited_for_as_long_as_the_action_says(use):
    """The lookup of either had no time limit but the session's, whatever ``timeout=`` said."""
    app = Application()
    app.timeouts = TimeoutPolicy(30)
    find = app.call
    app.call = lambda cmd, params=None, timeout=None, selector=None: (
        {"handles": []} if cmd == "object.find" and "gone" in str(params) else
        find(cmd, params, timeout, selector))
    begun = time.monotonic()
    with pytest.raises(LiberaQtTimeoutError, match="gone"):
        use(app.field, Locator(app, parse("QLabel#gone"), "win"))
    assert time.monotonic() - begun < 5
    assert not app.sent("input.drag") and not app.sent("sync.wait_signal")


def test_an_action_that_ended_in_an_error_of_its_own_is_not_sent_again():
    """An exception out of the application's own slot arrives as `internal`: the click was made."""
    app = Application(input__click=[LiberaQtError("[internal] std::bad_alloc")] * 9)
    with pytest.raises(LiberaQtError, match="bad_alloc"):
        app.field.click(timeout=3)
    assert len(app.sent("input.click")) == 1


def test_a_text_cut_short_is_not_typed_again_from_the_start():
    """The dialog closed at the Return that the text begins with. Typing it again reaches nobody."""
    app = Application(input__type_text=[StaleObjectError(
        "[stale] the window closed after 1 of 4 characters", data={"typed": 1})] * 9)
    with pytest.raises(StaleObjectError, match="after 1 of 4"):
        app.field.type("\nabc", timeout=3)
    assert len(app.sent("input.type_text")) == 1


def test_slow_typing_is_given_the_time_that_it_takes():
    app = Application()
    app.field.type("abcd", delay=2)
    waited, = app.sent("input.type_text")
    assert waited == pytest.approx(0.5 + 8, abs=0.2)


def test_what_is_refused_before_anything_is_done_is_still_tried_again():
    """The agent says that it did nothing, which is what the waiting is for."""
    app = Application(input__click=[NotActionableError("[not_actionable] covered by QMenu")] * 2)
    app.field.click(timeout=3)
    assert len(app.sent("input.click")) == 3


def test_a_question_without_an_answer_is_asked_again():
    """Finding the field and looking whether it can be clicked change nothing."""
    app = Application(object__info=[_no_answer("object.info")], object__find=[_no_answer("find")])
    app.field.click(timeout=3)
    assert len(app.sent("input.click")) == 1


@pytest.mark.parametrize(("timeout", "allowed"), [(None, 0.5), (0, 0.5), (0.1, 0.5), (60, 60)])
def test_the_answer_is_waited_for_as_long_as_the_action_may_take(timeout, allowed):
    """``timeout=60`` says that this click may take a minute, and the session's is the least."""
    app = Application()
    app.field.click(timeout=timeout)
    waited, = app.sent("input.click")
    assert waited == pytest.approx(allowed, abs=0.2)
