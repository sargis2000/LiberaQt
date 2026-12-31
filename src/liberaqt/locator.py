# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""Lazy, chainable, auto-waiting element handle.

A ``Locator`` holds a selector, not an object. Nothing is sent over the wire until an action or a
state read happens, and resolution is retried until the timeout expires. This is what makes tests
survive the UI not being ready yet, which is the single largest source of flakiness in GUI tests.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any, NamedTuple, Union

from . import selectors as sel
from .errors import (
    AmbiguousSelectorError,
    LiberaQtError,
    NotActionableError,
    ObjectNotFoundError,
    StaleObjectError,
    UnsupportedOperationError,
)
from .errors import TimeoutError as LiberaQtTimeoutError
from .keyboard import keystrokes
from .protocol import Cmd, check_state, decode_value
from .waits import retry, settle

if TYPE_CHECKING:
    from .session import Session
    from .suggest import Inspection

SelectorLike = Union[str, dict, "sel.Selector", None]

#: A key token inside :meth:`Locator.type` text: ``<Return>``, ``<Ctrl+A>``.
#: Only sequences that look like key chords are treated as keys, so ordinary text containing
#: ``<`` -- an HTML fragment, a comparison -- types literally. The second pattern is the same
#: thing with its one group around the whole token, which is what ``re.split`` needs to keep
#: the tokens in its output.


def _uses_has_not(selector: sel.Selector | None) -> bool:
    if selector is None:
        return False
    return any(step.has_not is not None or _uses_has_not(step.has) or _uses_has_not(step.parent)
               for step in selector.steps)


def _require_features(session: Any, selector: sel.Selector) -> None:
    """Refuse a selector using a feature the agent would ignore rather than evaluate.

    ``filter(has_not=...)`` reached agents for its whole life and was dropped by every one of
    them, so the filter matched everything. An agent now lists what it evaluates; one that does
    not list ``has_not`` would drop it the same way, and silence is the one answer not to give.
    """
    features = getattr(session, "selector_features", None)
    if features is None or "has_not" in features or not _uses_has_not(selector):
        return
    raise UnsupportedOperationError(
        f"this agent ignores filter(has_not=...), so {selector} would match as if the filter "
        "were not there",
        hint="update the agent (liberaqt agents update, or agents install <exe>); until then, "
             "filter in Python: [x for x in loc.all() if not x.locator(...).count]",
    )


class Link(NamedTuple):
    """A hyperlink in a rich-text view, as :meth:`Locator.links` reads it.

    Attributes:
        text: What the link reads on screen, whitespace collapsed.
        href: Its target, exactly as the document has it.
        visible: Whether it is scrolled into view right now.
    """

    text: str
    href: str
    visible: bool


class Locator:
    """One (or one-of-many) objects in the application's object tree.

    Locators are lazy and cheap: building or chaining one performs no I/O. Resolution happens at
    action time and is retried, so a locator built before a dialog opens still works once it has.

    By default a locator is *strict*: resolving it when the selector matches several objects is
    an error rather than a silent pick of the first. Use :meth:`nth`, :attr:`first` or
    :attr:`last` to choose deliberately.

    Args:
        session: The wire session used for every command.
        selector: The parsed selector this locator stands for.
        root_handle: Object to search beneath. ``None`` searches from the application root.
        index: Which match to take, when one was chosen explicitly.
        strict: Whether an ambiguous match is an error.
        parent: Locator standing for the single object this one searches beneath. Set when
            chaining off a locator that had already been narrowed to one match, and resolved
            lazily at find time so that chaining still performs no I/O.
    """

    def __init__(self, session: Session, selector: sel.Selector,
                 root_handle: str | None = None, index: int | None = None,
                 strict: bool = True, parent: Locator | None = None):
        self._session = session
        self._selector = selector
        self._root = root_handle
        self._index = index
        self._strict = strict
        self._parent = parent

    # ------------------------------------------------------------------ chaining

    def locator(self, selector: SelectorLike = None, /, **kwargs: Any) -> Locator:
        """Build a locator for a descendant at any depth.

        Args:
            selector: Selector string, dict, or parsed ``Selector``.
            **kwargs: Selector fields given as keywords, e.g. ``type="QPushButton"``.

        Returns:
            A new unresolved locator scoped to this one's subtree.
        """
        child = sel.coerce(selector, **kwargs)
        if self._is_narrowed:
            return self._scoped_child(child)
        return Locator(self._session, sel.join(self._selector, child), self._root,
                       strict=self._strict)

    def child(self, selector: SelectorLike = None, /, **kwargs: Any) -> Locator:
        """Build a locator for a *direct* child, excluding deeper descendants.

        Args:
            selector: Selector string, dict, or parsed ``Selector``.
            **kwargs: Selector fields given as keywords.

        Returns:
            A new unresolved locator matching only immediate children.
        """
        child = sel.coerce(selector, **kwargs)
        child.steps[0].direct_child = True
        if self._is_narrowed:
            return self._scoped_child(child)
        return Locator(self._session, sel.join(self._selector, child), self._root,
                       strict=self._strict)

    @property
    def _is_narrowed(self) -> bool:
        """Whether this locator stands for one specific object rather than a match set.

        Chaining beneath such a locator has to *scope* to the object it found, not append a
        step to its selector: appending would re-run the whole search and quietly widen the
        result back out to every match. ``win.locator("QDockWidget").first.locator("QPushButton")``
        must mean "buttons in that one dock", not "buttons in any dock".
        """
        return self._index is not None

    @property
    def _bound(self) -> str | None:
        """The handle this locator is pinned to, or ``None`` when it is a search.

        A bound locator -- an ``.all()`` element, a row or cell, a parent, a window -- is one
        object by construction. Plural questions about it (``first``, ``nth``, ``all``,
        ``count``, ``exists``) are answered from that handle, never by re-running the selector it
        came from: that counted every sibling too, and ``buttons[2].first`` was another button.
        """
        return None

    def _scoped_child(self, child: sel.Selector) -> Locator:
        """A locator for ``child`` searched beneath whatever this one resolves to.

        The parent is resolved lazily, at find time, so chaining still performs no I/O.
        """
        return Locator(self._session, child, None, strict=self._strict, parent=self)

    def filter(self, *, has: SelectorLike = None, has_text: str | None = None,
               has_not: SelectorLike = None) -> Locator:
        """Narrow the match set without an extra round trip.

        The conditions are folded into the selector and evaluated by the agent, so filtering
        costs nothing beyond the search that was already going to happen.

        Args:
            has: Keep only objects containing a descendant matching this.
            has_text: Keep only objects whose display text contains this substring.
            has_not: Keep only objects *without* a descendant matching this.

        Returns:
            A new unresolved locator with the conditions applied.

        Raises:
            TypeError: This locator is already one object, so there is no match set to narrow.
        """
        if self._bound is not None:
            raise TypeError(
                f"filter() narrows a search, and {self!r} is already one object; filter the "
                "locator before .all(), .row() or .item() resolve it"
            )
        narrowed = sel.Selector(steps=[sel.Step(**vars(s)) for s in self._selector.steps],
                                source=self._selector.source)
        last = narrowed.steps[-1]
        if has is not None:
            last.has = sel.coerce(has)
        if has_not is not None:
            last.has_not = sel.coerce(has_not)
        if has_text is not None:
            last.attrs.append(sel.Attr("text", "*=", has_text))
        return Locator(self._session, narrowed, self._root, self._index, self._strict,
                       parent=self._parent)

    def nth(self, index: int) -> Locator:
        """Choose one match by position, in the agent's deterministic tree order.

        Selecting a match explicitly turns off strictness, since ambiguity is now intended.

        Args:
            index: Zero-based position. Negative indexes count from the end.

        Returns:
            A new locator bound to that position; this one itself when it is already one object.

        Raises:
            IndexError: This locator is already one object and ``index`` is not 0 or -1.
        """
        if self._bound is not None:
            if index in (0, -1):
                return self
            raise IndexError(f"nth({index}) of {self!r}, which is already one object: only "
                             "nth(0) and nth(-1) name it")
        return Locator(self._session, self._selector, self._root, index, strict=False,
                       parent=self._parent)

    @property
    def first(self) -> Locator:
        """The first match, in tree order."""
        return self.nth(0)

    @property
    def last(self) -> Locator:
        """The last match, in tree order."""
        return self.nth(-1)

    def all(self) -> list[Locator]:
        """Resolve now and return one locator per match.

        Unlike the rest of the class this is eager, and the returned locators are bound to the
        handles found at this moment rather than re-resolving later.

        No match is an empty list, not an error: this is the plural form, and it is the same
        question :attr:`count` answers with zero. Looping over "however many there are" must not
        have to be written inside a try.

        Returns:
            One locator per matching object, in tree order. Empty when nothing matched.
        """
        if self._bound is not None:
            return [self] if self.exists else []
        handles = self._find(limit=0, allow_empty=True)
        return [_HandleLocator(self._session, self._selector, h) for h in handles]

    def __iter__(self) -> Iterator[Locator]:
        return iter(self.all())

    @property
    def count(self) -> int:
        """How many objects currently match. Zero is a valid answer, not an error.

        For a locator that is already one object, 1 while that object exists and 0 once it has
        gone. A row or a cell has gone when its view has no such row any more.
        """
        if self._bound is not None:
            found = self._session.call(Cmd.EXISTS, {"handle": self._bound})
            return 1 if found.get("exists") else 0
        return len(self._find(limit=0, allow_empty=True))

    # ------------------------------------------------------------------ resolution

    def _find(self, limit: int = 0, allow_empty: bool = False) -> list[str]:
        root = self._root
        if self._parent is not None:
            # A scoped child resolves its parent first: the parent is the root to search beneath.
            # Deferred to here rather than done when chaining, so building a locator stays free.
            # One look, because how long to wait is up to the caller: this used to wait for the
            # parent itself, so `exists`, which does not wait, took the whole session timeout.
            try:
                root = self._parent._resolve_now()
            except ObjectNotFoundError:
                if allow_empty:
                    return []           # nothing is inside what is not there
                raise
        _require_features(self._session, self._selector)
        result = self._session.call(
            Cmd.FIND,
            {"selector": self._selector.to_json(), "root": root, "limit": limit},
            selector=self._selector,
        )
        handles = result.get("handles", [])
        if not handles and not allow_empty:
            raise ObjectNotFoundError(self._selector, result.get("near_misses"))
        return handles

    def resolve(self, timeout: float | None = None) -> str:
        """Resolve to exactly one handle, retrying until the timeout expires.

        Args:
            timeout: Seconds to keep retrying. ``0`` makes exactly one attempt. Defaults to the
                session timeout.

        Returns:
            The agent handle for the matched object.

        Raises:
            TimeoutError: Still unresolved when the timeout expired. The chained cause carries
                the real reason, which is usually an ObjectNotFoundError listing near misses or
                an AmbiguousSelectorError naming the candidates.
        """
        return retry(self._resolve_now, timeout=self._session.timeouts.resolve(timeout),
                     description=f"locator {self._selector}")

    def _resolve_now(self) -> str:
        """Resolve to exactly one handle in one attempt, for a caller that retries by itself.

        Returns:
            The agent handle for the matched object.

        Raises:
            ObjectNotFoundError: Nothing matched, or not as many objects as :meth:`nth` needs.
            AmbiguousSelectorError: Several matched, and this locator is strict.
        """
        if self._bound is not None:
            return self._bound
        handles = self._find(limit=0)
        if self._index is not None:
            if not -len(handles) <= self._index < len(handles):
                raise ObjectNotFoundError(
                    f"{self._selector} :nth({self._index}) (only {len(handles)} matches)")
            return handles[self._index]
        if len(handles) > 1 and self._strict:
            raise AmbiguousSelectorError(
                self._selector, self._describe(handles[:8]), total=len(handles)
            )
        return handles[0]

    def _describe(self, handles: list[str]) -> list[dict]:
        """Describe candidate objects for an error message.

        Never raises. A diagnostic that fails must not replace the failure it exists to explain,
        and a handle can legitimately go stale between the find and this call.

        Args:
            handles: Handles to describe.

        Returns:
            One description per handle, falling back to a bare handle where lookup failed.
        """
        described = []
        for handle in handles:
            try:
                described.append(self._session.call(Cmd.OBJ_INFO, {"handle": handle}))
            except LiberaQtError:
                described.append({"handle": handle})
        return described

    # ------------------------------------------------------------------ actions

    def _act(self, cmd: str, params: dict | None = None, timeout: float | None = None,
             actionable: bool = True, takes: float = 0.0) -> Any:
        """Run the full action cycle: resolve, check actionability, act, wait for idle.

        The whole cycle is retried, not just the resolution, because an object can become
        unactionable between being found and being used. The action itself is sent again only when
        the agent has said that it did nothing.

        Args:
            cmd: Protocol command to send.
            params: Command parameters, merged with the resolved handle.
            timeout: Seconds to keep retrying. Defaults to the session timeout.
            actionable: Whether to require the object be visible, enabled and hit-testable.
            takes: Seconds that the action itself takes, over and above ``timeout``.

        Returns:
            The command's result.

        Raises:
            TimeoutError: The object never became actionable, wrapping the real reason. Or the
                action was sent and the application did not answer, which the message then says.
        """
        return self._act_on(cmd, params, timeout=timeout, actionable=actionable, takes=takes)[1]

    def _act_on(self, cmd: str, params: dict | None = None, timeout: float | None = None,
                actionable: bool = True, takes: float = 0.0) -> tuple[str, Any]:
        """Do what :meth:`_act` does, and say which object it was done to.

        Args:
            cmd: Protocol command to send.
            params: Command parameters, merged with the resolved handle.
            timeout: Seconds to keep retrying. Defaults to the session timeout.
            actionable: Whether to require the object be visible, enabled and hit-testable.
            takes: Seconds that the action itself takes, over and above ``timeout``.

        Returns:
            The object's handle, and the command's result.
        """
        timeout = self._session.timeouts.resolve(timeout)
        deadline = time.monotonic() + timeout

        def once() -> tuple[str, Any]:
            handle = self._resolve_now()
            if actionable:
                info_params: dict[str, Any] = {"handle": handle, "require_actionable": True}
                # The agent's reachability checks (modal in front, covered, scrolled away) apply
                # to native delivery only, and to the point that the input goes to. So both have
                # to travel with the probe too, or it would test something else.
                info_params.update({key: value for key, value in (params or {}).items()
                                    if key in ("mode", "pos", "part") and value})
                self._session.call(Cmd.OBJ_INFO, info_params, selector=self._selector)
            payload = {"handle": handle}
            payload.update(params or {})
            # No `selector=` on the action itself. Resolution already succeeded -- we hold a
            # handle -- so a `not_found` from here is about something *inside* the widget: a
            # tab, a row, a menu entry. The agent's message is the whole diagnosis and lists
            # what was really there; attaching the selector would make `from_agent_error`
            # rebuild it as "no object matched selector: QTabWidget" and throw that away.
            return handle, self._send_once(cmd, payload, deadline, takes)

        result = retry(once, timeout=timeout, description=f"action {cmd} on {self._selector}")
        settle(self._session, f"{cmd} on {self._selector}")
        return result

    def _send_once(self, cmd: str, payload: dict, deadline: float, takes: float = 0.0) -> Any:
        """Send an action, and see to it that it is not sent again once it may have been done.

        The answer comes when the application has handled the action, so it is waited for as long
        as the action is allowed to take, and never for less than the session timeout. An
        application that is busy for longer still has the action before it: sent again, a text
        arrived in the field twice.

        Args:
            cmd: Protocol command to send.
            payload: Its parameters.
            deadline: When the time allowed for the action is up, on the monotonic clock.
            takes: Seconds that the action itself takes, over and above that.

        Returns:
            The command's result.
        """
        allowed = max(deadline - time.monotonic(), self._session.timeouts.default) + takes
        try:
            return self._session.call(cmd, payload, timeout=allowed)
        except LiberaQtTimeoutError as exc:
            if "unanswered" not in exc.data:
                raise                           # the agent gave up, and undid what it had opened
            error = LiberaQtTimeoutError(
                f"{cmd} on {self._selector} was sent, and the application did not answer. It may "
                f"have been done, or may still be, so it was not sent again: {exc}")
            error.retryable = False
            raise error from exc
        except LiberaQtError as exc:
            # `internal` is something that broke while it was done, and "typed" says how much of a
            # text had been.
            if type(exc) is LiberaQtError or "typed" in exc.data:
                exc.retryable = False
            raise

    def click(self, button: str = "left", modifiers: list[str] | None = None,
              position: tuple | None = None, count: int = 1,
              timeout: float | None = None, mode: str | None = None) -> None:
        """Click the object with a real mouse event.

        Args:
            button: ``"left"``, ``"right"`` or ``"middle"``.
            modifiers: Held modifiers, e.g. ``["Ctrl", "Shift"]``.
            position: ``(x, y)`` from the top left corner of the object, row or cell. Defaults to
                its centre.
            count: Number of clicks; ``2`` is a double click.
            timeout: Seconds to wait for the object to become clickable.
            mode: ``"native"`` or ``"synthetic"``, overriding the session's input mode for this
                one click; see :meth:`~liberaqt.application.Application.set_input_mode`.

        Raises:
            UnsupportedOperationError: The object is a Qt Quick item, and mouse input at Qt Quick
                is not supported yet.
        """
        params: dict[str, Any] = {"button": button, "modifiers": modifiers or [],
                                  "pos": list(position) if position else None, "count": count}
        if mode:
            params["mode"] = mode
        self._act(Cmd.CLICK, params, timeout=timeout)

    def double_click(self, **kw: Any) -> None:
        """Double-click the object.

        Args:
            **kw: Passed to :meth:`click`.
        """
        self.click(count=2, **kw)

    def right_click(self, **kw: Any) -> None:
        """Right-click the object, usually to open a context menu.

        Args:
            **kw: Passed to :meth:`click`.
        """
        self.click(button="right", **kw)

    def hover(self, timeout: float | None = None, mode: str | None = None) -> None:
        """Move the pointer over the object, for tooltips and hover states.

        Args:
            timeout: Seconds to wait for the object to become hoverable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        self._act(Cmd.HOVER, {"mode": mode} if mode else None, timeout=timeout)

    def fill(self, text: str, timeout: float | None = None) -> None:
        """Clear and set text in one shot, by writing the property.

        The one action here that is deliberately not user input: it writes ``text`` directly
        instead of typing, so nothing the application does *per keystroke* happens -- no
        ``textEdited``, no completer popup, no input mask, no per-key validator, no
        ``keyPressEvent`` override. Use it to set up state you are not testing, and :meth:`type`
        when the typing is the thing under test.

        A read-only field is refused rather than written to. Succeeding where a user could never
        have typed is a false pass, and a silent one. Reachability is deliberately *not*
        required, though: filling a field on a form page that is not currently shown is exactly
        what a state-setup helper is for, so the actionability probe runs with synthetic
        semantics.

        Args:
            text: Text to set. Empty clears the field.
            timeout: Seconds to wait for the object to become editable.
        """
        # actionable=False because the generic probe requires visibility, which contradicts
        # the paragraph above: a field on a form page that is not currently shown is hidden.
        # input.set_text enforces the conditions that actually matter for it -- not read-only,
        # not disabled -- itself.
        self._act(Cmd.SET_TEXT, {"text": text, "mode": "synthetic"}, timeout=timeout,
                  actionable=False)

    def type(self, text: str, delay: float = 0.0, timeout: float | None = None,
             mode: str | None = None) -> None:
        """Type character by character, as a person would.

        Each character is a real press and release carrying both a key code and its text, so
        shortcuts, type-ahead and key handlers all see it. Unlike :meth:`fill` this cannot write
        into a field the user could not type into. The object is given keyboard focus first, as
        a click would give it, a Qt Quick item included.

        Key chords may be embedded in the text, wrapped in angle brackets:
        ``type("hello<Ctrl+A>replaced<Return>")`` types, selects all, types over the selection
        and presses Return. A ``<`` that does not open a chord-shaped token -- ``"a < b"`` --
        types literally; one that does -- ``"<b>"`` -- is pressed as a key. Text that must stay
        literal regardless belongs in :meth:`fill`, which writes the property instead of typing.

        Args:
            text: Text to type, with optional ``<Key>`` chords.
            delay: Seconds between keystrokes, for applications that debounce input.
            timeout: Seconds to wait for the object to become editable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        extra: dict[str, Any] = {"mode": mode} if mode else {}
        for cmd, params, takes in keystrokes(text, delay):
            self._act(cmd, {**params, **extra}, timeout=timeout, takes=takes)

    def press(self, key: str, count: int = 1, timeout: float | None = None,
              mode: str | None = None) -> None:
        """Press a key or chord.

        Args:
            key: Key name or chord, e.g. ``"Ctrl+S"``, ``"Enter"``, ``"Alt+F4"``, or several to
                press one after the other: ``"Ctrl+K, Ctrl+C"``.
            count: How many times to press it.
            timeout: Seconds to wait for the object to become actionable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        params: dict[str, Any] = {"key": key, "count": count}
        if mode:
            params["mode"] = mode
        self._act(Cmd.KEY, params, timeout=timeout)

    def clear(self, timeout: float | None = None) -> None:
        """Clear the object's text.

        Args:
            timeout: Seconds to wait for the object to become editable.
        """
        self.fill("", timeout=timeout)

    def set_checked(self, checked: bool = True, timeout: float | None = None,
                    mode: str | None = None) -> None:
        """Tick or untick something, clicking it only if it is not in that state yet.

        That is a check box, a radio button, a button that stays down, a group box with a tick
        box in its title, and a row or a cell with a tick box of its own, which is clicked on
        the tick box: anywhere else, the click selects the row. The state is read again after
        the click, because a click can leave it as it was.

        A box with three states may need two clicks, since each one takes it to the next: from
        unchecked to the dash of a partially checked one, to checked, and back to unchecked.

        Args:
            checked: Desired state.
            timeout: Seconds to wait for the object to become clickable, and then for its state
                to follow the click.
            mode: ``"native"`` or ``"synthetic"`` for this call only.

        Raises:
            UnsupportedOperationError: The object has no such state; :meth:`click` it instead.
            TimeoutError: The click left the state as it was. A radio button that is on, for
                one, goes off only when another in its group is checked.
        """
        info = self._info(reveal=True)
        state = check_state(info)
        if state is None:
            raise UnsupportedOperationError(
                f"{self._selector} cannot be checked or unchecked: it has no such state",
                hint="Use click() for something that only reacts to being clicked.")
        wanted = "checked" if checked else "unchecked"
        params: dict[str, Any] = {"button": "left", "modifiers": [],
                                  "pos": info.get("check_point"), "count": 1}
        if mode:
            params["mode"] = mode

        # The object that was clicked first, rather than the selector again: one that reads the
        # state itself, such as QCheckBox[checked=false], finds another object by then.
        target: Locator = self
        for click in ("first", "second"):
            if state == wanted:
                return
            clicked, _ = target._act_on(Cmd.CLICK, params, timeout=timeout)
            target = _HandleLocator(self._session, self._selector, clicked)
            state = target._state_after_click(state, wanted, last=click == "second",
                                              timeout=timeout)

    def _state_after_click(self, before: str, wanted: str, last: bool,
                           timeout: float | None) -> str:
        """Wait until a click has changed what can be ticked.

        Args:
            before: The state before the click.
            wanted: The state it is meant to come to.
            last: Whether that was the last click, so no state but ``wanted`` will do.
            timeout: Seconds to wait for it. Defaults to the session timeout.

        Returns:
            The new state.

        Raises:
            TimeoutError: The state stayed as it was, or came to another one than ``wanted`` with
                the last click.
        """
        def followed() -> str:
            try:
                now = check_state(self._info())
            except StaleObjectError:
                return wanted       # the click closed what it was in, so there is nothing to read
            if now is None or now == before or (last and now != wanted):
                raise NotActionableError(
                    f"it was clicked and is {'still ' if now == before else ''}"
                    f"{now or 'not something that can be checked any more'}",
                    hint="A radio button goes off only when another in its group is checked. An "
                         "agent older than this client clicks the middle of a row or a group "
                         "box, which ticks nothing: see `liberaqt agents list`.")
            return now

        return retry(followed, timeout=self._session.timeouts.resolve(timeout),
                     description=f"{self._selector} {wanted}")

    def check(self, **kw: Any) -> None:
        """Ensure the object is checked; what counts and what fails is in :meth:`set_checked`.

        Args:
            **kw: Passed to :meth:`set_checked`.
        """
        self.set_checked(True, **kw)

    def uncheck(self, **kw: Any) -> None:
        """Ensure the object is unchecked; what counts and what fails is in :meth:`set_checked`.

        Args:
            **kw: Passed to :meth:`set_checked`.
        """
        self.set_checked(False, **kw)

    def select_option(self, text: str | None = None, index: int | None = None,
                      timeout: float | None = None, mode: str | None = None) -> None:
        """Choose an entry in a combo box or list, the way a user does.

        On the native path a combo box is clicked open and the entry is clicked in its popup, so
        everything the application hangs off that -- ``activated``, popup delegates, per-entry
        side effects -- happens as it would for a user. ``mode="synthetic"`` sets the current
        index directly instead.

        Args:
            text: Entry label to select.
            index: Zero-based entry position, as an alternative to ``text``.
            timeout: Seconds to wait for the object to become actionable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        params: dict[str, Any] = {"text": text, "index": index}
        if mode:
            params["mode"] = mode
        self._act(Cmd.SELECT_ITEM, params, timeout=timeout)

    def select_item(self, text: str | None = None, row: int | None = None,
                    column: int | None = None, timeout: float | None = None,
                    mode: str | None = None) -> None:
        """Select a cell or row in an item view by clicking it.

        On the native path the item is scrolled into view and clicked, so the selection that
        results is whatever the view's own policy makes of a click -- rows, cells, toggling --
        exactly as for a user. ``mode="synthetic"`` sets the current index and selection
        directly instead.

        Args:
            text: Cell text to select.
            row: Zero-based row index.
            column: Zero-based column index.
            timeout: Seconds to wait for the object to become actionable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        params: dict[str, Any] = {"text": text, "row": row, "column": column}
        if mode:
            params["mode"] = mode
        self._act(Cmd.SELECT_ITEM, params, timeout=timeout)

    def select_tab(self, text: str | None = None, index: int | None = None,
                   timeout: float | None = None, mode: str | None = None) -> None:
        """Switch a tab widget to one of its tabs by clicking the tab.

        Works on either the ``QTabWidget`` or its ``QTabBar``, since which one a selector lands on
        is an implementation detail of the application. Tab captions are matched with any ``&``
        accelerator removed, so the text is what the user actually sees. On the native path the
        tab's rectangle on the bar is clicked; a tab the bar has scrolled out of reach is refused
        rather than switched behind the user's back -- ``mode="synthetic"`` reaches it anyway.

        Args:
            text: Tab caption to switch to.
            index: Zero-based tab position, as an alternative to ``text``.
            timeout: Seconds to wait for the object to become actionable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.

        Example:
            ::

                win.locator("QTabWidget").select_tab("Services")
        """
        params: dict[str, Any] = {"text": text, "index": index}
        if mode:
            params["mode"] = mode
        self._act(Cmd.TAB_SELECT, params, timeout=timeout)

    def context_menu(self, path: str, timeout: float | None = None,
                     position: tuple | None = None) -> None:
        """Right-click the object and activate an entry in the menu that appears.

        Opens the menu and activates an entry in one move, and every step of it is real user
        input: a right-click opens the menu, a click lands on the entry, and a ``>`` in the path
        walks a submenu the same way. Works on item-view rows and cells too --
        ``tree.row(has_text="counter").context_menu("Set As Root")`` right-clicks the row.

        Native-only by nature: a context menu is built inside ``contextMenuEvent``, so there is
        no action to trigger without genuinely opening the menu. A wrong entry name fails
        listing what the menu really offers, which doubles as the way to *discover* an
        unfamiliar application's context menus.

        Args:
            path: Entry caption, with ``>`` between submenu levels, as the captions read on
                screen (``&`` accelerators are ignored).
            timeout: Seconds to wait for the object to become actionable.
            position: ``(x, y)`` within the object to right-click, instead of its centre -- for a
                canvas that paints its own contents, where what you mean is a point on it.
        """
        self._act(Cmd.CONTEXT_MENU, _with_position({"path": path}, position), timeout=timeout)

    def context_menu_entries(self, path: str = "", timeout: float | None = None,
                             position: tuple | None = None) -> list[str]:
        """Right-click the object, read the menu that appears, and close it without choosing.

        The way to find out what a context menu offers before choosing from it. Every step is
        real input, as for :meth:`context_menu`: the right-click opens the menu, and a ``path``
        clicks down into a submenu -- each level checked to be a submenu first, so nothing is
        ever activated. Separators and hidden entries are left out.

        Args:
            path: A submenu to read instead of the menu itself, with ``>`` between levels.
            timeout: Seconds to wait for the object to become actionable.
            position: ``(x, y)`` within the object to right-click, instead of its centre.

        Returns:
            The entries' captions, top to bottom, ``&`` accelerators removed.

        Raises:
            UnsupportedOperationError: An entry on ``path`` is not a submenu.

        Example:
            Choosing only from what is really there::

                if "Download" in row.context_menu_entries():
                    pytest.skip("not installed")
        """
        result = self._act(Cmd.CONTEXT_MENU_ENTRIES, _with_position({"path": path}, position),
                           timeout=timeout)
        return [entry["text"] for entry in (result or {}).get("entries", [])]

    def options(self) -> list[str]:
        """A combo box's entries, in order, as they read on screen.

        Read rather than clicked: a combo box holds its entries while closed, so nothing opens.
        ``options()[i]`` is what ``select_option(index=i)`` chooses.

        Returns:
            Every entry's text, disabled ones included.

        Raises:
            UnsupportedOperationError: The object is not a ``QComboBox``.
        """
        return self._entries("options")

    def tabs(self) -> list[str]:
        """A tab bar's captions, in order, ``&`` accelerators removed.

        Works on the ``QTabWidget`` or its ``QTabBar``, like :meth:`select_tab`, and
        ``tabs()[i]`` is what ``select_tab(index=i)`` switches to.

        Returns:
            Every tab's caption, disabled and hidden ones included.

        Raises:
            UnsupportedOperationError: The object is neither a tab widget nor a tab bar.
        """
        return self._entries("tabs")

    def _entries(self, kind: str) -> list[str]:
        result = self._session.call(Cmd.ENTRIES, {"handle": self.resolve(), "kind": kind})
        return [entry["text"] for entry in result.get("entries", [])]

    def links(self) -> list[Link]:
        """The hyperlinks in a rich-text view (``QTextBrowser``, ``QTextEdit``), in reading order.

        A link has no widget of its own, so it cannot be a locator; this is how to see what a
        page of rich text offers before following one with :meth:`click_link`.

        Returns:
            One :class:`Link` per link, scrolled out of view or not.

        Raises:
            UnsupportedOperationError: The object is not a rich-text view.
        """
        result = self._session.call(Cmd.LINKS, {"handle": self.resolve()},
                                    selector=self._selector)
        return [Link(e["text"], e["href"], bool(e.get("visible"))) for e in result["links"]]

    def click_link(self, text: str | None = None, *, href: str | None = None,
                   timeout: float | None = None, mode: str | None = None) -> None:
        """Follow a hyperlink in a rich-text view by clicking it, as a user would.

        The link is found by its text or its target, scrolled into view if it is not on screen,
        and clicked at the middle of its text. What happens next is the application's business:
        a ``QTextBrowser`` may show the target itself, or hand it to the desktop -- which
        :meth:`~liberaqt.application.Application.expect_opened` sees.

        Args:
            text: The link's text as it reads on screen, whitespace collapsed.
            href: The link's target, exactly as the document has it. Give this or ``text``.
            timeout: Seconds to wait for the view, and for the link to appear in it.
            mode: ``"native"`` (the default) or ``"synthetic"``, for the click; see
                :meth:`click`.

        Raises:
            ValueError: Neither or both of ``text`` and ``href`` were given.
            TimeoutError: No such link appeared in time; the cause lists the links there are.
            UnsupportedOperationError: The object is not a rich-text view.
        """
        if (text is None) == (href is None):
            raise ValueError("give the link's text or its href, not both")
        wanted = f"text={text!r}" if text is not None else f"href={href!r}"
        timeout = self._session.timeouts.resolve(timeout)

        def find(reveal: int = -1) -> tuple[int, dict]:
            params: dict[str, Any] = {"handle": self._resolve_now()}
            if reveal >= 0:
                params["reveal"] = reveal
            found = self._session.call(Cmd.LINKS, params, selector=self._selector)["links"]
            for index, link in enumerate(found):
                if (link["text"] == text) if text is not None else (link["href"] == href):
                    return index, link
            there = ", ".join(repr(link["text"] or link["href"]) for link in found) or "none"
            raise ObjectNotFoundError(f"no link with {wanted}; the links are: {there}",
                                      data={"links": found})

        index, link = retry(find, timeout=timeout, description=f"a link with {wanted}")
        if not link.get("visible"):
            _, link = find(reveal=index)
        self.click(position=(link["x"], link["y"]), timeout=timeout, mode=mode)

    def spin(self, steps: int, timeout: float | None = None, mode: str | None = None) -> None:
        """Step a spin box by clicking its arrow buttons.

        Positive steps click the up arrow that many times, negative steps the down arrow. The
        arrows are located through the widget's style, so the clicks land wherever this
        application actually draws them. Each click is a separate action, as a user's would be,
        so per-step signals all fire.

        Args:
            steps: How far to step; the sign picks the arrow.
            timeout: Seconds to wait for the spin box to become actionable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        params: dict[str, Any] = {"part": "spin_up" if steps > 0 else "spin_down"}
        if mode:
            params["mode"] = mode
        for _ in range(abs(steps)):
            self._act(Cmd.CLICK, dict(params), timeout=timeout)

    def scroll_into_view(self, timeout: float | None = None) -> None:
        """Scroll until the object shows: a widget in its scroll area, a row or a cell in its view.

        Programmatic by design, like :meth:`fill` — and its actionability probe runs with
        synthetic semantics for the same reason: the whole point is a target that is *not*
        currently reachable, so demanding reachability first would refuse exactly the widgets
        this exists to rescue.

        A widget needs this before it can be clicked. A row or a cell does not, since every action
        on one scrolls to it; scrolling to one in a closed branch opens the branch.

        **It can do nothing and say nothing.** Only a ``QScrollArea`` ancestor is scrolled. An
        ancestor that is some other ``QAbstractScrollArea`` is refused with a message naming
        :meth:`wheel` as the alternative, but a widget with no scrolling ancestor at all simply
        returns having scrolled nothing. So do not read a successful call as evidence that it is
        now on screen.

        Args:
            timeout: Seconds to wait for the object to resolve.

        Raises:
            UnsupportedOperationError: The only scrolling ancestor is a ``QAbstractScrollArea``
                that is not a ``QScrollArea``.
            TimeoutError: The row or cell has no place in its view, because its row or its column
                is hidden.
        """
        self._act(Cmd.INVOKE,
                  {"method": "__scroll_into_view", "args": [], "mode": "synthetic"},
                  timeout=timeout)

    def wheel(self, dx: int = 0, dy: int = 0, timeout: float | None = None,
              mode: str | None = None) -> None:
        """Scroll over the object with the mouse wheel.

        Args:
            dx: Horizontal scroll in wheel steps.
            dy: Vertical scroll in wheel steps. Positive scrolls down.
            timeout: Seconds to wait for the object to become actionable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        params: dict[str, Any] = {"dx": dx, "dy": dy}
        if mode:
            params["mode"] = mode
        self._act(Cmd.WHEEL, params, timeout=timeout)

    def drag_to(self, target: Locator, steps: int = 10, timeout: float | None = None,
                mode: str | None = None) -> None:
        """Drag this object onto another.

        That may be a slider's handle, or something to drop, such as a row in another list. A key
        held with :meth:`Keyboard.down <liberaqt.keyboard.Keyboard.down>` counts, so with Ctrl a
        row is copied where a user could copy it. Whether the target takes what is dropped is up
        to the application, so assert on what the drop did.

        In native mode a target that nothing can be dropped on is refused: one that is hidden,
        covered, scrolled away or behind a modal dialog.

        From one row of a view to another, both are scrolled into view first. Two that are too
        far apart to be in view together are refused, since the view would have to scroll halfway
        through the drag.

        Args:
            target: Where to drop. Resolved before the drag begins.
            steps: Intermediate move events. More steps look more human, which matters for
                widgets that only start a drag after a movement threshold, or on a second move.
            timeout: Seconds to wait for this object to become actionable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        params: dict[str, Any] = {"to_handle": target.resolve(), "steps": steps}
        if mode:
            params["mode"] = mode
        self._act(Cmd.DRAG, params, timeout=timeout)

    def highlight(self, duration: float = 1.0, color: str = "#ff3b30",
                  width: int = 3, timeout: float | None = None) -> None:
        """Draw a coloured box over the object for a moment, to see which one it is.

        A debugging aid, not an action: nothing about the application changes, except that a row
        or cell is scrolled into view. Use it when a selector resolves but you are not sure it
        found what you meant -- the alternative is :meth:`screenshot` and reading coordinates.

        Returns as soon as the marker is up, so the duration is not added to the test's runtime.

        The object has to be in sight, and that is all: a disabled one, or one that another widget
        covers, is marked all the same. One that is hidden, behind another tab or scrolled away is
        waited for, as an action waits, and then refused with the reason. One that is partly
        scrolled away is marked where it shows.

        The marker is invisible to the selector engine and to ``object.tree``, so highlighting
        cannot change what a later selector matches.

        Args:
            duration: Seconds to leave the marker up.
            color: Any CSS colour the Qt stylesheet parser accepts, e.g. ``"red"``, ``"#0a0"``.
            width: Border thickness in pixels.
            timeout: Seconds to wait for the object to be found and in sight. ``0`` looks once.

        Raises:
            TimeoutError: The object was not found or never came into sight, wrapping the real
                reason: a ``NotActionableError`` says why there is nothing to mark.
            UnsupportedOperationError: The object is not a widget; Quick items are not supported.

        Example:
            Checking a selector interactively::

                win.locator("QLineEdit:nth(2)").highlight(duration=3.0)
        """
        self._act(
            Cmd.HIGHLIGHT,
            {"duration_ms": int(duration * 1000), "color": color, "width": width},
            timeout=timeout,
            actionable=False,
        )

    def screenshot(self, path: str | None = None) -> bytes:
        """Grab just this object as a PNG.

        A Qt Quick item is cut from its window's picture, so whatever is drawn over it is in the
        image too, as it is on the screen. A row or a cell is scrolled into view, and the image is
        the part of it that shows: for a row, every column of it.

        Args:
            path: Where to write the image. When omitted, the bytes are only returned.

        Returns:
            The PNG image bytes.

        Raises:
            UnsupportedOperationError: The object is neither a widget, a window nor a Qt Quick
                item, or it is a Qt Quick item that is not visible or not in a window.
            NotActionableError: The row or cell shows nowhere in its view, because its row or its
                column is hidden.
        """
        return self._session.grab(handle=self.resolve(), path=path)

    def inspect(self, depth: int = -1, include_internal: bool = False) -> Inspection:
        """Suggest a selector for every object inside this one, each checked against the agent.

        ``liberaqt inspect`` for one part of a window -- a dock, a group box, a page -- which keeps
        the table short in a large application. Every selector is for a locator chained off this
        one: a ``unique`` one resolves to that object and no other through ``loc.locator(...)``.

        Example::

            dock = win.locator("QDockWidget#IndexWindow")
            print(dock.inspect())

        Args:
            depth: How many levels to descend. ``-1`` means everything inside.
            include_internal: Also list Qt's own parts, which are left out by default.

        Returns:
            An :class:`~liberaqt.suggest.Inspection`: a list of one
            :class:`~liberaqt.suggest.Suggestion` per object, in tree order, which prints as the
            table and its summary.

        Raises:
            TimeoutError: This locator did not resolve to one object. The chained cause carries
                the real reason, as for :meth:`resolve`.
        """
        from .suggest import inspect_tree
        return inspect_tree(self._session, self.resolve(), depth=depth,
                            include_internal=include_internal)

    # ------------------------------------------------------------------ state

    def _info(self, reveal: bool = False) -> dict:
        """What the agent says about the object.

        Args:
            reveal: Whether to scroll a row or a cell into view first, for a place in the view.
                Only looking must not: it opens the branch that the row is in.

        Returns:
            The reply to ``object.info``.
        """
        return self._session.call(Cmd.OBJ_INFO, {"handle": self.resolve(), "reveal": reveal},
                                  selector=self._selector)

    @property
    def text(self) -> str:
        """Display text: a button's label, a field's contents, a label's caption."""
        return self._info().get("text", "")

    @property
    def value(self) -> Any:
        """Value of a value-bearing widget such as a slider or spin box."""
        return decode_value(self._info().get("value"))

    @property
    def is_visible(self) -> bool:
        """Whether the object is visible. Reading this never waits.

        One that is only scrolled out of view counts as visible. A row that its view hides does
        not, nor does one in a closed branch, or a cell in a hidden column.
        """
        return bool(self._info().get("visible"))

    @property
    def is_enabled(self) -> bool:
        """Whether the object accepts input."""
        return bool(self._info().get("enabled"))

    @property
    def is_checked(self) -> bool:
        """Whether a checkable object is checked.

        A box that shows a dash is not, although Qt's own ``checked`` property says so:
        :attr:`is_partially_checked` is for that.
        """
        return check_state(self._info()) == "checked"

    @property
    def is_partially_checked(self) -> bool:
        """Whether a box shows the dash of a third state: neither checked nor unchecked."""
        return check_state(self._info()) == "partially checked"

    @property
    def geometry(self) -> tuple:
        """Geometry as ``(x, y, width, height)``, relative to the parent.

        For a row or a cell, relative to its view's viewport, and scrolled into view first.
        """
        return tuple(self._info(reveal=True).get("geometry", ()))

    @property
    def class_name(self) -> str:
        """Qt class name, e.g. ``"QPushButton"``."""
        return self._info().get("class", "")

    @property
    def object_name(self) -> str:
        """The object's ``objectName``, empty when the application never set one."""
        return self._info().get("objectName", "")

    @property
    def exists(self) -> bool:
        """Whether anything currently matches. Does not wait.

        A property, like every other state reader on this class. It was briefly a method, which
        is the worst possible shape for it: ``if loc.exists:`` tested a bound object and was
        therefore always true, so ``assert not loc.exists`` could never fail.

        Returns:
            True when at least one object matches. False, too, when the window or object it
            searches inside has gone: nothing exists in a closed dialog.
        """
        try:
            return self.count > 0
        except StaleObjectError:
            return False

    def __getitem__(self, name: str) -> Any:
        """Read any property by name, e.g. ``locator["echoMode"]``.

        That is a ``Q_PROPERTY``, or a dynamic property the application has set on the object.

        Args:
            name: Property name.

        Returns:
            The decoded value, or ``None`` when the object has no such property: a dynamic one
            appears only when it is first set. ``expect(locator).to_have_property(...)`` tells the
            two apart, and so reports a misspelt name. Types JSON cannot express come back as
            tagged objects; see ``docs/PROTOCOL.md`` section 3.
        """
        return self._property(name)[1]

    def _property(self, name: str) -> tuple[bool, Any]:
        """Whether the object has a property, and its value.

        Args:
            name: Property name.

        Returns:
            Both. An agent too old to say whether there is one is taken to mean that there is.
        """
        found = self._session.call(Cmd.GET_PROPERTY, {"handle": self.resolve(), "name": name},
                                   selector=self._selector)
        return found.get("exists", True), decode_value(found.get("value"))

    def __setitem__(self, name: str, value: Any) -> None:
        """Write any writable ``Q_PROPERTY`` by name.

        The value is coerced to the property's declared type, so ``[x, y]`` reaches a ``QPoint``
        property and ``[w, h]`` a ``QSize`` one.

        Args:
            name: Property name.
            value: Value to write.

        Raises:
            UnsupportedOperationError: No such property, or it is read-only.
        """
        self._session.call(Cmd.SET_PROPERTY,
                           {"handle": self.resolve(), "name": name, "value": value},
                           selector=self._selector)

    def properties(self, declared_only: bool = False) -> list[dict]:
        """List every ``Q_PROPERTY`` on the object.

        Each entry carries ``name``, ``type``, ``readable``, ``writable``, ``declared_in`` and,
        when readable, its current ``value``.

        Args:
            declared_only: Keep only what this object's own class introduced, dropping the sixty
                or so it inherits from QWidget.

        Returns:
            One entry per property, in meta-object order.
        """
        # `.get`, not the raw response: this returned the whole {"properties": [...]} envelope,
        # so iterating it yielded the string "properties" and every caller got an AttributeError
        # the first time it touched an entry. The annotation had said list[dict] throughout.
        found = self._session.call(
            Cmd.LIST_PROPERTIES, {"handle": self.resolve()}
        ).get("properties", [])
        if declared_only:
            own = self.class_name
            found = [p for p in found if p.get("declared_in") == own]
        return found

    def call_native(self, module: str, symbol: str, argument: str,
                    signature: str = "cstr(bool*,cstr)") -> tuple[bool, str]:
        """Call an exported C++ method on this object, by symbol. The last resort.

        Plain public methods are invisible to the meta-object system, so a library can expose
        its whole API and none of it be reachable through :meth:`invoke`. This calls one anyway,
        by resolving the exported symbol in a module the application has already loaded.

        **This is sharp.** The agent runs inside the application under test, so a wrong signature
        is an access violation rather than an exception. Two things blunt it: only an
        already-loaded module is used, never one the agent loads itself; and on MSVC the call is
        made behind a structured-exception guard, so a fault comes back as an error instead of
        taking the application down. Neither makes a wrong signature *correct* -- check with a
        selector that the object really is an instance of the declaring class first, remembering
        that type matching walks the inheritance chain.

        Prefer :meth:`invoke` whenever the method is a slot or ``Q_INVOKABLE``. Reach for this
        only when :meth:`methods` has shown that it is not.

        Args:
            module: DLL the symbol lives in, e.g. ``"nlvqtb.dll"``. Must already be loaded.
            symbol: The exact exported name. C++ names are mangled; take the spelling from
                ``dumpbin /exports``.
            argument: The single string argument.
            signature: Which shape is being called. Only ``"cstr(bool*,cstr)"`` --
                ``const char *(bool *ok, const char *arg)`` -- is supported so far.

        Returns:
            ``(ok, value)``, where ``ok`` is what the callee wrote through its ``bool *``.

        Raises:
            LiberaQtError: The module is not loaded, the symbol does not exist, the signature is
                unsupported, or the call faulted.
        """
        result = self._session.call(Cmd.CALL_NATIVE, {
            "handle": self.resolve(), "module": module, "symbol": symbol,
            "signature": signature, "args": [argument],
        })
        return bool(result.get("ok")), str(result.get("value", ""))

    def accessible(self, depth: int = -1) -> dict:
        """What a screen reader would see beneath this object.

        The other general way into a widget that paints its own contents. Qt's accessibility
        framework exists so such a widget can describe what it drew -- a name, a role and a
        **rect per element** -- without exposing any QObjects. Where it is implemented, this is
        the only route that yields coordinates for things that are not objects.

        Rects are in *screen* coordinates, as QAccessible reports them.

        It is only as good as the widget's own implementation, and plenty implement nothing. A
        widget that does reports itself with no children, which is a real answer -- and worth
        having, because it distinguishes "nothing is exposed" from "we looked in the wrong
        place". Measured: Assistant's documentation tree reports 73 children with individual
        rects; Libero's NLview canvas reports zero.

        Args:
            depth: Levels to descend. ``-1`` for the whole tree, ``0`` for this object alone.

        Returns:
            ``{"accessibility_active": bool, "supported": bool, "root": {...}}``. ``supported``
            is false when the object has no accessible interface at all. ``accessibility_active``
            reports whether the framework is switched on in the process, which is reported
            separately because "off" and "exposes nothing" look identical from the outside.
        """
        return self._session.call(Cmd.ACCESSIBLE,
                                  {"handle": self.resolve(), "depth": depth})

    def methods(self, declared_only: bool = False, callable_only: bool = False) -> list[dict]:
        """Everything the meta-object knows how to call on this object.

        The companion to :meth:`properties`. Between them they are the entire surface a QObject
        offers when you do not have its headers, which is the situation for every third-party
        widget -- and the only way in at all for one that paints its own contents, where nothing
        is reachable through the object tree.

        Each entry carries ``name``, ``signature``, ``kind`` (``slot``, ``signal``, ``method``
        for a ``Q_INVOKABLE``, or ``constructor``), ``callable``, ``return_type``,
        ``parameters`` and ``declared_in``.

        Signals are listed but never ``callable``: emitting one fakes an event the application
        never had, which makes a test lie rather than drive anything.

        Args:
            declared_only: Keep only what this object's own class introduced, dropping the
                hundred-odd it inherits from QWidget and QObject.
            callable_only: Keep only what :meth:`invoke` can actually call.

        Returns:
            One dict per method, in meta-object order.

        Example:
            Finding out what a custom canvas offers::

                for m in canvas.methods(declared_only=True, callable_only=True):
                    print(m["signature"])
        """
        found = self._session.call(Cmd.LIST_METHODS, {"handle": self.resolve()}).get("methods", [])
        if declared_only:
            own = self.class_name
            found = [m for m in found if m.get("declared_in") == own]
        if callable_only:
            found = [m for m in found if m.get("callable")]
        return found

    def invoke(self, method: str, *args: Any, queued: bool = False) -> Any:
        """Call a slot or ``Q_INVOKABLE`` method on the object.

        Only those two are reachable: plain public functions are invisible to Qt's meta-object
        system. If lookup fails the error lists what *is* invokable on the class.

        Args:
            method: Method name.
            *args: Arguments, coerced to the declared parameter types.
            queued: Post the call instead of making it, and return as soon as it is queued.
                Required for anything that opens a modal dialog: such a method does not return
                until the dialog is dismissed, so a direct call would strand the reply for as
                long as the dialog is up. The return value is lost, so this is opt-in.

        Returns:
            The decoded return value, or ``None`` for a void method or a queued call.

        Raises:
            UnsupportedOperationError: No such slot or invokable method.

        Example:
            Opening a modal wizard from a menu action::

                win.locator("QAction[text='New Project']").invoke("trigger", queued=True)
        """
        params = {"handle": self.resolve(), "method": method, "args": list(args)}
        if queued:
            params["queued"] = True
        return decode_value(
            self._session.call(Cmd.INVOKE, params, selector=self._selector).get("value")
        )

    def evaluate(self, expression: str) -> Any:
        """Evaluate a JavaScript expression in this item's QML context. Qt Quick only.

        **Not implemented by the agent yet.** ``quick.evaluate`` is not registered, so this
        raises :class:`~liberaqt.errors.UnsupportedOperationError` against every current agent,
        Qt Quick or not. QML *discovery* works -- locators reach Quick items and read their
        properties -- but the ``quick.*`` commands do not exist. Check
        ``app.supports(Cmd.QUICK_EVALUATE)`` rather than assuming.

        Args:
            expression: Expression to evaluate, e.g. ``"model.count"``.

        Returns:
            The decoded result.

        Raises:
            UnsupportedOperationError: Always, at present -- see above.
        """
        return decode_value(
            self._session.call(Cmd.QUICK_EVALUATE,
                               {"handle": self.resolve(), "expression": expression},
                               selector=self._selector).get("value")
        )

    def wait_for_signal(self, signal: str, timeout: float | None = None) -> None:
        """Block until the object emits a signal.

        For work that finishes on its own schedule, where waiting for the UI to go idle is not a
        precise enough answer.

        Args:
            signal: Signal name, e.g. ``"clicked"``.
            timeout: Seconds to wait. Defaults to the session timeout.

        Raises:
            TimeoutError: The signal did not arrive in time.
        """
        timeout = self._session.timeouts.resolve(timeout)
        self._session.call(Cmd.WAIT_SIGNAL,
                           {"handle": self.resolve(), "signal": signal,
                            "timeout_ms": int(timeout * 1000)},
                           timeout=timeout + 1)

    # ------------------------------------------------------------------ item views

    def to_records(self, max_rows: int | None = None) -> list[dict]:
        """Read a model-backed view's contents as one dict per row.

        The keys are the columns' names, as :meth:`headers` gives them and in that order.

        A view shows one branch of its model, and that is what this reads: the rows it shows with
        everything closed. Those beneath a row are read from that row, as in
        ``view.item("Arithmetic").to_records()``.

        Args:
            max_rows: Stop after this many rows. A view can be very large (Qt Assistant's index
                is over 34,000 rows), and polling one to see whether it has populated should not
                cost a megabyte a time.

        Returns:
            One dict per row, in model order.

        Raises:
            UnsupportedOperationError: The object is not a model-backed view.
        """
        params: dict[str, Any] = {"handle": self.resolve()}
        if max_rows is not None:
            params["max_rows"] = max_rows
        data = self._session.call(Cmd.MODEL_DATA, params)
        columns = data.get("headers", [])           # the agent's JSON has them sorted by name
        return [{name: row[name] for name in columns if name in row} | row
                for row in data.get("rows", [])]

    def headers(self) -> list[str]:
        """The names of the view's columns, in order: what its horizontal header reads.

        :meth:`cell` and :meth:`click_header` take them, and they are the keys of
        :meth:`to_records`.

        Returns:
            One name per column. A column without a caption has its zero-based index as a string.
            Where several have the same caption, the first keeps it and each later one gets its
            index as well: ``["Name", "Size", "Name [2]"]``.

        Raises:
            UnsupportedOperationError: The object is not a model-backed view.
        """
        return self._session.call(
            Cmd.MODEL_DATA, {"handle": self.resolve(), "max_rows": 0}
        ).get("headers", [])

    def parent(self) -> Locator:
        """The object one level above this one in the tree.

        The only direction the selector language cannot express: everything else searches
        downwards. Note that a parent is often not the widget you would point at on screen --
        Qt puts layouts, viewports and internal containers in between -- so :meth:`ancestor` is
        usually the one you want.

        Unlike :meth:`locator` this resolves immediately, because there is nothing to defer: the
        answer is a specific object, not a selector that might match later.

        Returns:
            A locator bound to the parent.

        Raises:
            ObjectNotFoundError: The object is a root and has no parent.

        Example:
            Stepping off a button onto whatever holds it::

                button.parent().class_name
        """
        # No `selector=`: resolution already succeeded, so a `not_found` from here is about
        # what lies *above* the object, and the agent's message -- which names the chain it
        # walked -- is the whole diagnosis. Passing the selector would make `from_agent_error`
        # rebuild it as "no object matched selector: QPushButton#add" and throw that away.
        result = self._session.call(Cmd.ANCESTOR, {"handle": self.resolve()})
        return _HandleLocator(self._session, self._selector, result["handle"])

    def ancestor(self, selector: SelectorLike = None, /, **kwargs: Any) -> Locator:
        """The nearest object above this one that matches, however many levels up it is.

        A parent is one step; an ancestor is any number. That difference is the whole point:
        real applications bury a widget several layers below the thing it belongs to, so
        ``view.parent()`` lands on a splitter or a viewport while
        ``view.ancestor("QDockWidget")`` reaches the dock.

        The search starts at the parent, so an object never matches itself.

        Args:
            selector: Selector string, dict, or parsed ``Selector`` the ancestor must match.
            **kwargs: Selector fields given as keywords, e.g. ``type="QDockWidget"``.

        Returns:
            A locator bound to the nearest matching ancestor.

        Raises:
            ObjectNotFoundError: Nothing above the object matched. The message lists the chain
                that was walked, which usually shows why.

        Example:
            Finding the dock a deeply nested view lives in::

                view.ancestor("QDockWidget").object_name
        """
        want = sel.coerce(selector, **kwargs)
        _require_features(self._session, want)
        # No `selector=`, for the reason given in `parent`: it would replace the agent's
        # chain-walking diagnosis with a generic "nothing matched this selector".
        result = self._session.call(
            Cmd.ANCESTOR, {"handle": self.resolve(), "selector": want.to_json()},
        )
        return _HandleLocator(self._session, self._selector, result["handle"])

    def _item_rect(self, params: dict, timeout: float | None, description: str) -> Locator:
        """Resolve an item-view address, retrying while the model fills.

        An item view populated from a worker thread is the commonest asynchronous thing a
        desktop application does, and ``wait_for_idle`` does not cover it: the event queue
        drains while the model is still empty. Without this these three read as the one corner
        of the API that does not wait, in a library whose first promise is that everything does.

        Args:
            params: Command parameters, minus the handle.
            timeout: Seconds to keep retrying. Defaults to the session timeout.
            description: Phrase for the timeout message.

        Returns:
            A locator bound to the matched item.
        """
        timeout = self._session.timeouts.resolve(timeout)

        def once() -> Locator:
            result = self._session.call(
                Cmd.ITEM_RECT, {"handle": self._resolve_now(), "reveal": False, **params}
            )
            return _HandleLocator(self._session, self._selector, result["handle"])

        return retry(once, timeout=timeout, description=description)

    def row(self, has_text: str | None = None, index: int | None = None,
            timeout: float | None = None) -> Locator:
        """Locate a row in an item view.

        A row found by its text goes on being that row, wherever sorting or filtering the view
        moves it. A row asked for by ``index`` is whichever one is at that position each time it
        is used. When the view has no such row any more, :attr:`exists` is False and an action
        waits for it to come back, then fails with ``StaleObjectError`` as the reason; it is
        never done to another row instead.

        The row is all of its columns, so :attr:`geometry`, :meth:`screenshot` and
        :meth:`highlight` cover every one that shows. :attr:`text` is one cell's, and that is
        where a click lands: the cell that contains ``has_text``, or the first one. For another
        cell of the row, use :meth:`cell`, as in ``view.row("Volume").cell("Value")``.

        Looking a row up leaves the view as it is. An action on the row scrolls to it first.

        Args:
            has_text: Match the row containing this text in any cell.
            index: Zero-based row index, as an alternative to ``has_text``.
            timeout: Seconds to keep retrying while the model fills.

        Returns:
            A locator bound to the matched row.

        Raises:
            TimeoutError: No row matched in time, wrapping the real reason.
        """
        # "has_text" means containing, matching filter(has_text=...) and the docstring above.
        # select_item() deliberately stays exact: choosing "Widget" should not select "Widgets".
        return self._item_rect({"text": has_text, "row": index, "match": "contains"},
                               timeout, f"row in {self._selector}")

    def item(self, text: str, timeout: float | None = None) -> Locator:
        """Locate an item by its exact text, at any depth.

        The exact-match counterpart to :meth:`row`, whose ``has_text`` means *containing*. Reach
        for this whenever one label is a substring of another: searching a Libero design flow
        for "Synthesize" with ``row()`` finds "Verify Pre-Synthesized Design" first.

        The rows that the view has open are searched first, top to bottom, and then its closed
        branches, so a node the view has never expanded is still found. Branches the model has not
        loaded are loaded for that, but not without end: a file tree has a whole disk beneath it.
        When the search gives up, the error says so; look for the parent first then, and in that:
        ``view.item("src").item("main.cpp")``.

        What it finds is a whole row, and goes on being that row wherever it moves, as for
        :meth:`row`.

        Args:
            text: The item's text, matched exactly.
            timeout: Seconds to keep retrying while the model fills.

        Returns:
            A locator bound to the matched item.

        Raises:
            TimeoutError: No item had that text in time, wrapping the real reason.
        """
        return self._item_rect({"text": text}, timeout, f"item {text!r} in {self._selector}")

    def cell(self, row: int | str | None = None, column: int | str | None = None,
             timeout: float | None = None) -> Locator:
        """Locate a single cell in an item view, or in one row of it.

        In a view, give the row and the column. It is whichever cell is at that position each time
        it is used, so sorting the view changes what it reads. Once the view has no such row, it
        is gone, as for :meth:`row`.

        In a row, give the column alone: ``view.row("Volume").cell("Value")``. That is a cell of
        that very row, and goes on being one wherever the row moves. Given a row as well, it is a
        cell of one of the rows beneath it.

        Args:
            row: Zero-based row index. Left out, along with its place, for a cell of a row.
            column: Zero-based column index, or the column's header text.
            timeout: Seconds to keep retrying while the model fills.

        Returns:
            A locator bound to the cell.

        Raises:
            TimeoutError: No such cell appeared in time, wrapping the real reason. For a column
                that does not exist, it lists those that do.
        """
        if column is None:
            row, column = None, row
        where = repr(column) if row is None else f"({row}, {column!r})"
        return self._item_rect({"row": row, "column": column}, timeout,
                               f"cell {where} in {self._selector}")

    def click_header(self, column: int | str, button: str = "left",
                     modifiers: list[str] | None = None, timeout: float | None = None,
                     mode: str | None = None) -> None:
        """Click the header of a column, which in many views sorts them by that column.

        The view is scrolled sideways to the column first, if it has to be.

        Args:
            column: The column's header text, or its zero-based index.
            button: ``"left"``, ``"right"`` or ``"middle"``.
            modifiers: Held modifiers, e.g. ``["Ctrl", "Shift"]``.
            timeout: Seconds to wait for the header to become clickable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.

        Raises:
            TimeoutError: There is no such column, or its header does not show, wrapping the real
                reason.
            UnsupportedOperationError: The object has no column headers: it is not a table or a
                tree.

        Example:
            Sorting by a column, the largest first::

                files.click_header("Size")
                files.click_header("Size")
        """
        timeout = self._session.timeouts.resolve(timeout)

        def find() -> dict:
            return self._session.call(Cmd.HEADER_RECT,
                                      {"handle": self._resolve_now(), "column": column})

        found = retry(find, timeout=timeout,
                      description=f"the header of column {column!r} in {self._selector}")
        x, y, width, height = found["rect"]
        _HandleLocator(self._session, self._selector, found["handle"]).click(
            button=button, modifiers=modifiers, position=(x + width // 2, y + height // 2),
            timeout=timeout, mode=mode)

    def __repr__(self) -> str:
        suffix = f":nth({self._index})" if self._index is not None else ""
        return f"<Locator {self._selector}{suffix}>"


def _with_position(params: dict, position: tuple | None) -> dict:
    if position is not None:
        params["pos"] = [int(position[0]), int(position[1])]
    return params


class _HandleLocator(Locator):
    """A locator already bound to a resolved handle (result of .all(), .row(), ...).

    Deliberately does not search again: it will raise ``StaleObjectError`` if the object goes
    away, which is the honest behaviour for a snapshot. The handle of a row or a cell says which
    one was asked for, and the agent works out where that is each time it is used.

    Args:
        session: The wire session used for every command.
        selector: The selector this handle came from, kept for error messages.
        handle: The already-resolved agent handle.
    """

    def __init__(self, session: Session, selector: sel.Selector, handle: str):
        super().__init__(session, selector)
        self._handle = handle

    @property
    def _is_narrowed(self) -> bool:
        """Always: a handle locator is one object by construction.

        So chaining beneath it scopes to that object, rather than re-running the selector it
        came from and matching every sibling as well.
        """
        return True

    @property
    def _bound(self) -> str | None:
        return self._handle

    def resolve(self, timeout: float | None = None) -> str:
        """Return the bound handle without searching.

        Args:
            timeout: Accepted for signature compatibility, and unused.

        Returns:
            The handle this locator was built with.
        """
        return self._handle

    def __repr__(self) -> str:
        return f"<Locator handle={self._handle} from {self._selector}>"



