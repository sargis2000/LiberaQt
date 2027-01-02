# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""Retrying assertions.

``expect(locator).to_be_visible()`` polls until the condition holds or the timeout expires, so
tests do not need explicit sleeps. Failure messages carry the actual value and the selector.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Self, cast, overload

from . import _args
from .errors import (
    LiberaQtError,
    ObjectNotFoundError,
    StaleObjectError,
    UnsupportedOperationError,
)
from .protocol import POLL_INTERVAL, check_state, decode_value

if TYPE_CHECKING:
    from .locator import Locator
    from .window import MenuAction, Window


def _collapsed(text: str) -> str:
    """A text with every run of white space as one space, and none at its ends."""
    return " ".join(text.split())


class _Withheld:
    """Stands in a message for what a password field holds: test reports are shown around."""

    def __repr__(self) -> str:
        return "<the text of a password field, not shown>"


_WITHHELD = _Withheld()


def _root_cause(exc: BaseException) -> BaseException:
    """The original failure behind a chain of re-raises.

    ``retry`` re-raises a retryable error as ``TimeoutError`` with the real one on ``__cause__``.
    The wrapper's name says only that time ran out; the root says what was actually wrong.

    Args:
        exc: The exception caught.

    Returns:
        The deepest ``__cause__`` in the chain, or ``exc`` itself.
    """
    seen = {id(exc)}
    while exc.__cause__ is not None and id(exc.__cause__) not in seen:
        exc = exc.__cause__
        seen.add(id(exc))
    return exc


def _lacking(what: str) -> UnsupportedOperationError:
    """The error for an object that has nothing of the kind an assertion is about.

    Args:
        what: What it lacks, as a sentence about "it".

    Returns:
        An error that is retried, unlike the rest of its kind: a model may still be filling a row
        in, and a dynamic property appears when the application first sets it.
    """
    error = UnsupportedOperationError(what)
    error.retryable = True
    return error


class LocatorAssertions:
    """Assertions about an object, each retried until it holds or the timeout expires.

    Every assertion re-reads the value on each attempt, so an application that updates a label
    asynchronously needs no sleep in the test. Failures raise ``AssertionError`` so pytest
    reports them as assertion failures rather than driver errors.

    What cannot be read passes no assertion, negated or not. When the object is not there, when
    the selector matches several, or when it has no such state at all, ``not_.to_have_text(...)``
    fails just as ``to_have_text(...)`` does, and the message says why. The assertions about its
    being there are the exception, since for them that is an answer: an object that is not there
    is hidden, and does not exist. A crashed application fails every assertion at once.

    Args:
        locator: The locator to assert about.
        timeout: Seconds to keep retrying. Defaults to the session timeout.
        negated: Whether the sense of every assertion is inverted.
    """

    def __init__(self, locator: Locator, timeout: float | None = None,
                 negated: bool = False):
        self._loc = locator
        self._timeout = timeout
        self._negated = negated

    @property
    def not_(self) -> Self:
        """Invert the next assertion, as in ``expect(label).not_.to_have_text("Loading")``.

        It waits for the condition to stop holding, and passes as soon as it does not hold. The
        object still has to be there to be read. For one that should not be there, assert that:
        ``not_.to_exist()``, or ``to_be_hidden()`` for one that may also be there and not show.
        """
        return type(self)(self._loc, self._timeout, not self._negated)

    # -- engine ---------------------------------------------------------------
    def _check(self, description: str, probe: Callable[[], tuple[bool, Any]], expected: Any = None,
               timeout: float | None = None, absent: bool | None = None) -> None:
        """Poll ``probe`` until it agrees with the expected sense, then raise if it never does.

        A value that could not be read settles nothing in either sense, so it is asked for again,
        since an object that does not exist yet is the normal case this whole class exists for.
        It used to count as "does not hold", which made every negated assertion pass at once on a
        misspelt selector, an ambiguous one, and an application that had crashed.

        Args:
            description: Phrase completing "expected <locator> ...", used in the message.
            probe: Callable returning ``(holds, actual)``, with ``_WITHHELD`` for an actual value
                that is not to be shown, nor the expected one then.
            expected: Expected value, shown in the failure message when given.
            timeout: Seconds to keep retrying. Falls back to this instance's, then the session's.
            absent: Whether the condition holds of an object that is not there. ``None`` when its
                absence says nothing about it.

        Raises:
            AssertionError: The condition never held, with the last actual value and the timeout.
        """
        timeouts = self._loc._session.timeouts
        if timeout is None:
            timeout = timeouts.resolve(self._timeout)
        deadline = time.monotonic() + timeout
        while True:
            unread: BaseException | None = None
            try:
                holds, actual = self._look(probe)
            except LiberaQtError as exc:
                unread = _root_cause(exc) if exc.retryable else exc
                holds, actual = None, f"<{type(unread).__name__}>"
                if isinstance(unread, (ObjectNotFoundError, StaleObjectError)):
                    holds = absent
                final = not exc.retryable       # a dead application does not come back
            else:
                final = False
            if holds is not None and bool(holds) is not self._negated:
                return
            if final or time.monotonic() >= deadline:
                break
            time.sleep(POLL_INTERVAL)

        # The agent's own diagnostic -- near misses, the ambiguity list with geometries -- is the
        # most useful thing in a red run, and a type name alone threw it away.
        lines = [f"expected {self._loc!r} {'not ' if self._negated else ''}{description}"]
        if expected is not None:
            lines.append(f"  expected: {actual if actual is _WITHHELD else expected!r}")
        lines.append(f"  actual:   {actual!r}")
        if unread is not None:
            lines.append(f"  cause:    {unread}")
        if self._negated and holds is None and isinstance(unread, ObjectNotFoundError):
            lines.append("  hint:     nothing can be read from an object that is not there; if it "
                         "should not be, assert not_.to_exist()")
        lines.append(f"  timeout:  {timeout:.1f}s")
        raise AssertionError("\n".join(lines)) from unread

    def _look(self, probe: Callable[[], tuple[bool, Any]]) -> tuple[bool, Any]:
        # The loop that asks owns the waiting. Without this the probe's own resolve() would retry
        # for the *session* timeout on every poll, so a single poll outlasts the deadline that
        # the call was given -- `timeout=` would be printed but not honoured.
        with self._loc._session.timeouts.override(0):
            return probe()

    def _state(self, key: str, lacking: str) -> Any:
        """One thing the agent says about the object, read once.

        Args:
            key: The entry of ``object.info``.
            lacking: What to say when the object has no such thing.

        Returns:
            The entry.

        Raises:
            UnsupportedOperationError: The object has no such thing.
        """
        state = self._loc._info().get(key)
        if state is None:
            raise _lacking(lacking)
        return state

    # -- assertions -----------------------------------------------------------
    def to_be_visible(self, *, timeout: float | None = None) -> None:
        """Assert the object shows.

        ``Locator.is_visible`` has what that means: one behind another tab does not show, and one
        that is only scrolled out of view does.

        Args:
            timeout: Seconds to keep retrying.
        """
        def probe():
            visible = self._visible()
            return visible, visible
        self._check("to be visible", probe, timeout=timeout, absent=False)

    def to_be_hidden(self, *, timeout: float | None = None) -> None:
        """Assert the object does not show, or is not there at all.

        Args:
            timeout: Seconds to keep retrying.
        """
        def probe():
            visible = self._visible()
            return not visible, visible
        self._check("to be hidden", probe, timeout=timeout, absent=True)

    def _visible(self) -> bool:
        return self._state("visible", "it is neither visible nor hidden: it is not something that "
                                      "shows, such as a widget")

    def to_be_enabled(self, *, timeout: float | None = None) -> None:
        """Assert the object accepts input.

        Args:
            timeout: Seconds to keep retrying.
        """
        def probe():
            enabled = self._enabled()
            return enabled, enabled
        self._check("to be enabled", probe, timeout=timeout)

    def to_be_disabled(self, *, timeout: float | None = None) -> None:
        """Assert the object rejects input.

        Args:
            timeout: Seconds to keep retrying.
        """
        def probe():
            enabled = self._enabled()
            return not enabled, enabled
        self._check("to be disabled", probe, timeout=timeout)

    def _enabled(self) -> bool:
        return self._state("enabled", "it is neither enabled nor disabled: it takes no input")

    def to_be_checked(self, checked: bool = True, *, timeout: float | None = None) -> None:
        """Assert that something that can be ticked is ticked, or with ``False`` that it is not.

        A box with three states that shows the dash of the third is neither, so it passes neither
        ``to_be_checked()`` nor ``to_be_checked(False)``; ``to_be_partially_checked()`` is for it.

        Args:
            checked: Expected state.
            timeout: Seconds to keep retrying.
        """
        _args.flag(checked, "to_be_checked() takes True or False")
        self._check_state("checked" if checked else "unchecked", timeout)

    def to_be_partially_checked(self, *, timeout: float | None = None) -> None:
        """Assert that a box with three states shows the dash of the third one.

        Args:
            timeout: Seconds to keep retrying.
        """
        self._check_state("partially checked", timeout)

    def _check_state(self, wanted: str, timeout: float | None) -> None:
        def probe():
            actual = check_state(self._loc._info())
            if actual is None:
                raise _lacking("it cannot be checked or unchecked: it has no such state")
            return actual == wanted, actual
        self._check(f"to be {wanted}", probe, timeout=timeout)

    def to_exist(self, *, timeout: float | None = None) -> None:
        """Assert at least one object matches the selector.

        Args:
            timeout: Seconds to keep retrying.
        """
        def probe():
            count = self._loc.count
            return count > 0, count
        self._check("to exist", probe, timeout=timeout, absent=False)

    def to_have_text(self, expected: str, *, timeout: float | None = None) -> None:
        """Assert the text is this one.

        The text is what ``Locator.text`` reads. What a field holds is compared as it is, white
        space and all. In any other text, such as a label, a run of white space counts as one space,
        and none counts at the two ends.

        Args:
            expected: Expected text, as it reads on screen: a caption without the ``&`` that marks
                its shortcut.
            timeout: Seconds to keep retrying.

        Raises:
            TypeError: ``expected`` is not a text. For the number in a spin box there is
                ``to_have_value()``.
        """
        _args.text(expected, "to_have_text() takes a text")
        self._check_text("to have text", expected, timeout,
                         lambda actual, read: read(actual) == read(expected))

    def to_contain_text(self, expected: str, *, timeout: float | None = None) -> None:
        """Assert the text contains another one, both read as for ``to_have_text()``.

        Args:
            expected: Substring to look for.
            timeout: Seconds to keep retrying.

        Raises:
            InvalidArgumentError: ``expected`` is empty, and every text contains that.
        """
        _args.part(expected, "to_contain_text() takes a text")

        def contains(actual: str, read: Callable[[str], str]) -> bool:
            wanted = read(expected)
            return bool(wanted) and wanted in read(actual)      # white space alone says nothing
        self._check_text("to contain text", expected, timeout, contains)

    def to_match_text(self, pattern: str | re.Pattern[str], *,
                      timeout: float | None = None) -> None:
        """Assert the text matches a regular expression, anywhere in it.

        The text is what ``Locator.text`` reads. A caption is one line there, whatever it looks
        like. A field can have several, and then ``^`` and ``$`` match only at the two ends of it
        all, unless the pattern begins with ``(?m)``.

        Args:
            pattern: Regular expression.
            timeout: Seconds to keep retrying.
        """
        rx = pattern if isinstance(pattern, re.Pattern) else re.compile(
            _args.part(pattern, "to_match_text() takes a pattern"))
        self._check_text("to match text pattern", rx.pattern, timeout,
                         lambda actual, read: rx.search(actual) is not None)

    def _check_text(self, description: str, expected: str, timeout: float | None,
                    agrees: Callable[[str, Callable[[str], str]], bool]) -> None:
        """Poll the text of the object.

        Args:
            description: As for ``_check()``.
            expected: What the message says was expected.
            timeout: Seconds to keep retrying.
            agrees: Whether a text is the right one. It is given the text, and how to read both
                texts before they are compared.
        """
        def probe():
            info = self._loc._info()
            actual = info.get("text", "")
            holds = agrees(actual, str if info.get("field") else _collapsed)
            return holds, _WITHHELD if info.get("secret") else actual
        self._check(description, probe, expected=expected, timeout=timeout)

    def to_have_property(self, name: str, expected: Any, *,
                         timeout: float | None = None) -> None:
        """Assert a property equals a value: a ``Q_PROPERTY``, or a dynamic property.

        An object without such a property passes neither this nor its negation, so a misspelt name
        is reported. Expect ``None`` to assert that a dynamic property is not set.

        Args:
            name: Property name.
            expected: Expected value.
            timeout: Seconds to keep retrying.
        """
        missing: list[str] = []

        def probe():
            known, actual, secret = self._loc._property(name)
            if not known and expected is not None:
                if not missing:         # worked out once: it takes reading every property
                    missing.append(f"it has {self._loc._lacks(name)}")
                raise _lacking(missing[0])
            return actual == expected, _WITHHELD if secret else actual
        self._check(f"to have property {name}", probe, expected=expected, timeout=timeout)

    def to_have_count(self, expected: int, *, timeout: float | None = None) -> None:
        """Assert the selector matches exactly this many objects.

        Args:
            expected: Expected number of matches.
            timeout: Seconds to keep retrying.
        """
        _args.whole(expected, "to_have_count() takes a whole number")

        def probe():
            actual = self._loc.count
            return actual == expected, actual
        self._check("to have count", probe, expected=expected, timeout=timeout,
                    absent=expected == 0)

    def to_have_value(self, expected: Any, *, timeout: float | None = None) -> None:
        """Assert a value-bearing widget, such as a slider or a spin box, holds this value.

        Args:
            expected: Expected value.
            timeout: Seconds to keep retrying.

        Raises:
            TypeError: ``expected`` is ``None``, which is no value.
        """
        if expected is None:
            raise TypeError("to_have_value() takes the value that is expected, not None")

        def probe():
            actual = decode_value(self._loc._info().get("value"))
            if actual is None:
                raise _lacking("it has no value, as a slider or a spin box has one")
            return actual == expected, actual
        self._check("to have value", probe, expected=expected, timeout=timeout)


class WindowAssertions(LocatorAssertions):
    """Assertions about a window: those about any object, its title, and its being in front.

    A window that has closed is hidden and does not exist, whether the application destroyed it
    or only hid it, so ``expect(dialog).to_be_hidden()`` waits for one to close.

    Args:
        locator: The window to assert about.
        timeout: Seconds to keep retrying. Defaults to the session timeout.
        negated: Whether the sense of every assertion is inverted.
    """

    def to_have_title(self, expected: str, *, timeout: float | None = None) -> None:
        """Assert the window title matches exactly.

        Args:
            expected: Expected title, as ``Window.title``
                reads it.
            timeout: Seconds to keep retrying.
        """
        _args.text(expected, "to_have_title() takes a text")

        def probe():
            title = self._loc._info().get("title", "")
            return title == expected, title
        self._check("to have title", probe, expected=expected, timeout=timeout)

    def to_be_active(self, *, timeout: float | None = None) -> None:
        """Assert that this is the application's active window: the one its keys go to.

        That says which of its windows the application would use, and not that it is in front of
        other programs: see ``Window.is_active``.

        Args:
            timeout: Seconds to keep retrying.
        """
        def probe():
            active = bool(self._loc._info().get("active"))
            return active, active
        self._check("to be active", probe, timeout=timeout, absent=False)


class MenuAssertions(LocatorAssertions):
    """Assertions about a menu entry: that it can be chosen, is ticked, or is there at all.

    Its menu is opened for every look at it and closed again, as for ``MenuAction.is_enabled``. An
    entry has no text, count, value or property to assert about; for what a menu offers there is
    ``MenuAction.entries()``.

    Args:
        locator: The menu entry to assert about.
        timeout: Seconds to keep retrying. Defaults to the session timeout.
        negated: Whether the sense of every assertion is inverted.
    """

    def _look(self, probe: Callable[[], tuple[bool, Any]]) -> tuple[bool, Any]:
        # Nothing here retries by itself, and the menu that was opened needs its time to close.
        return probe()

    def _enabled(self) -> bool:
        return self._loc.is_enabled         # False as well when a menu on the way to it is not

    def to_exist(self, *, timeout: float | None = None) -> None:
        """Assert that the entry is in its menu.

        Args:
            timeout: Seconds to keep retrying.
        """
        def probe():
            there = self._visible()
            return there, there
        self._check("to exist", probe, timeout=timeout, absent=False)


# One of the three for each kind of target, for editors and type checkers: of a function that gives
# "one of these" they know only what all three have, and a window's title is not among it.
@overload
def expect(target: Window, *, timeout: float | None = None) -> WindowAssertions: ...


@overload
def expect(target: MenuAction, *, timeout: float | None = None) -> MenuAssertions: ...


@overload
def expect(target: Locator, *, timeout: float | None = None) -> LocatorAssertions: ...


def expect(target: Locator | Window | MenuAction, *,
           timeout: float | None = None) -> LocatorAssertions | WindowAssertions | MenuAssertions:
    """Begin an assertion about a locator, a window or a menu entry.

    Args:
        target: A ``Locator``, a ``Window``, or the
            ``MenuAction`` that ``win.menu("Edit > Paste")`` returns.
        timeout: Seconds to keep retrying. Defaults to the session timeout.

    Returns:
        ``WindowAssertions`` for a window, ``MenuAssertions`` for a menu entry, otherwise
        ``LocatorAssertions``.

    Raises:
        TypeError: The target is something else, such as a text that was read from a locator. It
            could not be read again, so there would be nothing to wait for.
    """
    from .window import MenuAction, Window

    if isinstance(target, Window):
        return WindowAssertions(target, timeout)
    if isinstance(target, MenuAction):
        # Not a locator, but it answers every question that these assertions ask one.
        return MenuAssertions(cast("Locator", target), timeout)
    if not hasattr(target, "_info"):
        raise TypeError(f"expect() takes a locator, a window or a menu entry, not {target!r}: pass "
                        "the object itself rather than what was read from it, or use assert")
    return LocatorAssertions(target, timeout)
