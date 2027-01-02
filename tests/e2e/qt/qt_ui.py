"""What several of the live Qt suites do: bring a dock to the front, and read a refusal."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from liberaqt import LiberaQtError

#: The filter box of Assistant's Bookmarks dock: visible, enabled, empty, and wired to nothing
#: destructive. The ideal scratchpad for text input, once `show_dock` has its dock in front.
FILTER = "QLineEdit#lineEdit"


def show_dock(win, caption: str) -> None:
    """Bring a tabified dock to the front, by clicking its tab as a user would.

    Assistant tabifies its docks, and Qt parks the inactive pages at negative coordinates -- so
    a widget in a background dock is `isVisible()` while sitting somewhere no click could ever
    reach. Native actionability refuses it with "outside its window's on-screen area", which is
    correct, and is the single most likely reason a dock-hosted widget looks unclickable.

    Called per test rather than once per session on purpose: only one dock can be in front at a
    time, so a test that needs Contents undoes what a test needing Bookmarks just did. Making it
    explicit at the point of use is what stops the two quietly fighting over the tab bar.

    Selecting the tab is itself a real click on the tab rectangle, so this doubles as the
    tabified-dock case of `select_tab`.
    """
    for bar in win.locator("QTabBar").all():
        if bar.is_visible and caption in bar.tabs():
            bar.select_tab(text=caption)
            return
    pytest.skip(f"no visible tab bar carries a {caption!r} tab in this Assistant layout")


def refusal(call: Callable[[], object]) -> LiberaQtError:
    """The error a call ends in, without the timeouts wrapped around it."""
    with pytest.raises(LiberaQtError) as excinfo:
        call()
    error = excinfo.value
    while error.__cause__ is not None:
        error = error.__cause__
    return error
