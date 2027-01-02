# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""Window handle. Also serves as the root Locator for its object tree."""

from __future__ import annotations

import os
import re
import time
from typing import TYPE_CHECKING, Any

from . import _args
from . import selectors as sel
from .errors import (
    AmbiguousSelectorError,
    InvalidArgumentError,
    NotActionableError,
    ObjectNotFoundError,
    StaleObjectError,
)
from .locator import Locator, SelectorLike
from .protocol import Cmd
from .waits import retry, settle

if TYPE_CHECKING:
    from .keyboard import Keyboard
    from .mouse import Mouse
    from .session import Session
    from .suggest import Inspection


class Window(Locator):
    """A top-level window, and the root of the object tree searched inside it.

    Being a ``Locator`` itself means ``win.locator(...)`` searches this window's subtree. A window
    is never among its own descendants, so a selector can never match the window it is searched in;
    reach windows through ``Application.window()`` instead.

    Args:
        session: The wire session used for every command.
        handle: The agent's handle for this window.
        info: Details already known from ``window.list``, so ``__repr__()`` costs no round trip.
    """

    def __init__(self, session: Session, handle: str, info: dict[str, Any] | None = None):
        super().__init__(session, sel.Selector(steps=[], source=f"window {handle}"), handle)
        self._handle = handle
        self._cached = info or {}

    # ------------------------------------------------------------------ identity
    def resolve(self, *, timeout: float | None = None) -> str:
        """Return this window's handle.

        Overrides the locator's search: a window is already resolved, so there is nothing to
        wait for and ``timeout`` is ignored.

        Args:
            timeout: Accepted for signature compatibility, and unused.

        Returns:
            The agent handle for this window.
        """
        return self._handle

    @property
    def _bound(self) -> str | None:
        # One window, by construction, so nothing is searched for.
        return self._handle

    @property
    def _is_narrowed(self) -> bool:
        """Always: what is searched for in a window is searched for in that window."""
        return True

    @property
    def _label(self) -> str:
        # The title that window.list gave: a message must not need another round trip.
        return f"window {self._cached.get('title') or self._handle!r}"

    @property
    def count(self) -> int:
        """1 while this window is open, and 0 once it has closed.

        Closed is closed, whether the application destroyed the window or only hid it, to show it
        again another time. Many keep a dialog hidden, and then ``exists`` stayed true.
        """
        try:
            return 1 if self.is_visible else 0
        except StaleObjectError:
            return 0

    @property
    def title(self) -> str:
        """Current window title."""
        return self._info().get("title", "")

    @property
    def geometry(self) -> tuple[int, ...]:
        """Client-area geometry as ``(x, y, width, height)``.

        Excludes the window frame, so on a decorated window this differs from the ``pos`` property
        by the title bar height. Write geometry with ``resize()`` and ``move()``.
        """
        return tuple(self._info().get("geometry", ()))

    @property
    def is_active(self) -> bool:
        """Whether this is the application's active window: the one its keys go to.

        The application's own view of it. The agent makes a window active before it sends input
        there, as a click by hand does, and another program can be in front all the same.
        """
        return bool(self._info().get("active"))

    @property
    def kind(self) -> str:
        """``"widget"`` for a QWidget window, ``"quick"`` for a QQuickWindow."""
        return self._info().get("window_type", "widget")

    # ------------------------------------------------------------------ actions
    def activate(self) -> None:
        """Raise this window and ask the window manager to focus it.

        Whether focus is actually granted is the window manager's decision; headless and
        unmanaged displays commonly refuse.
        """
        # activateWindow is a plain public function, not a slot, so it is invisible to the
        # meta-object system; the agent exposes raise + activate together as a synthetic method.
        self._session.call(Cmd.INVOKE, {"handle": self._handle, "method": "__activate", "args": []})

    def close(self, *, timeout: float | None = None) -> None:
        """Close this window, as clicking its close button would, and wait for the UI to settle.

        The window may stay: an application with unsaved changes asks about them first. What it
        asks is a window of its own then, for the test to find and answer. Closing the last window
        makes most applications quit.

        Args:
            timeout: Seconds to wait for a modal dialog in front of it to go. Behind one, a
                window's close button does nothing.

        Raises:
            StaleObjectError: The window has closed already.
            LiberaQtTimeoutError: The dialog is still there. The cause names it.
        """
        timeout = self._session.timeouts.resolve(timeout)
        deadline = time.monotonic() + timeout

        def once() -> None:
            try:
                self._send_once(Cmd.INVOKE, {"handle": self._handle, "method": "__close",
                                             "args": []}, deadline)
            except StaleObjectError as exc:
                exc.retryable = False           # it will not come back, to be closed again
                raise

        retry(once, timeout=timeout, description=f"closing {self._label}")
        settle(self._session, f"closing {self._label}")

    def resize(self, width: int, height: int) -> None:
        """Resize the window.

        Args:
            width: New width in pixels.
            height: New height in pixels.
        """
        # QWidget::resize is not a slot, so it is unreachable through object.invoke. It is the
        # setter behind the `size` property, though, which is reachable. Same for move/`pos`.
        if self.kind == "quick":
            self["width"], self["height"] = width, height
        else:
            self["size"] = [width, height]

    def move(self, x: int, y: int) -> None:
        """Move the window's top-left corner, frame included; a Qt Quick window's, without it.

        Args:
            x: New horizontal position in screen pixels.
            y: New vertical position in screen pixels.
        """
        if self.kind == "quick":
            self["x"], self["y"] = x, y
        else:
            self["pos"] = [x, y]

    def screenshot(self, path: str | os.PathLike[str] | None = None) -> bytes:
        """Grab this window as a PNG, whether or not it is in front.

        Args:
            path: Where to write the image. When omitted, the bytes are only returned.

        Returns:
            The PNG image bytes.

        Raises:
            StaleObjectError: The window has closed.
            UnsupportedOperationError: It is neither a widget's window nor a Qt Quick one, or it
                is a Qt Quick window and the agent was built without Qt Quick.
        """
        return self._session.grab(handle=self._handle, path=path)

    # ------------------------------------------------------------------ lookup
    def locator(self, selector: SelectorLike = None, /, **kwargs: Any) -> Locator:
        """Build a locator searching this window's subtree.

        Nothing is resolved yet: locators are lazy, and the search happens when an action or
        query needs it.

        Args:
            selector: Selector string, dict, or parsed ``Selector``.
            **kwargs: Selector fields given as keywords, e.g. ``type="QPushButton"``.

        Returns:
            An unresolved ``Locator``.
        """
        return super().locator(selector, **kwargs)

    def obj(self, name: str) -> Locator:
        """Look a selector up in the object map by symbolic name.

        Args:
            name: Dotted name such as ``"login.submit"``.

        Returns:
            A locator for the mapped selector.

        Raises:
            LiberaQtError: The name is not in the map. The message suggests near matches.
        """
        return self.locator(self._session.object_map.resolve(name))

    def menu(self, path: str) -> MenuAction:
        """Address a menu entry by path.

        Args:
            path: ``>``-separated path such as ``"File > Recent > foo.txt"``, as the captions read
                on screen: without the ``&`` that marks a shortcut. Where several entries of a menu
                read the same, add the place of the one that is meant, counted from 0 as in
                ``MenuAction.entries()``: ``"Edit > Paste [3]"``.

        Returns:
            A ``MenuAction`` that can be triggered or queried.
        """
        return MenuAction(self._session, self._handle,
                          _args.text(path, "a menu path is a text"))

    @property
    def keyboard(self) -> Keyboard:
        """Window-scoped keyboard, for input not aimed at a particular widget."""
        from .keyboard import Keyboard
        return Keyboard(self._session, self._handle)

    @property
    def mouse(self) -> Mouse:
        """Window-scoped mouse, for gestures that no single locator describes."""
        from .mouse import Mouse
        return Mouse(self._session, self._handle)

    def tree(self, *, depth: int = -1, visual_only: bool = True) -> dict[str, Any]:
        """Dump this window's object tree.

        Used by ``liberaqt inspect`` and by failure reports. Each node carries its handle, class,
        objectName and display text. From an agent that has them, it also carries what is set of
        ``placeholderText``, ``accessibleName`` and ``toolTip``, ``"input": true`` for a widget
        whose text is a value typed or picked, and ``"visible": false`` for a hidden one. What a
        password field holds is not in it.

        Args:
            depth: How many levels to descend. ``-1`` means the whole tree.
            visual_only: Skip non-visual ``QObject`` children, which are rarely what a test is
                looking for and vastly outnumber the widgets.

        Returns:
            The root node, with children nested under ``"children"``.
        """
        return self._session.call(Cmd.TREE, {"root": self._handle, "depth": depth,
                                             "visual_only": visual_only})

    def inspect(self, *, depth: int = -1, include_internal: bool = False) -> Inspection:
        """Suggest a selector for every object in this window, each checked against the agent.

        What ``liberaqt inspect`` prints, for any window a script or a REPL has reached: a dialog
        opened from a menu, for instance, which the command never sees. ``print()`` the result
        for the table. A selector marked ``unique`` resolves to that object and no other through
        ``win.locator(selector)``, because the agent was asked, not the tree.

        Example::

            dlg = app.wait_for_window(title="Preferences")
            print(dlg.inspect())

        Another window inside this one -- a dialog is a child of the window that opened it -- is
        left out, and the summary names it: inspect it on its own.

        Args:
            depth: How many levels to descend. ``-1`` means the whole window.
            include_internal: Also list Qt's own parts -- the scroll bars of a scroll area, a line
                edit's clear button, a combo box's popup -- which are left out by default.

        Returns:
            An ``Inspection``: a list of one ``Suggestion`` per object, in tree order, which prints
            as the table and its summary.

        Raises:
            StaleObjectError: The window has closed.
        """
        from .suggest import inspect_tree
        return inspect_tree(self._session, self._handle, depth=depth,
                            include_internal=include_internal)

    def __repr__(self) -> str:
        title = self._cached.get("title", self._handle)
        return f"<Window {title!r}>"


class MenuAction:
    """A menu entry addressed by ``>``-separated path, e.g. ``"File > Recent > foo.txt"``.

    Args:
        session: The wire session used for every command.
        window_handle: Window whose menu bar is searched.
        path: ``>``-separated path to the entry, as the captions read on screen.
    """

    def __init__(self, session: Session, window_handle: str, path: str):
        self._session = session
        self._window = window_handle
        self._path = path

    def trigger(self, *, mode: str | None = None) -> None:
        """Activate the entry the way a user does, then wait for the UI to settle.

        On the native path the walk is made of real clicks: one opens each menu along the path,
        the last lands on the entry -- so hover state, ``aboutToShow`` population and everything
        else that only happens when a menu is genuinely opened, happens. ``mode="synthetic"``
        triggers the ``QAction`` directly instead, without opening anything, which still works
        when a menu is unreachable -- scrolled out of an overlong menu, for instance.

        Either way the reply does not wait for the entry's own effect, so an entry that opens a
        modal dialog returns immediately.

        Args:
            mode: ``"native"`` or ``"synthetic"`` for this call only.

        Raises:
            ObjectNotFoundError: No entry matches the path. The error lists the entries that do
                exist at the level that failed.
            AmbiguousSelectorError: Several entries read the same. The error says how to name
                each of them.
        """
        self._session.call(Cmd.MENU_TRIGGER, {"window": self._window, "path": self._path,
                                              **_args.mode(mode)})
        settle(self._session, f"{Cmd.MENU_TRIGGER} {self._path!r}")

    def entries(self, *, mode: str | None = None) -> list[str]:
        """The captions in the menu this path opens, as a user sees them.

        Opened to be read, the way ``trigger()`` opens it -- a click per level, so entries a menu
        builds in ``aboutToShow`` are there -- and closed again without choosing anything. Every
        level is checked to be a submenu *before* it is clicked, so listing never activates an
        entry. Separators and hidden entries are left out. ``win.menu("")`` lists the menu bar
        itself.

        Args:
            mode: ``"synthetic"`` reads the menus without opening them, which sees only the
                entries that exist while they are closed.

        Returns:
            The entries' captions, top to bottom, ``&`` accelerators removed.

        Raises:
            ObjectNotFoundError: A level of the path does not exist; the error lists what does.
            UnsupportedOperationError: The path ends at an entry rather than a submenu.

        Example:
            Asserting on what a menu offers::

                assert "Zoom in" in win.menu("View").entries()
        """
        return [entry["text"] for entry in self._read(self._path, mode)]

    def _read(self, path: str, mode: str | None = None) -> list[dict[str, Any]]:
        result = self._session.call(Cmd.MENU_ENTRIES, {"window": self._window, "path": path,
                                                       **_args.mode(mode)})
        settle(self._session, f"{Cmd.MENU_ENTRIES} {path!r}")
        return result.get("entries", [])

    def _entry(self) -> dict[str, Any]:
        """What this entry is like, read in the menu that it is in.

        Returns:
            Its ``text``, and whether it is ``enabled``, ``checkable``, ``checked`` and a
            ``submenu``.

        Raises:
            ObjectNotFoundError: There is no such entry. The error lists the ones there are.
            AmbiguousSelectorError: Several entries read the same, as for ``trigger()``.
        """
        path = [caption.strip() for caption in self._path.split(">") if caption.strip()]
        if not path:
            raise InvalidArgumentError(
                "this is the menu bar; give the path of an entry, as in 'File > Open'")
        menu, wanted = " > ".join(path[:-1]), path[-1]
        entries = self._read(menu)
        captions = [entry["text"] for entry in entries]
        places = [at for at, caption in enumerate(captions) if caption == wanted]
        if len(places) > 1:
            named = ", ".join(repr(f"{wanted} [{at}]") for at in places)
            raise AmbiguousSelectorError(self._path, total=len(places), hint="", message=(
                f"{len(places)} menu entries under {menu or 'the menu bar'} read {wanted!r}; add "
                f"the place of the one that is meant, counted from 0: {named}"))
        if not places:
            by_place = re.fullmatch(r"(.*) \[(\d+)\]", wanted)
            if by_place and captions[int(by_place[2]):][:1] == [by_place[1]]:
                places = [int(by_place[2])]
        if places:
            return entries[places[0]]
        raise ObjectNotFoundError(None, message=(
            f"no menu entry {wanted!r} under {menu or 'the menu bar'}; "
            + (f"there is: {', '.join(captions)}" if captions else "the menu is empty")))

    def _info(self) -> dict[str, Any]:
        # In the terms of object.info, for expect(): an entry that is found is one that shows, and
        # only one that can be ticked has a state.
        entry = {**self._entry(), "visible": True}
        if not entry.get("checkable", True):
            del entry["checked"]
        return entry

    @property
    def is_enabled(self) -> bool:
        """Whether the entry can be chosen now.

        Its menu is opened to be read and closed again, as for ``entries()``, because many an
        application only works out what is enabled when it opens the menu: read without that, this
        was what it had been the last time. In synthetic mode the menu stays closed, and this is
        just that.

        Raises:
            ObjectNotFoundError: There is no such entry. The error lists the ones there are.
            NotActionableError: The menu cannot be opened, because a dialog is in front of it.
        """
        try:
            return bool(self._entry().get("enabled"))
        except NotActionableError as exc:
            if exc.data.get("disabled"):
                return False                # one of the menus on the way to it
            raise

    @property
    def is_checked(self) -> bool:
        """Whether the entry has a tick, or the dot of the chosen one among several.

        Read as for ``is_enabled``, with its menu open.

        Raises:
            ObjectNotFoundError: There is no such entry. The error lists the ones there are.
            NotActionableError: The menu cannot be opened, because it is disabled or a dialog is
                in front of it.
        """
        return bool(self._entry().get("checked"))

    def __repr__(self) -> str:
        return f"<MenuAction {self._path!r}>"
