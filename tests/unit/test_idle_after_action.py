"""An action that was delivered must not be reported like one that never happened.

Every action ends by waiting for the application to go idle, and that wait follows the session
timeout, not the action's ``timeout=`` (which bounds finding the target and its actionability).
When the application stays busy -- Libero is busy for as long as the core configurator a click
opened stays open -- the wait times out *after* the click landed.

Measured on Libero while this was live: ``ok.click(timeout=3)`` took 20 s and raised a plain
``TimeoutError``, the same class and shape as a click that never found its button. The caller
could not tell "nothing happened" from "it happened and the application is still working", and
retrying the latter clicks twice.
"""

import pytest

from liberaqt import LiberaQtTimeoutError
from liberaqt.errors import IdleTimeoutError
from liberaqt.errors import TimeoutError as AgentTimeoutError
from liberaqt.locator import Locator
from liberaqt.selectors import parse
from liberaqt.session import Session
from liberaqt.waits import TimeoutPolicy


class BusyAfterwards:
    """Finds and clicks the button, then reports the application never settled."""

    def __init__(self):
        self.timeouts = TimeoutPolicy(0.5)
        self.slowmo = 0.0
        self.clicks = 0

    def call(self, cmd, params=None, timeout=None, selector=None):
        if cmd == "object.find":
            return {"handles": ["ok"]}
        if cmd == "object.info":
            return {}
        if cmd == "input.click":
            self.clicks += 1
            return {}
        raise AssertionError(f"unexpected command {cmd}")

    def wait_for_idle(self, **kw):
        raise IdleTimeoutError("[timeout] UI did not become idle within 500 ms")


def test_a_click_that_landed_says_so_when_the_application_stays_busy():
    session = BusyAfterwards()
    with pytest.raises(IdleTimeoutError) as excinfo:
        Locator(session, parse("QPushButton[text='OK']"), "win").click(timeout=3)

    assert session.clicks == 1
    message = str(excinfo.value)
    assert "input.click" in message and "was performed" in message
    assert "QPushButton[text='OK']" in message


def test_it_is_still_a_timeout_but_never_retried():
    """Still a TimeoutError, so existing handlers keep working.

    Never retried, though: a retry would perform the action a second time.
    """
    assert issubclass(IdleTimeoutError, LiberaQtTimeoutError)
    assert IdleTimeoutError.retryable is False


class TimesOut:
    """A transport whose idle wait runs out, as the agent reports it."""

    def __init__(self):
        self.history = []

    def call(self, cmd, params=None, timeout=None, selector=None):
        assert cmd == "sync.wait_idle"
        raise AgentTimeoutError("[timeout] UI did not become idle within 500 ms")


def test_the_idle_wait_asks_only_for_what_an_agent_looks_at():
    """Animations and network traffic were asked for as well, and no agent has ever seen either."""
    sent = []

    class Transport:
        def call(self, cmd, params=None, timeout=None, selector=None):
            sent.append((cmd, params))

    session = Session(Transport(), default_timeout=0.5)
    session.wait_for_idle()
    session.wait_for_idle(timeout=30, quiet_ms=200)
    assert sent == [("sync.wait_idle", {"quiet_ms": 50, "timeout_ms": 500}),
                    ("sync.wait_idle", {"quiet_ms": 200, "timeout_ms": 30_000})]


def test_the_session_reports_an_idle_wait_that_ran_out_as_such():
    session = Session(TimesOut(), default_timeout=0.5)
    with pytest.raises(IdleTimeoutError, match="did not become idle"):
        session.wait_for_idle()
