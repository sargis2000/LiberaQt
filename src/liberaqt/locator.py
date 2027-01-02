# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""Lazy, chainable, auto-waiting element handle.

A ``Locator`` holds a selector, not an object. Nothing is sent over the wire until an action or a
state read happens, and resolution is retried until the timeout expires. This is what makes tests
survive the UI not being ready yet, which is the single largest source of flakiness in GUI tests.
"""

from __future__ import annotations

import difflib
import os
import time
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any, NamedTuple, TypeVar, Union

from . import _args
from . import selectors as sel
from .errors import (
    AmbiguousSelectorError,
    InvalidArgumentError,
    LiberaQtError,
    LiberaQtTimeoutError,
    NotActionableError,
    ObjectNotFoundError,
    StaleObjectError,
    UnsupportedOperationError,
)
from .keyboard import chord_hint, keystrokes
from .protocol import Cmd, check_state, decode_value
from .waits import retry, settle

if TYPE_CHECKING:
    from .session import Session
    from .suggest import Inspection

SelectorLike = Union[str, dict[str, Any], "sel.Selector", None]

T = TypeVar("T")

#: What a message says of each of several objects that match, where one was meant.
_TOLD_APART_BY = ("class", "objectName", "text", "visible", "enabled", "geometry")


def _picked(items: Sequence[T], index: int | None) -> Sequence[T]:
    """All of the items, or if there is an index only that one, or none when it is not there."""
    if index is None:
        return items
    return [items[index]] if -len(items) <= index < len(items) else []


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
    """A hyperlink in a rich-text view, as ``Locator.links()`` reads it.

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

    By default a locator is *strict*: resolving it when the selector matches several objects is an
    error rather than a silent pick of the first. Use ``nth()``, ``first`` or ``last`` to choose
    deliberately.

    Whether there is such an object is asked with ``exists`` or ``count``, or with
    ``expect(locator).to_exist()``. ``if locator:`` raises, because a locator is there whether or
    not an object is. Two locators are equal when both are bound to the same object already, as
    those of ``all()`` and windows are; ``button in dialog.locator("QPushButton").all()`` works.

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
                       strict=self._strict, parent=self._parent)

    def child(self, selector: SelectorLike = None, /, **kwargs: Any) -> Locator:
        """Build a locator for a *direct* child, excluding deeper descendants.

        Args:
            selector: Selector string, dict, or parsed ``Selector``.
            **kwargs: Selector fields given as keywords.

        Returns:
            A new unresolved locator matching only immediate children.
        """
        wanted = sel.coerce(selector, **kwargs)
        # A copy, because a selector that was passed in is the caller's, and may be used again.
        child = sel.Selector(steps=[replace(wanted.steps[0], direct_child=True), *wanted.steps[1:]],
                             source=f"> {wanted}")
        if self._is_narrowed:
            return self._scoped_child(child)
        return Locator(self._session, sel.join(self._selector, child), self._root,
                       strict=self._strict, parent=self._parent)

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
    def _label(self) -> str:
        """What messages call this locator: what it looks for, and where."""
        picked = "" if self._index is None else f":nth({self._index})"
        where = "" if self._parent is None else f" in {self._parent._label}"
        return f"{self._selector}{picked}{where}"

    @property
    def _bound(self) -> str | None:
        """The handle this locator is pinned to, or ``None`` when it is a search.

        A bound locator -- an ``.all()`` element, a parent, a window -- is one object by
        construction. Plural questions about it (``first``, ``nth``, ``all``,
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
            InvalidArgumentError: No condition was given, or a second ``has`` or ``has_not``: an
                object can be asked for one of each.
            TypeError: This locator is already one object, so there is no match set to narrow.
        """
        if self._is_narrowed:
            raise TypeError(f"filter() narrows a search, and {self!r} is one object already; "
                            "filter first, and then take .first, .nth() or .all()")
        given = {"has": has, "has_text": has_text, "has_not": has_not}
        said = ", ".join(f"{name}={str(value)!r}" for name, value in given.items()
                         if value is not None)
        if not said:
            raise InvalidArgumentError("filter() takes has, has_text or has_not")
        last = replace(self._selector.steps[-1])
        if has is not None:
            if last.has is not None:
                raise InvalidArgumentError(f"{self!r} has a condition has= already, and can take "
                                           "one only")
            last.has = sel.coerce(has)
        if has_not is not None:
            if last.has_not is not None:
                raise InvalidArgumentError(f"{self!r} has a condition has_not= already, and can "
                                           "take one only")
            last.has_not = sel.coerce(has_not)
        if has_text is not None:
            contained = _args.part(has_text, "has_text is a text")
            last.attrs = [*last.attrs, sel.Attr("text", "*=", contained)]
        narrowed = sel.Selector(steps=[*self._selector.steps[:-1], last],
                                source=f"{self._selector}.filter({said})")
        return Locator(self._session, narrowed, self._root, strict=self._strict,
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
        _args.whole(index, "nth() takes a whole number")
        if self._is_narrowed:
            return self._only(index)
        return Locator(self._session, self._selector, self._root, index, strict=False,
                       parent=self._parent)

    def _only(self, index: int) -> Locator:
        """This locator, which is one object, as the match at a position."""
        if index in (0, -1):
            return self
        raise IndexError(f"nth({index}) of {self!r}, which is one object already: only nth(0) and "
                         "nth(-1) name it")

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
        question ``count`` answers with zero. Looping over "however many there are" must not have to
        be written inside a try.

        Returns:
            One locator per matching object, in tree order. Empty when nothing matched.
        """
        if self._bound is not None:
            return [self] if self.exists else []
        handles = self._find(allow_empty=True)
        return [_HandleLocator(self._session, self._selector, handles[at],
                               Locator(self._session, self._selector, index=at,
                                       parent=self._parent)._label)
                for at in _picked(range(len(handles)), self._index)]

    def __iter__(self) -> Iterator[Locator]:
        return iter(self.all())

    def __bool__(self) -> bool:
        if self._bound is None:
            raise TypeError(f"{self!r} is a way to find an object, and is there whether or not the "
                            "object is; ask .exists, or use expect(...).to_exist()")
        return True

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Locator):
            return NotImplemented
        return self is other or (self._bound is not None and self._bound == other._bound
                                 and self._session is other._session)

    def __hash__(self) -> int:
        return object.__hash__(self) if self._bound is None else hash(self._bound)

    @property
    def count(self) -> int:
        """How many objects currently match. Zero is a valid answer, not an error.

        Of a locator for one object, 1 while there is one and 0 while there is none: of the third
        match, of an element of ``all()``, of a window.
        """
        if self._bound is not None:
            found = self._session.call(Cmd.EXISTS, {"handle": self._bound})
            return 1 if found.get("exists") else 0
        return len(_picked(self._find(allow_empty=True), self._index))

    # ------------------------------------------------------------------ resolution

    def _find(self, allow_empty: bool = False) -> list[str]:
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
            {"selector": self._selector.to_json(), "root": root, "limit": 0},
            selector=self._label,
        )
        handles = result.get("handles", [])
        if not handles and not allow_empty:
            message = f"no object matched selector: {self._label}"
            # The near misses are those of the first step that nothing satisfied, which need not be
            # the last one: a dialog that is not open has no button either.
            steps, failed = self._selector.steps, result.get("failed_step")
            if failed is not None and len(steps) > 1:
                message += f"\n  nothing matched its part {sel.render(steps[failed])}"
            raise ObjectNotFoundError(self._selector, result.get("near_misses"), message=message)
        return handles

    def resolve(self, *, timeout: float | None = None) -> str:
        """Resolve to exactly one handle, retrying until the timeout expires.

        Args:
            timeout: Seconds to keep retrying. ``0`` makes exactly one attempt. Defaults to the
                session timeout.

        Returns:
            The agent handle for the matched object.

        Raises:
            LiberaQtTimeoutError: Still unresolved when the timeout expired. The chained cause
                carries the real reason, which is usually an ObjectNotFoundError listing near
                misses or an AmbiguousSelectorError naming the candidates.
        """
        return retry(self._resolve_now, timeout=self._session.timeouts.resolve(timeout),
                     description=f"locator {self._label}")

    def _resolve_now(self) -> str:
        """Resolve to exactly one handle in one attempt, for a caller that retries by itself.

        Returns:
            The agent handle for the matched object.

        Raises:
            ObjectNotFoundError: Nothing matched, or not as many objects as ``nth()`` needs.
            AmbiguousSelectorError: Several matched, and this locator is strict.
        """
        if self._bound is not None:
            return self._bound
        handles = self._find()
        if self._index is not None:
            picked = _picked(handles, self._index)
            if not picked:
                raise ObjectNotFoundError(f"{self._label} (only {len(handles)} matches)")
            return picked[0]
        if len(handles) > 1 and self._strict:
            raise AmbiguousSelectorError(
                self._label, self._describe(handles[:8]), total=len(handles)
            )
        return handles[0]

    def _describe(self, handles: list[str]) -> list[dict[str, Any]]:
        """Describe candidate objects for an error message.

        Never raises. A diagnostic that fails must not replace the failure it exists to explain,
        and a handle can legitimately go stale between the find and this call.

        Args:
            handles: Handles to describe.

        Returns:
            One description per handle, falling back to a bare handle where lookup failed. What a
            password field holds is not in it.
        """
        described = []
        for handle in handles:
            try:
                info = self._session.call(Cmd.OBJ_INFO, {"handle": handle})
            except LiberaQtError:
                info = {}
            described.append({"handle": handle, **{
                name: info[name] for name in _TOLD_APART_BY
                if name in info and not (name == "text" and info.get("secret"))}})
        return described

    # ------------------------------------------------------------------ actions

    def _act(self, cmd: str, params: dict[str, Any] | None = None, timeout: float | None = None,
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
            LiberaQtTimeoutError: The object never became actionable, wrapping the real reason. Or
                the action was sent and the application did not answer, which the message then
                says.
        """
        return self._act_on(cmd, params, timeout=timeout, actionable=actionable, takes=takes)[1]

    def _act_on(self, cmd: str, params: dict[str, Any] | None = None, timeout: float | None = None,
                actionable: bool = True, takes: float = 0.0) -> tuple[str, Any]:
        """Do what ``_act()`` does, and say which object it was done to.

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
                self._session.call(Cmd.OBJ_INFO, info_params, selector=self._label)
            payload = {"handle": handle}
            payload.update(params or {})
            # No `selector=` on the action itself. Resolution already succeeded -- we hold a
            # handle -- so a `not_found` from here is about something *inside* the widget: a
            # tab, a row, a menu entry. The agent's message is the whole diagnosis and lists
            # what was really there; attaching the selector would make `from_agent_error`
            # rebuild it as "no object matched selector: QTabWidget" and throw that away.
            return handle, self._send_once(cmd, payload, deadline, takes)

        result = retry(once, timeout=timeout, description=f"action {cmd} on {self._label}")
        settle(self._session, f"{cmd} on {self._label}")
        return result

    def _send_once(self, cmd: str, payload: dict[str, Any], deadline: float,
                   takes: float = 0.0) -> Any:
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
                f"{cmd} on {self._label} was sent, and the application did not answer. It may "
                f"have been done, or may still be, so it was not sent again: {exc}")
            error.retryable = False
            raise error from exc
        except LiberaQtError as exc:
            # `internal` is something that broke while it was done, and "typed" says how much of a
            # text had been.
            if type(exc) is LiberaQtError or "typed" in exc.data:
                exc.retryable = False
            raise

    def click(self, *, button: str = "left", modifiers: str | Iterable[str] | None = None,
              position: tuple[float, float] | None = None, count: int = 1,
              timeout: float | None = None, mode: str | None = None) -> None:
        """Click the object with a real mouse event.

        Args:
            button: ``"left"``, ``"right"`` or ``"middle"``.
            modifiers: Held modifiers, e.g. ``["Ctrl", "Shift"]`` or ``"Ctrl+Shift"``.
            position: ``(x, y)`` from the top left corner of the object, row or cell. Defaults to
                its centre.
            count: Number of clicks; ``2`` is a double click.
            timeout: Seconds to wait for the object to become clickable.
            mode: ``"native"`` or ``"synthetic"``, overriding the session's input mode for this
                one click; see ``Application.set_input_mode()``.

        Raises:
            InvalidArgumentError: There is no such button or modifier key.
            UnsupportedOperationError: The object is a Qt Quick item, and mouse input at Qt Quick
                is not supported yet.
        """
        self._act(Cmd.CLICK, {"button": _args.button(button),
                              "modifiers": _args.modifiers(modifiers),
                              "count": _args.count(count),
                              **_args.position(position), **_args.mode(mode)}, timeout=timeout)

    def double_click(self, *, button: str = "left", modifiers: str | Iterable[str] | None = None,
                     position: tuple[float, float] | None = None, timeout: float | None = None,
                     mode: str | None = None) -> None:
        """Double-click the object.

        Args:
            button: As for ``click()``, like the rest.
            modifiers: Held modifiers.
            position: ``(x, y)`` within the object, instead of its centre.
            timeout: Seconds to wait for the object to become clickable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        self.click(button=button, modifiers=modifiers, position=position, count=2,
                   timeout=timeout, mode=mode)

    def right_click(self, *, modifiers: str | Iterable[str] | None = None,
                    position: tuple[float, float] | None = None, timeout: float | None = None,
                    mode: str | None = None) -> None:
        """Right-click the object, usually to open a context menu.

        Args:
            modifiers: As for ``click()``, like the rest.
            position: ``(x, y)`` within the object, instead of its centre.
            timeout: Seconds to wait for the object to become clickable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        self.click(button="right", modifiers=modifiers, position=position, timeout=timeout,
                   mode=mode)

    def hover(self, *, timeout: float | None = None, mode: str | None = None) -> None:
        """Move the pointer over the object, for tooltips and hover states.

        Args:
            timeout: Seconds to wait for the object to become hoverable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        self._act(Cmd.HOVER, _args.mode(mode), timeout=timeout)

    def fill(self, text: str, *, timeout: float | None = None) -> None:
        """Clear a field and set its text in one shot, by writing the property.

        The one action here that is deliberately not user input: it writes the text directly instead
        of typing, so nothing the application does *per keystroke* happens -- no ``textEdited``, no
        completer popup, no ``keyPressEvent`` override. Use it to set up state you are not testing,
        and ``type()`` when the typing is the thing under test.

        What a user could never have entered is refused rather than written, because that would be
        a false pass, and a silent one: a text for a field that is read-only or disabled, one that
        is longer than the field takes, or one that its validator or input mask rejects. So is a
        text for something that is no field, such as a button. A spin box takes its number as the
        text it would show, as in ``fill("12 %")``.

        That the field shows is deliberately *not* required: filling one on a form page that is
        not currently shown is exactly what a state-setup helper is for.

        Args:
            text: Text to set. Empty clears the field.
            timeout: Seconds to wait for the object to become editable.

        Raises:
            TypeError: ``text`` is not a ``str``.
        """
        # actionable=False because the generic probe requires visibility, which contradicts
        # the paragraph above: a field on a form page that is not currently shown is hidden.
        # input.set_text enforces the conditions that actually matter for it itself.
        self._act(Cmd.SET_TEXT, {"text": _args.text(text, "fill() takes a text"),
                                 "mode": "synthetic"}, timeout=timeout, actionable=False)

    def type(self, text: str, *, delay: float = 0.0, chords: bool = True,
             timeout: float | None = None, mode: str | None = None) -> None:
        """Type character by character, as a person would.

        Each character is a real press and release carrying both a key code and its text, so
        shortcuts, type-ahead and key handlers all see it. Unlike ``fill()`` this cannot write into
        a field the user could not type into. The object is given keyboard focus first, as a click
        would give it, a Qt Quick item included.

        Key chords may be embedded in the text, wrapped in angle brackets:
        ``type("hello<Ctrl+A>replaced<Return>")`` types, selects all, types over the selection
        and presses Return. A ``<`` that does not open a chord-shaped token -- ``"a < b"`` --
        types literally; one that does -- ``"<b>"`` -- is pressed as a key.

        The typing goes on where the keys lead, as a person's does: ``type("bob<Tab>secret")``
        types the name into this field and the password into the next one. It ends with the window
        that it began in: when a key in the text closes that one, the rest is not typed into the
        window behind it.

        Args:
            text: Text to type, with optional ``<Key>`` chords.
            delay: Seconds between keystrokes, for applications that debounce input.
            chords: Whether ``<Key>`` in the text is a key to press. ``False`` types it as it
                stands, for a text that comes from elsewhere.
            timeout: Seconds to wait for the object to become editable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.

        Raises:
            TypeError: ``text`` is not a ``str``.
            InvalidArgumentError: ``<...>`` in the text is not the name of a key.
            StaleObjectError: The window closed before the whole text had been typed.
        """
        _args.text(text, "type() takes a text")
        how = _args.mode(mode)
        timeout = self._session.timeouts.resolve(timeout)
        deadline = time.monotonic() + timeout
        handle = ""
        for cmd, params, takes in keystrokes(text, delay, chords):
            with chord_hint(cmd):
                if not handle:
                    handle, _ = self._act_on(cmd, {**params, **how}, timeout=timeout, takes=takes)
                else:
                    self._send_once(cmd, {"handle": handle, **params, **how}, deadline, takes)
                    settle(self._session, f"{cmd} on {self._label}")

    def press(self, key: str, *, count: int = 1, timeout: float | None = None,
              mode: str | None = None) -> None:
        """Press a key or chord.

        Args:
            key: Key name or chord, e.g. ``"Ctrl+S"``, ``"Enter"``, ``"Alt+F4"``, or several to
                press one after the other: ``"Ctrl+K, Ctrl+C"``.
            count: How many times to press it.
            timeout: Seconds to wait for the object to become actionable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        self._act(Cmd.KEY, {"key": _args.text(key, "a key is given by its name"),
                            "count": _args.count(count), **_args.mode(mode)}, timeout=timeout)

    def clear(self, *, timeout: float | None = None) -> None:
        """Clear the object's text.

        Args:
            timeout: Seconds to wait for the object to become editable.
        """
        self.fill("", timeout=timeout)

    def set_checked(self, checked: bool = True, *, timeout: float | None = None,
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
            TypeError: ``checked`` is neither True nor False.
            UnsupportedOperationError: The object has no such state; ``click()`` it instead.
            LiberaQtTimeoutError: The click left the state as it was. A radio button that is on,
                for one, goes off only when another in its group is checked.
        """
        _args.flag(checked, "set_checked() takes True or False")
        info = self._info(reveal=True, timeout=timeout)
        state = check_state(info)
        if state is None:
            raise UnsupportedOperationError(
                f"{self._label} cannot be checked or unchecked: it has no such state",
                hint="Use click() for something that only reacts to being clicked.")
        wanted = "checked" if checked else "unchecked"
        params = {"button": "left", "modifiers": [], "count": 1,
                  **_args.position(info.get("check_point")), **_args.mode(mode)}

        # The object that was clicked first, rather than the selector again: one that reads the
        # state itself, such as QCheckBox[checked=false], finds another object by then.
        target: Locator = self
        for click in ("first", "second"):
            if state == wanted:
                return
            clicked, _ = target._act_on(Cmd.CLICK, params, timeout=timeout)
            target = _HandleLocator(self._session, self._selector, clicked, self._label)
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
            LiberaQtTimeoutError: The state stayed as it was, or came to another one than
                ``wanted`` with the last click.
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
                     description=f"{self._label} {wanted}")

    def check(self, *, timeout: float | None = None, mode: str | None = None) -> None:
        """Ensure the object is checked; what counts and what fails is in ``set_checked()``.

        Args:
            timeout: Seconds to wait for the object to become clickable, and to be checked then.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        self.set_checked(True, timeout=timeout, mode=mode)

    def uncheck(self, *, timeout: float | None = None, mode: str | None = None) -> None:
        """Ensure the object is unchecked; what counts and what fails is in ``set_checked()``.

        Args:
            timeout: Seconds to wait for the object to become clickable, and to be unchecked then.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        self.set_checked(False, timeout=timeout, mode=mode)

    def select_option(self, text: str | None = None, *, index: int | None = None,
                      timeout: float | None = None, mode: str | None = None) -> None:
        """Choose an entry in a combo box or list, the way a user does.

        On the native path a combo box is clicked open and the entry is clicked in its popup, so
        everything the application hangs off that -- ``activated``, popup delegates, per-entry
        side effects -- happens as it would for a user. ``mode="synthetic"`` sets the current
        index directly instead.

        Args:
            text: Entry label to select, exactly as it reads.
            index: Zero-based entry position, instead of ``text``: for one of several entries
                that read the same, say.
            timeout: Seconds to wait for the object to become actionable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.

        Raises:
            InvalidArgumentError: Neither ``text`` nor ``index`` was given, or both.
            LiberaQtTimeoutError: There is no such entry, or several read ``text``. The cause says
                which there are.
        """
        _args.exactly_one("select_option()", text=text, index=index)
        self._act(Cmd.SELECT_ITEM, {**_named(text), **_placed("row", index), **_args.mode(mode)},
                  timeout=timeout)

    def select_item(self, text: str | None = None, *, row: int | None = None,
                    column: int | str | None = None, timeout: float | None = None,
                    mode: str | None = None) -> None:
        """Select a cell or row in an item view by clicking it.

        On the native path the item is scrolled into view and clicked, so the selection that
        results is whatever the view's own policy makes of a click -- rows, cells, toggling --
        exactly as for a user. ``mode="synthetic"`` sets the current index and selection
        directly instead.

        Args:
            text: Text of the item, exactly as it reads.
            row: Zero-based row index, instead of ``text``.
            column: Which cell of the row to click: the column's zero-based index, or its header
                text. Defaults to the one that has the text, or the first.
            timeout: Seconds to wait for the object to become actionable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.

        Raises:
            InvalidArgumentError: Neither ``text`` nor ``row`` was given, or both.
            LiberaQtTimeoutError: There is no such item, or several read ``text``. For one of
                them, use ``view.item(text).nth(i).click()``.
        """
        _args.exactly_one("select_item()", text=text, row=row)
        self._act(Cmd.SELECT_ITEM, {**_named(text), **_placed("row", row), **_column(column),
                                    **_args.mode(mode)}, timeout=timeout)

    def select_tab(self, text: str | None = None, *, index: int | None = None,
                   timeout: float | None = None, mode: str | None = None) -> None:
        """Switch a tab widget to one of its tabs by clicking the tab.

        Works on either the ``QTabWidget`` or its ``QTabBar``, since which one a selector lands on
        is an implementation detail of the application. On the native path the tab's rectangle on
        the bar is clicked; a tab the bar has scrolled out of reach is refused rather than switched
        behind the user's back -- ``mode="synthetic"`` reaches it anyway.

        Args:
            text: Tab caption to switch to, as the user sees it: without the ``&`` that marks its
                shortcut.
            index: Zero-based tab position, instead of ``text``: for one of several tabs that read
                the same, say.
            timeout: Seconds to wait for the object to become actionable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.

        Raises:
            InvalidArgumentError: Neither ``text`` nor ``index`` was given, or both.
            LiberaQtTimeoutError: There is no such tab, or several read ``text``. The cause says
                which there are.

        Example:
            ::

                win.locator("QTabWidget").select_tab("Services")
        """
        _args.exactly_one("select_tab()", text=text, index=index)
        self._act(Cmd.TAB_SELECT, {**_named(text), **_placed("index", index), **_args.mode(mode)},
                  timeout=timeout)

    def context_menu(self, path: str, *, position: tuple[float, float] | None = None,
                     timeout: float | None = None) -> None:
        """Right-click the object and activate an entry in the menu that appears.

        Opens the menu and activates an entry in one move, and every step of it is real user
        input: a right-click opens the menu, a click lands on the entry, and a ``>`` in the path
        walks a submenu the same way. Works on item-view rows and cells too --
        ``tree.row("counter").context_menu("Set As Root")`` right-clicks the row.

        Native-only by nature: a context menu is built inside ``contextMenuEvent``, so there is
        no action to trigger without genuinely opening the menu. A wrong entry name fails
        listing what the menu really offers, which doubles as the way to *discover* an
        unfamiliar application's context menus.

        Args:
            path: Entry caption, with ``>`` between submenu levels, as the captions read on
                screen: without the ``&`` that marks a shortcut. Where several entries of a menu
                read the same, add the place of the one that is meant: ``"Paste [3]"``.
            position: ``(x, y)`` within the object to right-click, instead of its centre -- for a
                canvas that paints its own contents, where what you mean is a point on it.
            timeout: Seconds to wait for the object to become actionable.
        """
        self._act(Cmd.CONTEXT_MENU, {"path": _args.text(path, "a menu path is a text"),
                                     **_args.position(position)}, timeout=timeout)

    def context_menu_entries(self, path: str = "", *, position: tuple[float, float] | None = None,
                             timeout: float | None = None) -> list[str]:
        """Right-click the object, read the menu that appears, and close it without choosing.

        The way to find out what a context menu offers before choosing from it. Every step is real
        input, as for ``context_menu()``: the right-click opens the menu, and a ``path`` clicks down
        into a submenu -- each level checked to be a submenu first, so nothing is ever activated.
        Separators and hidden entries are left out.

        Args:
            path: A submenu to read instead of the menu itself, with ``>`` between levels.
            position: ``(x, y)`` within the object to right-click, instead of its centre.
            timeout: Seconds to wait for the object to become actionable.

        Returns:
            The entries' captions, top to bottom, ``&`` accelerators removed.

        Raises:
            UnsupportedOperationError: An entry on ``path`` is not a submenu.

        Example:
            Choosing only from what is really there::

                if "Download" in row.context_menu_entries():
                    pytest.skip("not installed")
        """
        result = self._act(Cmd.CONTEXT_MENU_ENTRIES,
                           {"path": _args.text(path, "a menu path is a text"),
                            **_args.position(position)}, timeout=timeout)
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

        Works on the ``QTabWidget`` or its ``QTabBar``, like ``select_tab()``, and ``tabs()[i]`` is
        what ``select_tab(index=i)`` switches to.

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

        A link has no widget of its own, so it cannot be a locator; this is how to see what a page
        of rich text offers before following one with ``click_link()``.

        Returns:
            One ``Link`` per link, scrolled out of view or not.

        Raises:
            UnsupportedOperationError: The object is not a rich-text view.
        """
        result = self._session.call(Cmd.LINKS, {"handle": self.resolve()},
                                    selector=self._label)
        return [Link(e["text"], e["href"], bool(e.get("visible"))) for e in result["links"]]

    def click_link(self, text: str | None = None, *, href: str | None = None,
                   timeout: float | None = None, mode: str | None = None) -> None:
        """Follow a hyperlink in a rich-text view by clicking it, as a user would.

        The link is found by its text or its target, scrolled into view if it is not on screen,
        and clicked at the middle of its text. What happens next is the application's business:
        a ``QTextBrowser`` may show the target itself, or hand it to the desktop -- which
        ``Application.expect_opened()`` sees.

        Args:
            text: The link's text as it reads on screen, whitespace collapsed.
            href: The link's target, exactly as the document has it. Give this or ``text``.
            timeout: Seconds to wait for the view, and for the link to appear in it.
            mode: ``"native"`` (the default) or ``"synthetic"``, for the click; see
                ``click()``.

        Raises:
            InvalidArgumentError: Neither ``text`` nor ``href`` was given, or both.
            LiberaQtTimeoutError: No such link appeared in time, and the cause lists the links there
                are. Or several read ``text`` and lead to different places.
            UnsupportedOperationError: The object is not a rich-text view.
        """
        _args.exactly_one("click_link()", text=text, href=href)
        key, wanted = ("text", text) if text is not None else ("href", href)
        _args.text(wanted, f"the {key} of a link is a text")
        timeout = self._session.timeouts.resolve(timeout)

        def find(reveal: int = -1) -> tuple[int, dict[str, Any]]:
            params: dict[str, Any] = {"handle": self._resolve_now()}
            if reveal >= 0:
                params["reveal"] = reveal
            found = self._session.call(Cmd.LINKS, params, selector=self._label)["links"]
            matching = [at for at, link in enumerate(found) if link[key] == wanted]
            if not matching:
                there = ", ".join(repr(link["text"] or link["href"]) for link in found) or "none"
                raise ObjectNotFoundError(f"no link with {key}={wanted!r}; the links are: {there}",
                                          data={"links": found})
            # A page links to one place several times, and then it does not matter which is clicked.
            targets = list(dict.fromkeys(found[at]["href"] for at in matching))
            if len(targets) > 1:
                raise AmbiguousSelectorError(
                    self._label, total=len(matching), hint="Give the href of the one you mean.",
                    message=f"{len(matching)} links read {wanted!r}, and lead to different places: "
                            + ", ".join(map(repr, targets)))
            return matching[0], found[matching[0]]

        index, link = retry(find, timeout=timeout, description=f"a link with {key}={wanted!r}")
        if not link.get("visible"):
            _, link = find(reveal=index)
        self.click(position=(link["x"], link["y"]), timeout=timeout, mode=mode)

    def spin(self, steps: int, *, timeout: float | None = None, mode: str | None = None) -> None:
        """Step a spin box by clicking its arrow buttons.

        Positive steps click the up arrow that many times, negative steps the down arrow. The
        arrows are located through the widget's style, so the clicks land wherever this
        application actually draws them. Each click is a separate action, as a user's would be,
        so per-step signals all fire.

        Args:
            steps: How far to step; the sign picks the arrow.
            timeout: Seconds to wait for the spin box to become actionable, for each step.
            mode: ``"native"`` or ``"synthetic"`` for this call only.

        Raises:
            LiberaQtTimeoutError: An arrow cannot be clicked: the box is at its limit there or
                read-only, or it shows no arrows, as a date field with a calendar does, which
                ``press("Up")`` steps. The steps before that one were done.
        """
        steps = _args.whole(steps, "spin() takes a whole number of steps")
        params = {"part": "spin_up" if steps > 0 else "spin_down", **_args.mode(mode)}
        for _ in range(abs(steps)):
            self._act(Cmd.CLICK, params, timeout=timeout)

    def scroll_into_view(self, *, timeout: float | None = None) -> None:
        """Scroll until the object shows: a widget in its scroll area, a row or a cell in its view.

        Programmatic by design, like ``fill()`` — and its actionability probe runs with synthetic
        semantics for the same reason: the whole point is a target that is *not* currently
        reachable, so demanding reachability first would refuse exactly the widgets this exists to
        rescue.

        A widget needs this before it can be clicked. A row or a cell does not, since every action
        on one scrolls to it; scrolling to one in a closed branch opens the branch.

        **It can do nothing and say nothing.** Only a ``QScrollArea`` ancestor is scrolled. An
        ancestor that is some other ``QAbstractScrollArea`` is refused with a message naming
        ``wheel()`` as the alternative, but a widget with no scrolling ancestor at all simply
        returns having scrolled nothing. So do not read a successful call as evidence that it is now
        on screen.

        Args:
            timeout: Seconds to wait for the object to resolve.

        Raises:
            UnsupportedOperationError: The only scrolling ancestor is a ``QAbstractScrollArea``
                that is not a ``QScrollArea``.
            LiberaQtTimeoutError: The row or cell has no place in its view, because its row or its
                column is hidden.
        """
        self._act(Cmd.INVOKE,
                  {"method": "__scroll_into_view", "args": [], "mode": "synthetic"},
                  timeout=timeout)

    def wheel(self, *, dx: int = 0, dy: int = 0, timeout: float | None = None,
              mode: str | None = None) -> None:
        """Scroll over the object with the mouse wheel.

        Args:
            dx: Horizontal scroll in wheel steps.
            dy: Vertical scroll in wheel steps. Positive scrolls down.
            timeout: Seconds to wait for the object to become actionable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        self._act(Cmd.WHEEL, {"dx": _args.whole(dx, "dx is a whole number of steps"),
                              "dy": _args.whole(dy, "dy is a whole number of steps"),
                              **_args.mode(mode)}, timeout=timeout)

    def drag_to(self, target: Locator, *, steps: int = 10, timeout: float | None = None,
                mode: str | None = None) -> None:
        """Drag this object onto another.

        That may be a slider's handle, or something to drop, such as a row in another list. A key
        held with ``Keyboard.down()`` counts, so with Ctrl a row is copied where a user could copy
        it. Whether the target takes what is dropped is up to the application, so assert on what the
        drop did.

        In native mode a target that nothing can be dropped on is refused: one that is hidden,
        covered, scrolled away or behind a modal dialog.

        From one row of a view to another, both are scrolled into view first. Two that are too
        far apart to be in view together are refused, since the view would have to scroll halfway
        through the drag.

        Args:
            target: Where to drop. Resolved before the drag begins.
            steps: Intermediate move events. More steps look more human, which matters for
                widgets that only start a drag after a movement threshold, or on a second move.
            timeout: Seconds to wait for the target to be there, and then for this object to
                become actionable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        if not isinstance(target, Locator):
            raise TypeError(f"drag_to() takes the locator of what to drop on, not {target!r}")
        how = {"steps": _args.whole(steps, "steps is a whole number"), **_args.mode(mode)}
        self._act(Cmd.DRAG, {"to_handle": target.resolve(timeout=timeout), **how}, timeout=timeout)

    def highlight(self, *, duration: float = 1.0, color: str = "#ff3b30",
                  width: int = 3, timeout: float | None = None) -> None:
        """Draw a coloured box over the object for a moment, to see which one it is.

        A debugging aid, not an action: nothing about the application changes, except that a row or
        cell is scrolled into view. Use it when a selector resolves but you are not sure it found
        what you meant -- the alternative is ``screenshot()`` and reading coordinates.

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
            LiberaQtTimeoutError: The object was not found or never came into sight, wrapping the
                real reason: a ``NotActionableError`` says why there is nothing to mark.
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

    def screenshot(self, path: str | os.PathLike[str] | None = None) -> bytes:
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

    def inspect(self, *, depth: int = -1, include_internal: bool = False) -> Inspection:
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
            An ``Inspection``: a list of one ``Suggestion`` per object, in tree order, which prints
            as the table and its summary.

        Raises:
            LiberaQtTimeoutError: This locator did not resolve to one object. The chained cause
                carries the real reason, as for ``resolve()``.
        """
        from .suggest import inspect_tree
        return inspect_tree(self._session, self.resolve(), depth=depth,
                            include_internal=include_internal)

    # ------------------------------------------------------------------ state

    def _info(self, reveal: bool = False, timeout: float | None = None) -> dict[str, Any]:
        """What the agent says about the object.

        Args:
            reveal: Whether to scroll a row or a cell into view first, for a place in the view.
                Only looking must not: it opens the branch that the row is in.
            timeout: Seconds to wait for the object. Defaults to the session timeout.

        Returns:
            The reply to ``object.info``.
        """
        return self._session.call(Cmd.OBJ_INFO,
                                  {"handle": self.resolve(timeout=timeout), "reveal": reveal},
                                  selector=self._label)

    @property
    def text(self) -> str:
        """What the object reads on screen: a field's contents, a button's label, a caption.

        A field's is exactly what is in it, and empty when nothing is: the hint that shows in an
        empty field is its ``placeholderText``, as in ``loc["placeholderText"]``. A caption is
        without the ``&`` that marks its shortcut, and a rich text is without its markup.
        """
        return self._info().get("text", "")

    @property
    def value(self) -> Any:
        """Value of a value-bearing widget such as a slider or spin box."""
        return decode_value(self._info().get("value"))

    @property
    def is_visible(self) -> bool:
        """Whether the object shows, now that it is there: it is waited for, and its showing is not.

        One behind another tab does not show, and neither does one in a pane that is closed to
        nothing, a row that its view hides, a row in a closed branch, or a cell in a hidden
        column. One that is only scrolled out of view, or lies behind another window, does.
        ``loc["visible"]`` is Qt's own property, which says less: it is true behind another tab.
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
        ``is_partially_checked`` is for that.
        """
        return check_state(self._info()) == "checked"

    @property
    def is_partially_checked(self) -> bool:
        """Whether a box shows the dash of a third state: neither checked nor unchecked."""
        return check_state(self._info()) == "partially checked"

    @property
    def geometry(self) -> tuple[int, ...]:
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
            The decoded value. Types JSON cannot express come back as tagged objects; see
            ``docs/PROTOCOL.md`` section 3.

        Raises:
            UnsupportedOperationError: The object has no such property. The message has those with
                nearly that name. A dynamic one is there only once it has been set, which
                ``expect(locator).to_have_property(...)`` waits for.
        """
        known, value, _ = self._property(name)
        if not known:
            raise UnsupportedOperationError(f"{self._label} has {self._lacks(name)}")
        return value

    def _property(self, name: str) -> tuple[bool, Any, bool]:
        """Whether the object has a property, its value, and whether that is a password.

        Args:
            name: Property name.

        Returns:
            All three. An agent too old to say whether there is one is taken to mean that there is.
        """
        _args.text(name, "a property is named by a text")
        found = self._session.call(Cmd.GET_PROPERTY, {"handle": self.resolve(), "name": name},
                                   selector=self._label)
        return (found.get("exists", True), decode_value(found.get("value")),
                bool(found.get("secret")))

    def _lacks(self, name: str) -> str:
        """Say that the object has no property of this name, and which names come close."""
        close = difflib.get_close_matches(name, [entry["name"] for entry in self.properties()])
        return f"no property {name!r}" + (f"; close to that: {', '.join(map(repr, close))}"
                                          if close else "")

    def __setitem__(self, name: str, value: Any) -> None:
        """Write any writable ``Q_PROPERTY`` by name.

        The value is coerced to the property's declared type, so ``[x, y]`` reaches a ``QPoint``
        property and ``[w, h]`` a ``QSize`` one.

        Args:
            name: Property name.
            value: Value to write.

        Raises:
            UnsupportedOperationError: No such property, or it is read-only, or it cannot take
                such a value.
        """
        _args.text(name, "a property is named by a text")
        self._session.call(Cmd.SET_PROPERTY,
                           {"handle": self.resolve(), "name": name, "value": value},
                           selector=self._label)

    def properties(self, *, declared_only: bool = False) -> list[dict[str, Any]]:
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

    def call_native(self, module: str, symbol: str, argument: str, *,
                    signature: str = "cstr(bool*,cstr)") -> tuple[bool, str]:
        """Call an exported C++ method on this object, by symbol. The last resort.

        Plain public methods are invisible to the meta-object system, so a library can expose its
        whole API and none of it be reachable through ``invoke()``. This calls one anyway, by
        resolving the exported symbol in a module the application has already loaded.

        **This is sharp.** The agent runs inside the application under test, so a wrong signature
        is an access violation rather than an exception. Two things blunt it: only an
        already-loaded module is used, never one the agent loads itself; and on MSVC the call is
        made behind a structured-exception guard, so a fault comes back as an error instead of
        taking the application down. Neither makes a wrong signature *correct* -- check with a
        selector that the object really is an instance of the declaring class first, remembering
        that type matching walks the inheritance chain.

        Prefer ``invoke()`` whenever the method is a slot or ``Q_INVOKABLE``. Reach for this only
        when ``methods()`` has shown that it is not.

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

    def accessible(self, *, depth: int = -1) -> dict[str, Any]:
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

    def methods(self, *, declared_only: bool = False,
                callable_only: bool = False) -> list[dict[str, Any]]:
        """Everything the meta-object knows how to call on this object.

        The companion to ``properties()``. Between them they are the entire surface a QObject offers
        when you do not have its headers, which is the situation for every third-party widget -- and
        the only way in at all for one that paints its own contents, where nothing is reachable
        through the object tree.

        Each entry carries ``name``, ``signature``, ``kind`` (``slot``, ``signal``, ``method``
        for a ``Q_INVOKABLE``, or ``constructor``), ``callable``, ``return_type``,
        ``parameters`` and ``declared_in``.

        Signals are listed but never ``callable``: emitting one fakes an event the application
        never had, which makes a test lie rather than drive anything.

        Args:
            declared_only: Keep only what this object's own class introduced, dropping the
                hundred-odd it inherits from QWidget and QObject.
            callable_only: Keep only what ``invoke()`` can actually call.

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
        params: dict[str, Any] = {"handle": self.resolve(), "method": method, "args": list(args)}
        if queued:
            params["queued"] = True
        return decode_value(
            self._session.call(Cmd.INVOKE, params, selector=self._label).get("value")
        )

    def wait_for_signal(self, signal: str, *, timeout: float | None = None) -> None:
        """Block until the object emits a signal.

        For work that finishes on its own schedule, where waiting for the UI to go idle is not a
        precise enough answer.

        Only a signal that is emitted while this waits counts. What an action does at once is over
        when the action returns, so its signals have been emitted by then, and this would wait for
        the next: assert on what the action did instead.

        Args:
            signal: Signal name, e.g. ``"finished"``.
            timeout: Seconds to wait. Defaults to the session timeout.

        Raises:
            LiberaQtTimeoutError: The signal did not arrive in time.
            UnsupportedOperationError: The object has no such signal. The message lists those it
                has.
        """
        timeout = self._session.timeouts.resolve(timeout)
        self._session.call(Cmd.WAIT_SIGNAL,
                           {"handle": self.resolve(timeout=timeout), "signal": signal,
                            "timeout_ms": int(timeout * 1000)},
                           timeout=timeout + 1)

    # ------------------------------------------------------------------ item views

    def to_records(self, *, max_rows: int | None = None) -> list[dict[str, Any]]:
        """Read a model-backed view's contents as one dict per row.

        The keys are the columns' names, as ``headers()`` gives them and in that order.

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

        ``cell()`` and ``click_header()`` take them, and they are the keys of ``to_records()``.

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

        The only direction the selector language cannot express: everything else searches downwards.
        Note that a parent is often not the widget you would point at on screen -- Qt puts layouts,
        viewports and internal containers in between -- so ``ancestor()`` is usually the one you
        want.

        Unlike ``locator()`` this resolves immediately, because there is nothing to defer: the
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
        return _HandleLocator(self._session, self._selector, result["handle"],
                              f"parent of {self._label}")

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
        return _HandleLocator(self._session, self._selector, result["handle"],
                              f"{want} around {self._label}")

    def row(self, has_text: str | None = None, *, index: int | None = None) -> Locator:
        """Locate a row in an item view.

        Like every locator, what this returns looks for its row each time it is used, and an action
        waits until there is one. It is strict too: when several rows contain the text, an action
        fails and says which they are. Choose one with ``first``, ``last`` or ``nth()``, or name it
        exactly with ``item()``. ``all()`` and ``count`` are for however many there are.

        The row is all of its columns, so ``geometry``, ``screenshot()`` and ``highlight()`` cover
        every one that shows. ``text`` is one cell's, and that is where a click lands: the cell that
        contains ``has_text``, or the first one. For another cell of the row, use ``cell()``, as in
        ``view.row("Volume").cell("Value")``.

        Looking a row up leaves the view as it is. An action on the row scrolls to it first.

        Args:
            has_text: What a cell of the row contains.
            index: Zero-based row index, instead of ``has_text``: whichever row is there each time
                it is used.

        Returns:
            A locator for the row.

        Raises:
            InvalidArgumentError: Neither ``has_text`` nor ``index`` was given, or both.
            TypeError: ``has_text`` is not a text. The place of a row is given as ``index=``.
        """
        _args.exactly_one("row()", has_text=has_text, index=index)
        if has_text is None:
            return _ItemLocator(self, _placed("row", index), f"row {index}")
        # "has_text" means containing, matching filter(has_text=...) and the docstring above.
        # select_item() deliberately stays exact: choosing "Widget" should not select "Widgets".
        contained = _args.part(has_text, "row() takes a text that the row contains, or index=")
        return _ItemLocator(self, {"text": contained, "match": "contains"},
                            f"row containing {contained!r}")

    def item(self, text: str) -> Locator:
        """Locate an item by its exact text, at any depth.

        The exact-match counterpart to ``row()``, whose ``has_text`` means *containing*. Reach for
        this whenever one label is a substring of another: in a Libero design flow, both
        "Synthesize" and "Verify Pre-Synthesized Design" contain "Synthesize". When several items
        read the same, it is as strict as ``row()``.

        The rows that the view has open are searched first, top to bottom, and then its closed
        branches, so a node the view has never expanded is still found. Branches the model has not
        loaded are loaded for that, but not without end: a file tree has a whole disk beneath it.
        When the search gives up, the error says so; look for the parent first then, and in that:
        ``view.item("src").item("main.cpp")``.

        What it finds is a whole row, as for ``row()``.

        Args:
            text: The item's text, matched exactly.

        Returns:
            A locator for the item.
        """
        _args.text(text, "item() takes the text of the item")
        return _ItemLocator(self, {"text": text}, f"item {text!r}")

    def cell(self, row: int | str | None = None, column: int | str | None = None) -> Locator:
        """Locate a single cell in an item view, or in one row of it.

        In a view, give the row and the column. It is whichever cell is at that position each time
        it is used, so sorting the view changes what it reads.

        In a row, give the column alone: ``view.row("Volume").cell("Value")``. That is a cell of
        that very row. Given a row as well, it is a cell of one of the rows beneath it.

        Args:
            row: Zero-based row index. Left out, along with its place, for a cell of a row.
            column: Zero-based column index, or the column's header text.

        Returns:
            A locator for the cell. An action on it waits for the row and the column, and when
            there is no such column, its error lists those there are.

        Raises:
            InvalidArgumentError: No column was given, or a position below 0.
            TypeError: The row was given as a text. A cell of the row that contains it is
                ``view.row("Volume").cell("Value")``.
        """
        if column is None:
            row, column = None, row
        if column is None:
            raise InvalidArgumentError("cell() takes a column, and in a view a row before it")
        if isinstance(row, str):
            raise TypeError(f"cell() takes the row by its index, not {row!r}; for the row that "
                            f"contains this text, use view.row({row!r}).cell({column!r})")
        return _ItemLocator(self, {**_placed("row", row), **_column(column)},
                            f"cell {column!r}" if row is None else f"cell ({row}, {column!r})")

    def click_header(self, column: int | str, *, button: str = "left",
                     modifiers: str | Iterable[str] | None = None, timeout: float | None = None,
                     mode: str | None = None) -> None:
        """Click the header of a column, which in many views sorts them by that column.

        The view is scrolled sideways to the column first, if it has to be.

        Args:
            column: The column's header text, or its zero-based index.
            button: ``"left"``, ``"right"`` or ``"middle"``.
            modifiers: Held modifiers, e.g. ``["Ctrl", "Shift"]`` or ``"Ctrl+Shift"``.
            timeout: Seconds to wait for the header to become clickable.
            mode: ``"native"`` or ``"synthetic"`` for this call only.

        Raises:
            LiberaQtTimeoutError: There is no such column, or its header does not show, wrapping
                the real reason.
            UnsupportedOperationError: The object has no column headers: it is not a table or a
                tree.

        Example:
            Sorting by a column, the largest first::

                files.click_header("Size")
                files.click_header("Size")
        """
        button, modifiers = _args.button(button), _args.modifiers(modifiers)
        where = _column(column)
        label = f"header of column {column!r} in {self._label}"
        timeout = self._session.timeouts.resolve(timeout)

        def find() -> dict[str, Any]:
            return self._session.call(Cmd.HEADER_RECT, {"handle": self._resolve_now(), **where})

        found = retry(find, timeout=timeout, description=f"the {label}")
        x, y, width, height = found["rect"]
        _HandleLocator(self._session, self._selector, found["handle"], label).click(
            button=button, modifiers=modifiers, position=(x + width // 2, y + height // 2),
            timeout=timeout, mode=mode)

    def __repr__(self) -> str:
        return f"<Locator {self._label}>"


def _named(text: str | None) -> dict[str, str]:
    """The parameter that names an entry by what it reads, or none."""
    return {} if text is None else {"text": _args.text(text, "an entry is named by its text")}


def _placed(name: str, index: int | None) -> dict[str, int]:
    """The parameter that names something by its place, or none."""
    if index is None:
        return {}
    place = _args.whole(index, "a place is a whole number")
    if place < 0:
        raise InvalidArgumentError(f"places are counted from 0, so there is no {name} {place}")
    return {name: place}


def _column(column: int | str | None) -> dict[str, Any]:
    """The parameter that names a column by its header or its place, or none."""
    return {"column": column} if isinstance(column, str) else _placed("column", column)


class _ItemLocator(Locator):
    """A row or a cell of an item view, looked for each time it is used.

    It is no object, so its handle is one of its own kind: the agent's name for what was asked for.

    Args:
        view: The view that it is in, or the row.
        params: What names it, as ``widget.item_rect`` takes it.
        what: What messages call it.
        index: Which one of several that read the same, when one was chosen.
    """

    def __init__(self, view: Locator, params: dict[str, Any], what: str, index: int | None = None):
        super().__init__(view._session, view._selector, index=index)
        self._view = view
        self._params = params
        self._what = what

    @property
    def _is_narrowed(self) -> bool:
        """Always: what is searched for beneath a row is searched for in that row."""
        return True

    @property
    def _label(self) -> str:
        picked = "" if self._index is None else f":nth({self._index})"
        return f"{self._what}{picked} in {self._view._label}"

    def _ask(self, **how: Any) -> dict[str, Any]:
        """Look for it, which leaves the view as it is.

        Args:
            **how: Further parameters, for one of several or for all of them.

        Returns:
            The reply to ``widget.item_rect``.
        """
        view = self._view._resolve_now()
        try:
            return self._session.call(
                Cmd.ITEM_RECT, {"handle": view, "reveal": False, **self._params, **how})
        except AmbiguousSelectorError as exc:
            other = ("name it exactly with item()" if "match" in self._params
                     else "look for it beneath its parent, as in view.item(...).item(...)")
            raise AmbiguousSelectorError(
                self._label, message=str(exc), data=exc.data,
                hint=f"Choose one with .first, .last or .nth(i), or {other}.") from None

    def _ask_picked(self) -> dict[str, Any]:
        return self._ask(**({} if self._index is None else {"nth": self._index}))

    def _resolve_now(self) -> str:
        return self._ask_picked()["handle"]

    def filter(self, *, has: SelectorLike = None, has_text: str | None = None,
               has_not: SelectorLike = None) -> Locator:
        """Not for a row: ``Locator.row()`` and ``Locator.item()`` say which one is meant.

        Args:
            has: Not used.
            has_text: Not used.
            has_not: Not used.

        Raises:
            TypeError: Always.
        """
        raise TypeError(f"filter() narrows a search for objects, and {self!r} is a row or a cell; "
                        "choose among several with .first, .last or .nth(i)")

    def nth(self, index: int) -> Locator:
        """Choose one of several rows that read the same, in the order the view has them.

        Args:
            index: Zero-based position. Negative indexes count from the end.

        Returns:
            A locator for that row; this one itself when it is only one already.

        Raises:
            IndexError: It is only one already, and ``index`` is not 0 or -1.
        """
        _args.whole(index, "nth() takes a whole number")
        if self._index is not None or "text" not in self._params:
            return self._only(index)
        return _ItemLocator(self._view, self._params, self._what, index)

    def all(self) -> list[Locator]:
        """Look now, and return one locator for each row that there is.

        Each goes on being the row that was found, wherever sorting or filtering the view moves
        it, for as long as it reads what it was found by.

        Returns:
            One locator per row, in the view's order. Empty when there is none.
        """
        try:
            found = self._ask(all=True)["items"] if self._index is None else [self._ask_picked()]
        except ObjectNotFoundError:
            return []
        kind = "cell ({row}, {column})" if "column" in self._params else "row {row}"
        return [_HandleLocator(self._session, self._selector, entry["handle"],
                               f"{kind.format(**entry)} ({entry['text']!r}) in {self._view._label}")
                for entry in found]

    @property
    def count(self) -> int:
        """How many rows there are of this kind now. Zero, too, when the view is not there."""
        try:
            total = self._ask(all=True, limit=0)["total"]
        except ObjectNotFoundError:
            return 0
        return len(_picked(range(total), self._index))

    @property
    def exists(self) -> bool:
        """Whether there is such a row now, in a view that is there. Does not wait."""
        try:
            self._ask(nth=self._index or 0)
        except (ObjectNotFoundError, StaleObjectError):
            return False
        return True


class _HandleLocator(Locator):
    """A locator already bound to a resolved handle, such as an element of .all().

    Deliberately does not search again: it will raise ``StaleObjectError`` if the object goes
    away, which is the honest behaviour for a snapshot. The handle of a row or a cell says which
    one was asked for, and the agent works out where that is each time it is used.

    Args:
        session: The wire session used for every command.
        selector: The selector this handle came from, kept for error messages.
        handle: The already-resolved agent handle.
        label: What messages call it. Defaults to the selector.
    """

    def __init__(self, session: Session, selector: sel.Selector, handle: str,
                 label: str | None = None):
        super().__init__(session, selector)
        self._handle = handle
        self._called = label

    @property
    def _label(self) -> str:
        return self._called or str(self._selector)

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

    def resolve(self, *, timeout: float | None = None) -> str:
        """Return the bound handle without searching.

        Args:
            timeout: Accepted for signature compatibility, and unused.

        Returns:
            The handle this locator was built with.
        """
        return self._handle

    def __repr__(self) -> str:
        return f"<Locator {self._label}, handle {self._handle}>"



