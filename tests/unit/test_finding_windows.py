"""``app.window()`` waits for the very window that was asked for, and says which there are.

``index`` picks one of several with the same title. It was looked up in whatever list came first,
so ``app.window(title="Untitled", index=1)`` right after the click that opens the second one ended
in ``IndexError: list index out of range``, without waiting and without a word on the windows.
"""

import pytest

from liberaqt.application import Application
from liberaqt.errors import AmbiguousSelectorError, InvalidArgumentError
from liberaqt.errors import TimeoutError as LiberaQtTimeoutError
from liberaqt.waits import TimeoutPolicy
from liberaqt.window import Window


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
        self.listeners = []

    def on(self, event, handler):
        self.listeners.append(event)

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


def test_one_of_several_windows_with_a_title_has_to_be_named():
    """The first in the list was taken, and the list was in no order that anybody knew."""
    app = Desktop("Editor", "Untitled", "Untitled", open_at_first=3).app()
    with pytest.raises(LiberaQtTimeoutError, match="2 windows have the title 'Untitled'") as raised:
        app.window("Untitled")
    assert isinstance(raised.value.__cause__, AmbiguousSelectorError)
    assert "Give the index" in str(raised.value)
    assert app.window("Untitled", index=0).resolve() == "w1"
    assert app.window("Untitled", index=-1).resolve() == "w2"
    assert app.window().resolve() == "w0", "the oldest, without a title"


def test_a_window_that_is_waited_for_has_a_title():
    """``wait_for_window()`` returned the window that was there before the click."""
    app = Desktop("Editor", "Preferences").app()
    with pytest.raises(TypeError):
        app.wait_for_window()
    with pytest.raises(TypeError, match="takes a title, not None"):
        app.wait_for_window(None)
    assert app.wait_for_window("Preferences").resolve() == "w1"


def test_a_window_is_equal_to_itself_however_it_was_found():
    """``dialog not in app.windows`` held while the dialog was open, as every look made new ones."""
    desktop = Desktop("Editor", "Preferences", open_at_first=2)
    app = desktop.app()
    dialog = app.window("Preferences")
    assert dialog in app.windows and len({dialog, *app.windows}) == 2
    assert dialog != app.window("Editor")
    assert Window(Desktop(), "w1") not in app.windows, "another application's"
    desktop._titles = ("Editor",)
    assert dialog not in app.windows


def test_an_event_that_there_is_none_of_is_refused():
    """The callback was never called, which looks like an event that did not happen."""
    desktop = Desktop()
    app = desktop.app()
    before = len(desktop.listeners)
    with pytest.raises(InvalidArgumentError, match="no event 'window.open'; there are 'app.about"):
        app.on("window.open", print)
    app.on("window.opened", print)
    assert desktop.listeners[before:] == ["window.opened"]


def test_arguments_that_name_no_window_are_refused():
    app = Desktop("Editor", open_at_first=1).app()
    for which in ({"title": 9}, {"index": "0"}):
        with pytest.raises(TypeError):
            app.window(**which)
