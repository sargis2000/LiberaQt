"""Listing what a combo box, a tab bar or a menu offers.

Before these existed, the only enumeration was the not-found error's "there is: ..." text, which
the Libero all-cores test had to parse with a regular expression to tell an installed core
("Instantiate in top_sd") from one that must be downloaded first ("Download"). These pin what
the client puts on the wire and what it hands back; what the agent reads is pinned live, in
``tests/e2e/qt/test_actions_live.py``.
"""

import pytest

from liberaqt.errors import NotActionableError, ObjectNotFoundError
from liberaqt.expect import expect
from liberaqt.locator import Locator
from liberaqt.selectors import parse
from liberaqt.waits import TimeoutPolicy
from liberaqt.window import MenuAction

ENTRIES = [
    {"text": "Zoom in", "enabled": True, "checked": False, "submenu": False},
    {"text": "Toolbars", "enabled": True, "checked": False, "submenu": True},
]


class RecordingSession:
    """Answers every listing with the same entries.

    Args:
        entries: What each menu, combo box and tab bar offers.
        refuses: The error that a listing raises instead.
    """

    def __init__(self, entries=ENTRIES, refuses=None):
        self.timeouts = TimeoutPolicy(0.5)
        self.slowmo = 0.0
        self.calls = []
        self.idle_waits = 0
        self._entries, self._refuses = entries, refuses

    def call(self, cmd, params=None, timeout=None, selector=None):
        self.calls.append((cmd, params or {}))
        if cmd == "object.find":
            return {"handles": ["o7"]}
        if cmd == "object.info":
            return {}
        if self._refuses:
            raise self._refuses
        return {"entries": self._entries}

    def wait_for_idle(self, **kw):
        self.idle_waits += 1
        assert self.timeouts.default > 0, "a menu that has just closed is never idle at once"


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


# ------------------------------------------------------------------ one entry of a menu


@pytest.mark.parametrize("path, menu, enabled, checked", [
    ("Edit > Undo", "Edit", False, False),
    ("View > Toolbars > Navigation", "View > Toolbars", True, True),
    ("File", "", True, False),
])
def test_an_entry_is_read_in_the_menu_that_it_is_in(path, menu, enabled, checked):
    """``is_enabled`` was what the entry had been the last time its menu was open."""
    session = RecordingSession([
        {"text": "Undo", "enabled": False, "checked": False, "submenu": False},
        {"text": "Navigation", "enabled": True, "checked": True, "submenu": False},
        {"text": "File", "enabled": True, "checked": False, "submenu": True},
    ])
    entry = MenuAction(session, "w1", path)

    assert (entry.is_enabled, entry.is_checked) == (enabled, checked)
    assert session.calls == [("widget.menu_entries", {"window": "w1", "path": menu})] * 2
    assert session.idle_waits == 2, "the menu was opened and closed for it"


@pytest.mark.parametrize("read", ["is_enabled", "is_checked"])
def test_an_entry_that_is_not_there_is_not_simply_disabled(read):
    """``assert not menu(...).is_enabled`` passed on a misspelt path."""
    with pytest.raises(ObjectNotFoundError, match="'Zoom inn' under View; there is: Zoom in, Too"):
        getattr(MenuAction(RecordingSession(), "w1", "View > Zoom inn"), read)
    with pytest.raises(ValueError, match="give the path of an entry"):
        getattr(MenuAction(RecordingSession(), "w1", " > "), read)


def test_an_entry_beneath_a_disabled_menu_cannot_be_chosen():
    session = RecordingSession(
        refuses=NotActionableError("Recent is disabled", data={"disabled": True}))
    entry = MenuAction(session, "w1", "File > Recent > first.txt")
    assert entry.is_enabled is False
    with pytest.raises(NotActionableError):
        entry.is_checked    # noqa: B018 - reading it is what raises


def test_a_menu_behind_a_dialog_is_an_error_not_a_disabled_entry():
    """The entry would be enabled as soon as the dialog is closed, so False would mislead."""
    session = RecordingSession(
        refuses=NotActionableError("the dialog 'Save changes?' is in front of it"))
    with pytest.raises(NotActionableError, match="Save changes"):
        MenuAction(session, "w1", "File > Save").is_enabled    # noqa: B018


# ------------------------------------------------------------------ assertions about an entry


UNDO = {"text": "Undo", "enabled": False, "checked": False, "submenu": False}
TOOLBAR = {"text": "Toolbar", "enabled": True, "checked": True, "submenu": False}


@pytest.mark.parametrize("path, holds, fails", [
    ("Edit > Undo", ["to_be_disabled", "to_be_visible", "to_exist"],
     ["to_be_enabled", "to_be_hidden", "to_be_checked"]),
    ("View > Toolbar", ["to_be_enabled", "to_be_checked", "to_exist"],
     ["to_be_disabled", "to_be_hidden", "to_be_partially_checked"]),
])
def test_an_entry_can_be_asserted_about(path, holds, fails):
    """This worked for "enabled" by accident, and nothing would have said when it stopped."""
    entry = MenuAction(RecordingSession([UNDO, TOOLBAR]), "w1", path)
    for name in holds:
        getattr(expect(entry), name)(timeout=0)
        with pytest.raises(AssertionError, match=f"expected <MenuAction {path!r}> not to"):
            getattr(expect(entry).not_, name)(timeout=0)
    for name in fails:
        getattr(expect(entry).not_, name)(timeout=0)
        with pytest.raises(AssertionError, match=f"expected <MenuAction {path!r}> to"):
            getattr(expect(entry), name)(timeout=0)


def test_an_entry_that_is_not_there_only_passes_as_absent():
    entry = MenuAction(RecordingSession([UNDO]), "w1", "Edit > Undoo")
    expect(entry).not_.to_exist(timeout=0)
    expect(entry).to_be_hidden(timeout=0)
    for claim in ("to_be_enabled", "to_be_disabled", "to_be_checked"):
        for sense in (expect(entry), expect(entry).not_):
            with pytest.raises(AssertionError, match="no menu entry 'Undoo' under Edit; there is"):
                getattr(sense, claim)(timeout=0)


def test_an_assertion_waits_for_an_entry_to_change():
    session = RecordingSession([dict(UNDO)])

    class Later(MenuAction):
        def _read(self, path, mode=None):
            entries = super()._read(path, mode)
            entries[0]["enabled"] = len(session.calls) > 2      # after two looks at the menu
            return entries

    expect(Later(session, "w1", "Edit > Undo")).to_be_enabled(timeout=5)
    assert len(session.calls) == 3


def test_an_entry_beneath_a_disabled_menu_passes_as_disabled():
    session = RecordingSession(
        refuses=NotActionableError("Recent is disabled", data={"disabled": True}))
    entry = MenuAction(session, "w1", "File > Recent > first.txt")
    expect(entry).to_be_disabled(timeout=0)
    with pytest.raises(AssertionError, match="Recent is disabled"):
        expect(entry).to_be_checked(timeout=0)
