"""Listing what a combo box, a tab bar or a menu offers.

Before these existed, the only enumeration was the not-found error's "there is: ..." text, which
the Libero all-cores test had to parse with a regular expression to tell an installed core
("Instantiate in top_sd") from one that must be downloaded first ("Download"). These pin what
the client puts on the wire and what it hands back; what the agent reads is pinned live, in
``tests/e2e/qt/test_actions_live.py``.
"""

import pytest

from liberaqt.errors import (
    AmbiguousSelectorError,
    InvalidArgumentError,
    NotActionableError,
    ObjectNotFoundError,
)
from liberaqt.expect import expect
from liberaqt.locator import Locator
from liberaqt.selectors import parse
from liberaqt.waits import TimeoutPolicy
from liberaqt.window import MenuAction

ENTRIES = [
    {"text": "Zoom in", "enabled": True, "checkable": False, "checked": False, "submenu": False},
    {"text": "Toolbars", "enabled": True, "checkable": False, "checked": False, "submenu": True},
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


UNDO = {"text": "Undo", "enabled": False, "checkable": False, "checked": False, "submenu": False}
TOOLBAR = {"text": "Toolbar", "enabled": True, "checkable": True, "checked": True,
           "submenu": False}


@pytest.mark.parametrize("path, holds, fails", [
    ("Edit > Undo", ["to_be_disabled", "to_be_visible", "to_exist"],
     ["to_be_enabled", "to_be_hidden"]),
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


def test_an_entry_that_cannot_be_ticked_is_neither_ticked_nor_not():
    """``to_be_checked(False)`` passed on "File > Open", which says nothing about any state."""
    entry = MenuAction(RecordingSession([UNDO, TOOLBAR]), "w1", "Edit > Undo")
    for sense in (expect(entry), expect(entry).not_):
        for checked in (True, False):
            with pytest.raises(AssertionError, match="cannot be checked or unchecked"):
                sense.to_be_checked(checked, timeout=0)
    assert entry.is_checked is False, "there is no tick beside it"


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


# ------------------------------------------------------------------ entries that read the same


def _paste(enabled):
    return {**UNDO, "text": "Paste", "enabled": enabled}


def test_one_of_several_entries_that_read_the_same_has_to_be_named():
    """The first was read, whichever was meant, and nothing said that there are others."""
    session = RecordingSession([_paste(False), UNDO, _paste(True)])
    with pytest.raises(AmbiguousSelectorError) as excinfo:
        MenuAction(session, "w1", "Edit > Paste").is_enabled    # noqa: B018
    message = str(excinfo.value)
    assert "2 menu entries under Edit read 'Paste'" in message
    assert "'Paste [0]', 'Paste [2]'" in message
    assert ".first" not in message, "an entry has no such thing"
    assert MenuAction(session, "w1", "Edit > Paste [0]").is_enabled is False
    assert MenuAction(session, "w1", "Edit > Paste [2]").is_enabled is True
    with pytest.raises(AssertionError, match="2 menu entries under Edit read 'Paste'"):
        expect(MenuAction(session, "w1", "Edit > Paste")).to_exist(timeout=0)


def test_the_place_of_an_entry_counts_the_ones_that_entries_lists():
    entry = MenuAction(RecordingSession([_paste(False), UNDO, _paste(True)]), "w1", "Edit")
    for at, caption in enumerate(entry.entries()):
        MenuAction(entry._session, "w1", f"Edit > {caption} [{at}]").is_enabled  # noqa: B018
    for wrong in ("Paste [1]", "Paste [3]", "Undo [0]"):
        with pytest.raises(ObjectNotFoundError, match="there is: Paste, Undo, Paste"):
            MenuAction(entry._session, "w1", f"Edit > {wrong}").is_enabled  # noqa: B018


def test_an_entry_whose_caption_ends_like_a_place_is_that_entry():
    """Window menus list "notes.txt [2]", and that is a caption before it is a place."""
    session = RecordingSession([_paste(False), _paste(False), {**UNDO, "text": "Paste [1]",
                                                               "enabled": True}])
    assert MenuAction(session, "w1", "Edit > Paste [1]").is_enabled is True


# ------------------------------------------------------------------ choosing, by one thing


@pytest.mark.parametrize("choose", [
    lambda thing, **which: thing.select_option(**which),
    lambda thing, **which: thing.select_tab(**which),
    lambda thing, **which: thing.select_item(**{"row" if name == "index" else name: value
                                                for name, value in which.items()}),
], ids=["select_option", "select_tab", "select_item"])
def test_what_to_choose_is_given_once(choose):
    """``select_option()`` chose the first, and ``select_tab("A", index=2)`` one of the two."""
    session = RecordingSession()
    thing = Locator(session, parse("QWidget"), "win")
    for which in ({}, {"text": "A", "index": 2}):
        with pytest.raises(InvalidArgumentError, match="takes one of .* and only one"):
            choose(thing, **which)
    with pytest.raises(InvalidArgumentError, match="counted from 0"):
        choose(thing, index=-1)
    for which in ({"text": 9}, {"index": "2"}, {"index": True}):
        with pytest.raises(TypeError):
            choose(thing, **which)
    assert not session.calls
    choose(thing, text="")                          # an entry may well read nothing
    choose(thing, index=0)
    sent = [params for cmd, params in session.calls if cmd.startswith("widget.")]
    assert [next(value for name, value in params.items() if name != "handle")
            for params in sent] == ["", 0]
