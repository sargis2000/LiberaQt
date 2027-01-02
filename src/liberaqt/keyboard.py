# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""Window-scoped keyboard input, for cases where no locator is the right target."""

from __future__ import annotations

import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from . import _args
from .errors import InvalidArgumentError
from .protocol import Cmd
from .waits import settle

if TYPE_CHECKING:
    from .session import Session

_KEY_TOKEN = re.compile(r"<(?P<chord>[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*)>")
_KEY_SPLIT = re.compile(r"(<[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*>)")


def split_chords(text: str) -> Iterator[tuple[str, str]]:
    """Split text into runs to type and chords to press.

    ``"abc<Ctrl+A>xyz"`` yields ``("text", "abc")``, ``("chord", "Ctrl+A")``, ``("text", "xyz")``.
    A ``<`` that does not open a chord-shaped token -- ``"a < b"`` -- stays literal text; one that
    does -- ``"<b>"`` -- is a chord.

    Shared by ``Keyboard.type()`` and ``Locator.type()`` so that the same string means the same
    thing whichever one is handed it. They used to disagree: the locator parsed chords and the
    keyboard typed the angle brackets as characters.

    Args:
        text: Text with optional ``<Key>`` chords embedded.

    Yields:
        ``(kind, value)`` pairs where kind is ``"text"`` or ``"chord"``.
    """
    for segment in _KEY_SPLIT.split(text):
        if not segment:
            continue
        token = _KEY_TOKEN.fullmatch(segment)
        yield ("chord", token.group("chord")) if token else ("text", segment)


def keystrokes(text: str, delay: float,
               chords: bool = True) -> Iterator[tuple[str, dict[str, Any], float]]:
    """The commands that type a text, each sent when the one before it has been answered.

    All after the first go where the keys go by then, as with somebody who types a name, Tab and
    a password without looking up. An empty text is one command, so its target is looked for.

    Args:
        text: Text with optional ``<Key>`` chords embedded.
        delay: Seconds between keystrokes. The agent keeps them within one command, and this
            between two.
        chords: Whether ``<Key>`` is a key. Otherwise it is typed as it stands.

    Yields:
        The command, its parameters, and the seconds it takes the agent to carry it out.
    """
    runs = list(split_chords(text)) if chords else []
    for number, (kind, value) in enumerate(runs or [("text", text)]):
        if number and delay > 0:
            time.sleep(delay)
        follow = {"follow": True} if number else {}
        if kind == "chord":
            yield Cmd.KEY, {"key": value, **follow}, 0.0
        else:
            yield (Cmd.TYPE_TEXT, {"text": value, "delay_ms": round(delay * 1000), **follow},
                   delay * len(value))


@contextmanager
def chord_hint(cmd: str) -> Iterator[None]:
    """Send one of ``keystrokes()``, and say how to type a ``<Key>`` that is no key.

    Args:
        cmd: The command.
    """
    try:
        yield
    except InvalidArgumentError as exc:
        if cmd != Cmd.KEY:
            raise
        raise InvalidArgumentError(
            str(exc), data=exc.data,
            hint="<...> in a text is a key to press; type(..., chords=False) types it as it stands."
        ) from None


class Keyboard:
    """Raw keyboard input aimed at a window rather than a specific widget.

    Reach it through ``Window.keyboard``. Input goes to whatever currently has focus, so
    prefer a locator's own ``Locator.press()`` when there is an object to
    target: it waits for that object to be ready first. Once the window has closed, input
    through it raises ``StaleObjectError`` rather than going elsewhere, and
    while a modal dialog keeps the user from the window, it raises
    ``NotActionableError``.

    Args:
        session: The wire session used for every command.
        window_handle: Window to deliver input to. ``None`` targets the focused window.
    """

    def __init__(self, session: Session, window_handle: str | None = None):
        self._session = session
        self._window = window_handle

    def press(self, key: str, *, count: int = 1, mode: str | None = None) -> None:
        """Press and release a key or chord, then wait for the UI to settle.

        Args:
            key: Key name or chord, e.g. ``"Ctrl+S"``, ``"Enter"``, ``"F5"``, ``"Alt+Shift+Tab"``,
                or several to press one after the other: ``"Ctrl+K, Ctrl+C"``.
            count: How many times to press it.
            mode: ``"native"`` or ``"synthetic"`` for this call only, overriding the session
                default set by ``Application.set_input_mode()``.
        """
        params = {"key": _args.text(key, "a key is given by its name"),
                  "count": _args.count(count)}
        self._session.call(Cmd.KEY, self._params(mode, **params))
        settle(self._session, f"{Cmd.KEY} {key!r}")

    def type(self, text: str, *, delay: float = 0.0, chords: bool = True,
             mode: str | None = None) -> None:
        """Type text character by character, then wait for the UI to settle.

        Key chords may be embedded in the text, exactly as in ``Locator.type()``:
        ``type("hello<Ctrl+A>replaced")`` types, selects all, and types over the selection. When a
        key in the text closes the window, what comes after it is not typed, and
        ``StaleObjectError`` says so.

        Args:
            text: Text to type, with optional ``<Key>`` chords.
            delay: Seconds between keystrokes, for applications that debounce input.
            chords: Whether ``<Key>`` in the text is a key to press. ``False`` types it as it
                stands, for a text that comes from elsewhere.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        _args.text(text, "type() takes a text")
        for cmd, params, takes in keystrokes(text, delay, chords):
            with chord_hint(cmd):
                self._session.call(cmd, self._params(mode, **params),
                                   timeout=self._session.timeouts.default + takes)
            settle(self._session, cmd)

    def down(self, key: str, *, mode: str | None = None) -> None:
        """Press a key and hold it.

        Pair with ``up()`` for interactions that need a modifier held across several actions, such
        as ctrl-clicking a series of rows. The key stays down until then. If the test fails in
        between, the pytest plugin lets go of it, and so does the end of the connection.

        Args:
            key: Key name, e.g. ``"Shift"``.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        _args.text(key, "a key is given by its name")
        params = self._params(mode, key=key)
        self._session.holds_input = True
        self._session.call(Cmd.PRESS, params)

    def up(self, key: str, *, mode: str | None = None) -> None:
        """Release a held key, also when the window it was pressed in has closed.

        Args:
            key: Key name, e.g. ``"Shift"``.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        _args.text(key, "a key is given by its name")
        self._session.call(Cmd.RELEASE, self._params(mode, key=key))

    def _params(self, mode: str | None, **params: Any) -> dict[str, Any]:
        """The parameters of a command, aimed at the window."""
        return {"handle": self._window, **params, **_args.mode(mode)}
