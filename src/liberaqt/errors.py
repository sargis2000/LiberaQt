# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""Exception hierarchy for liberaqt.

Every error carries enough context to debug a failing test without re-running it:
the selector, the resolved handle (if any), and a one-line remediation hint.
"""

from __future__ import annotations

import builtins
from typing import Any


class LiberaQtError(Exception):
    """Base class for everything this package raises."""

    hint: str = ""

    #: Whether the auto-wait loop should keep trying after this error.
    #:
    #: Most failures are transient by nature -- the object has not been created yet, the button
    #: is still disabled -- and retrying is the whole point of the waiting model. A few are
    #: permanent: no amount of polling makes an unimplemented command exist or an unparseable
    #: selector parse. Retrying those burns the caller's entire timeout and then reports a
    #: LiberaQtTimeoutError, hiding the real cause.
    retryable: bool = True

    def __init__(self, message: str, *, hint: str | None = None,
                 data: dict[str, Any] | None = None):
        self.data: dict[str, Any] = data or {}
        if hint is not None:
            self.hint = hint
        full = message
        if self.hint:
            full = f"{message}\n  hint: {self.hint}"
        super().__init__(full)


class LaunchError(LiberaQtError):
    """The AUT started but the agent never connected."""

    hint = (
        "Run with QT_DEBUG_PLUGINS=1 to see whether Qt found the liberaqt plugin, "
        "and check `liberaqt doctor` for an agent/Qt ABI mismatch."
    )
    # The process is already up or already dead; polling changes nothing.
    retryable = False


class AgentMismatchError(LiberaQtError):
    """No prebuilt agent matches the AUT's Qt build."""

    retryable = False


class ConnectionLostError(LiberaQtError):
    """The connection ended mid-run, usually because the AUT crashed.

    An action that makes the application quit does not raise this, since the agent says that it is
    quitting. Whatever is asked of the application after that does.
    """

    retryable = False


class ProtocolError(LiberaQtError):
    """The agent said something we do not understand."""

    retryable = False


class InvalidArgumentError(LiberaQtError, ValueError):
    """An argument has a value that means nothing here, such as a button that no mouse has.

    A ``ValueError`` too. An argument of the wrong type, such as a number where a text belongs,
    raises Python's own ``TypeError`` instead.
    """

    retryable = False


class SelectorError(LiberaQtError):
    """Base for selector resolution problems."""


class InvalidSelectorError(SelectorError, ValueError):
    """The selector could not be parsed, or a regular expression in it is broken."""

    retryable = False


class ObjectNotFoundError(SelectorError):
    """Nothing matched the selector.

    Carries the near misses the agent found -- objects that matched some but not all of the
    selector -- which usually turns "not found" into a visible typo.

    Args:
        selector: The selector that matched nothing.
        near_misses: Descriptions of the closest candidates.
        **kw: Passed to ``LiberaQtError``.

    Attributes:
        selector: The selector that matched nothing.
        near_misses: Descriptions of the closest candidates.
    """

    hint = "`liberaqt inspect` shows what is there, and how to select it."

    def __init__(self, selector: Any, near_misses: list[Any] | None = None,
                 message: str | None = None, **kw: Any):
        msg = message or f"no object matched selector: {selector}"
        if near_misses:
            lines = "\n".join(f"    - {m}" for m in near_misses[:5])
            msg += f"\n  near misses:\n{lines}"
        super().__init__(msg, **kw)
        self.selector = selector
        self.near_misses: list[Any] = near_misses or []


class AmbiguousSelectorError(SelectorError):
    """Several things matched where exactly one was required: objects, rows, tabs, menu entries.

    Args:
        selector: The selector that matched too much.
        matches: Descriptions of the matches, capped for readability.
        total: True number of matches, which may exceed ``len(matches)``.
        message: What to say instead of the message that is made from these.
        **kw: Passed to ``LiberaQtError``.

    Attributes:
        selector: The selector that matched too much.
        matches: Descriptions of the matches shown.
    """

    hint = "Narrow it with .filter(...), or pick one explicitly with .first / .nth(i)."

    def __init__(self, selector: Any, matches: list[Any] | None = None,
                 total: int | None = None, message: str | None = None, **kw: Any):
        # `matches` is capped for readability, so the true count has to be passed separately.
        n = total if total is not None else len(matches or [])
        msg = message or f"selector matched {n} objects, expected exactly 1: {selector}"
        if matches:
            lines = "\n".join(f"    - {m}" for m in matches[:8])
            msg += f"\n  matches:\n{lines}"
            if n > len(matches):
                msg += f"\n    ... and {n - len(matches)} more"
        super().__init__(msg, **kw)
        self.selector = selector
        self.matches: list[Any] = matches or []


class StaleObjectError(SelectorError):
    """What this refers to has gone: a destroyed object, or a row its view no longer has."""

    hint = "It was there when it was located and has gone since. Locate it again."


class NotActionableError(LiberaQtError):
    """The object exists but cannot be acted on: hidden, disabled, or zero-sized."""

    hint = "Wait for the precondition explicitly, or check whether a modal dialog is covering it."


class LiberaQtTimeoutError(LiberaQtError, builtins.TimeoutError):
    """A wait or an agent command exceeded its deadline.

    Python's own ``TimeoutError`` as well, so ``except TimeoutError`` catches it. What was wrong
    until the time ran out is on ``__cause__``.
    """


#: The name this class had, for ``from liberaqt.errors import TimeoutError``.
TimeoutError = LiberaQtTimeoutError  # noqa: A001 - the builtin is a base of it


class FetchError(LiberaQtError):
    """A URL or document the application opened could not be read at all.

    No such file, no route to the host, or no answer in time. A server that answers with an error
    status is not this: that is a ``Page`` whose ``status`` says so.
    """

    # The same request a moment later meets the same missing file or dead host.
    retryable = False


class IdleTimeoutError(LiberaQtTimeoutError):
    """The application did not go idle in time -- after an action, once the action was done.

    Every action ends by waiting for idle, and when that wait runs out the action has already
    been delivered: telling it apart from an action that never found its target is the point
    of this class. That wait follows the session timeout, not the action's ``timeout=``; bound
    it with ``with lq.timeout(...)`` around an action that leaves the application busy.
    """

    # Retrying the action would perform it a second time.
    retryable = False


class UnsupportedOperationError(LiberaQtError):
    """Valid request, wrong object type or Qt version."""

    retryable = False


ERROR_CODE_MAP: dict[str, type[LiberaQtError]] = {
    "not_found": ObjectNotFoundError,
    "ambiguous": AmbiguousSelectorError,
    "stale": StaleObjectError,
    "not_actionable": NotActionableError,
    "unsupported": UnsupportedOperationError,
    "invalid_params": InvalidArgumentError,
    "internal": LiberaQtError,
    "timeout": LiberaQtTimeoutError,
}


def from_agent_error(payload: dict[str, Any], selector: Any = None) -> LiberaQtError:
    """Translate a protocol error object into a Python exception.

    Args:
        payload: The ``error`` object from a failed response: ``code``, ``message``, ``data``.
        selector: The selector being resolved when it failed, carried into the exception so a
            failure names what was being looked for.

    Returns:
        The subclass matching ``code``, or ``LiberaQtError`` for a code this client does not know --
        an agent newer than the client must not crash it.
    """
    code = payload.get("code", "internal")
    message = payload.get("message", "agent error")
    data = payload.get("data", {}) or {}
    cls = ERROR_CODE_MAP.get(code, LiberaQtError)
    context = selector or data.get("context")
    # Only rebuild the selector-shaped messages when there really is a selector. `not_found` also
    # covers lookups that have nothing to do with the object tree -- a menu entry, a tab, a row --
    # and for those the agent's own message is the whole diagnosis and must not be thrown away.
    if cls is ObjectNotFoundError:
        if context is None:
            return ObjectNotFoundError(None, data.get("near_misses"),
                                       message=f"[{code}] {message}", data=data)
        return ObjectNotFoundError(context, data.get("near_misses"), data=data)
    if cls is AmbiguousSelectorError:
        # Several rows, tabs or menu entries: the message says which, and how to name one of them.
        return AmbiguousSelectorError(context, total=data.get("total"),
                                      message=f"[{code}] {message}", hint="", data=data)
    if cls is InvalidArgumentError and "selector" in data:
        return InvalidSelectorError(message, data=data)
    return cls(f"[{code}] {message}", data=data)
