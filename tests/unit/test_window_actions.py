"""What a window does as a whole: close, resize and move, and its menu bar.

What the agent makes of each is measured live, in ``tests/e2e/qt/``. These pin what is sent, and
what the client does with the answers.
"""

import time

import pytest

from liberaqt.errors import LiberaQtTimeoutError, NotActionableError, StaleObjectError
from liberaqt.waits import TimeoutPolicy
from liberaqt.window import Window


class OneWindow:
    """An application with one window, which a dialog may be in front of.

    Args:
        kind: ``"widget"`` or ``"quick"``.
        dialog_for: How many times closing the window is refused, because of the dialog.
        closed: Whether the window has closed already.
    """

    def __init__(self, kind="widget", dialog_for=0, closed=False):
        self.timeouts = TimeoutPolicy(0.3)
        self.calls = []
        self.idle_waits = 0
        self._kind, self._dialog_for, self._closed = kind, dialog_for, closed

    def call(self, cmd, params=None, timeout=None, selector=None):
        self.calls.append((cmd, params))
        if cmd == "object.info":
            return {"window_type": self._kind}
        if cmd == "object.invoke":
            if self._closed:
                raise StaleObjectError("[stale] object w1 has been destroyed")
            if self._dialog_for > 0:
                self._dialog_for -= 1
                raise NotActionableError("the window cannot be closed: the dialog 'Save changes?' "
                                         "is in front of it")
        return {}

    def wait_for_idle(self, **how):
        self.idle_waits += 1

    def sent(self, cmd):
        return [params for name, params in self.calls if name == cmd]


def test_a_window_behind_a_dialog_is_closed_once_the_dialog_has_gone():
    """It called ``QWidget::close()``, which no dialog stops, and the application then ended.

    A user's click on the close button does nothing there, so the test saw what no user can do.
    """
    session = OneWindow(dialog_for=2)
    Window(session, "w1").close(timeout=5)
    assert session.sent("object.invoke") == [
        {"handle": "w1", "method": "__close", "args": []}] * 3
    assert session.idle_waits == 1


def test_a_dialog_that_stays_is_named():
    session = OneWindow(dialog_for=10_000)
    window = Window(session, "w1", {"title": "Editor"})
    with pytest.raises(LiberaQtTimeoutError, match="closing window 'Editor'") as excinfo:
        window.close(timeout=0.1)
    assert "'Save changes?' is in front of it" in str(excinfo.value)
    assert session.idle_waits == 0


def test_a_window_that_has_closed_cannot_be_closed_again():
    """Said at once: it does not come back, so there is nothing to wait for."""
    session = OneWindow(closed=True)
    started = time.monotonic()
    with pytest.raises(StaleObjectError):
        Window(session, "w1").close(timeout=30)
    assert time.monotonic() - started < 5
    assert len(session.calls) == 1


@pytest.mark.parametrize("kind, written", [
    ("widget", [("size", [640, 480]), ("pos", [10, 20])]),
    # These have no such property, and writing one that is not there was no error.
    ("quick", [("width", 640), ("height", 480), ("x", 10), ("y", 20)]),
])
def test_a_window_is_resized_and_moved_by_the_properties_that_it_has(kind, written):
    session = OneWindow(kind)
    window = Window(session, "w1")
    window.resize(640, 480)
    window.move(10, 20)
    assert [(params["name"], params["value"])
            for params in session.sent("object.set_property")] == written


def test_the_path_of_a_menu_is_a_text():
    window = Window(OneWindow(), "w1")
    with pytest.raises(TypeError, match="a menu path is a text, not None"):
        window.menu(None)
    with pytest.raises(TypeError):
        window.menu(["File", "Open"])
