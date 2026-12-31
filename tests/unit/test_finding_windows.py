"""``app.window()`` waits for the very window that was asked for, and says which there are.

``index`` picks one of several with the same title. It was looked up in whatever list came first,
so ``app.window(title="Untitled", index=1)`` right after the click that opens the second one ended
in ``IndexError: list index out of range``, without waiting and without a word on the windows.
"""

import pytest

from liberaqt.application import Application
from liberaqt.errors import TimeoutError as LiberaQtTimeoutError
from liberaqt.waits import TimeoutPolicy


class Desktop:
    """An application whose windows open one after the other, one with each look at them.

    Args:
        titles: The title of each window, in the order they open.
        open_at_first: How many of them are there from the start.
    """

    def __init__(self, *titles, open_at_first=0):
        self.timeouts = TimeoutPolicy(0.3)
        self.transport = self
        self.looks = 0
        self._titles, self._open = titles, open_at_first

    def on(self, event, handler):
        pass

    def call(self, cmd, params=None, **kw):
        assert cmd == "window.list"
        shown = self._titles[:self._open + self.looks]
        self.looks += 1
        return [{"handle": f"w{number}", "title": title} for number, title in enumerate(shown)]

    def app(self):
        return Application(self)


@pytest.mark.parametrize("which, handle, looks", [
    ({}, "w0", 2), ({"index": 1}, "w1", 3), ({"index": -1}, "w0", 2),
    ({"title": "Untitled"}, "w1", 3), ({"title": "Untitled", "index": 1}, "w2", 4)])
def test_a_window_is_waited_for(which, handle, looks):
    desktop = Desktop("Editor", "Untitled", "Untitled")
    assert desktop.app().window(**which).resolve() == handle
    assert desktop.looks == looks


@pytest.mark.parametrize("which, message", [
    ({"title": "Untiteld"}, "no window matching title='Untiteld'; there is: 'Editor', 'Untitled'"),
    ({"title": "Untitled", "index": 1},
     "only 1 window matching title='Untitled', so none with index=1; there is: 'Editor', 'Untitl"),
    ({"index": 2}, "only 2 windows, so none with index=2; there is: 'Editor', 'Untitled'"),
])
def test_what_there_is_instead_is_said(which, message):
    with pytest.raises(LiberaQtTimeoutError) as excinfo:
        Desktop("Editor", "Untitled", open_at_first=2).app().window(**which)
    assert message in str(excinfo.value)


def test_an_application_without_a_window_says_so():
    with pytest.raises(LiberaQtTimeoutError, match="no window; there is: none"):
        Desktop().app().window(timeout=0)
