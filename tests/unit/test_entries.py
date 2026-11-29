"""Listing what a combo box, a tab bar or a menu offers.

Before these existed, the only enumeration was the not-found error's "there is: ..." text, which
the Libero all-cores test had to parse with a regular expression to tell an installed core
("Instantiate in top_sd") from one that must be downloaded first ("Download"). These pin what
the client puts on the wire and what it hands back; what the agent reads is pinned live, in
``tests/e2e/qt/test_actions_live.py``.
"""

from liberaqt.locator import Locator
from liberaqt.selectors import parse
from liberaqt.waits import TimeoutPolicy
from liberaqt.window import MenuAction

ENTRIES = [
    {"text": "Zoom in", "enabled": True, "checked": False, "submenu": False},
    {"text": "Toolbars", "enabled": True, "checked": False, "submenu": True},
]


class RecordingSession:
    def __init__(self):
        self.timeouts = TimeoutPolicy(0.5)
        self.slowmo = 0.0
        self.calls = []
        self.idle_waits = 0

    def call(self, cmd, params=None, timeout=None, selector=None):
        self.calls.append((cmd, params or {}))
        if cmd == "object.find":
            return {"handles": ["o7"]}
        if cmd == "object.info":
            return {}
        return {"entries": ENTRIES}

    def wait_for_idle(self, **kw):
        self.idle_waits += 1


def test_options_and_tabs_read_the_widget_without_acting_on_it():
    session = RecordingSession()
    loc = Locator(session, parse("QComboBox"), "win")

    assert loc.options() == ["Zoom in", "Toolbars"]
    assert loc.tabs() == ["Zoom in", "Toolbars"]
    assert session.calls[1] == ("widget.entries", {"handle": "o7", "kind": "options"})
    assert session.calls[-1] == ("widget.entries", {"handle": "o7", "kind": "tabs"})
    assert session.idle_waits == 0, "reading opens nothing, so there is nothing to settle"


def test_a_menu_lists_its_path_and_settles_after_closing_it():
    session = RecordingSession()
    assert MenuAction(session, "w1", "View > Toolbars").entries() == ["Zoom in", "Toolbars"]
    assert session.calls == [("widget.menu_entries", {"window": "w1", "path": "View > Toolbars"})]
    assert session.idle_waits == 1


def test_a_menu_can_be_read_without_opening_it():
    session = RecordingSession()
    MenuAction(session, "w1", "View").entries(mode="synthetic")
    assert session.calls[0][1]["mode"] == "synthetic"


def test_a_context_menu_is_read_through_the_action_cycle():
    """A right-click is an action: resolved, checked for actionability, then performed."""
    session = RecordingSession()
    row = Locator(session, parse("QTreeView"), "win")

    assert row.context_menu_entries("Copy") == ["Zoom in", "Toolbars"]
    commands = [cmd for cmd, _ in session.calls]
    assert commands == ["object.find", "object.info", "widget.context_menu_entries"]
    assert session.calls[-1][1] == {"handle": "o7", "path": "Copy"}


def test_a_context_menu_can_be_opened_at_a_point():
    """A canvas that paints its own contents has nothing in its tree to aim at, only points."""
    session = RecordingSession()
    canvas = Locator(session, parse("NlvQWidget"), "win")

    canvas.context_menu_entries(position=(457.0, 193))
    canvas.context_menu("Promote to Top Level", position=(457, 193))
    entries_params = next(p for cmd, p in session.calls if cmd == "widget.context_menu_entries")
    menu_params = next(p for cmd, p in session.calls if cmd == "widget.context_menu")
    assert entries_params["pos"] == [457, 193]
    assert menu_params == {"handle": "o7", "path": "Promote to Top Level", "pos": [457, 193]}
