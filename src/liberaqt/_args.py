# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""Checks of what a caller passes, made before anything is sent.

Most mistakes in an argument would otherwise be taken for something else: a misspelt button for the
left one, a number for the text of a row, an unknown mode for the default.
"""

from __future__ import annotations

import operator
from collections.abc import Iterable, Sequence
from typing import Any

from .errors import InvalidArgumentError

BUTTONS = ("left", "right", "middle")
MODES = ("native", "synthetic")
MODIFIERS = {"ctrl": "Ctrl", "control": "Ctrl", "shift": "Shift", "alt": "Alt", "meta": "Meta"}


def text(value: Any, what: str) -> str:
    """The argument, which has to be a text.

    Args:
        value: What was passed.
        what: What it is for, as the start of the message: ``"fill() takes a text"``.

    Returns:
        ``value``.

    Raises:
        TypeError: It is something else. A number is not made a text of: how it is to be written is
            for the caller to say.
    """
    if not isinstance(value, str):
        raise TypeError(f"{what}, not {value!r}")
    return value


def flag(value: Any, what: str) -> bool:
    """The argument, which has to be True or False.

    Args:
        value: What was passed.
        what: What it is for, as the start of the message.

    Returns:
        ``value``.

    Raises:
        TypeError: It is something else. A text such as "no" would count as True.
    """
    if not isinstance(value, bool):
        raise TypeError(f"{what}, not {value!r}")
    return value


def whole(value: Any, what: str) -> int:
    """The argument, which has to be a whole number.

    Args:
        value: What was passed.
        what: What it is for, as the start of the message.

    Returns:
        ``value`` as an ``int``.

    Raises:
        TypeError: It is something else, True and False included.
    """
    if isinstance(value, bool) or not hasattr(value, "__index__"):
        raise TypeError(f"{what}, not {value!r}")
    return operator.index(value)


def count(value: Any) -> int:
    """How many times to do something.

    Args:
        value: What was passed.

    Returns:
        ``value`` as an ``int``.

    Raises:
        InvalidArgumentError: It is less than 1, which would do nothing and report success.
    """
    times = whole(value, "count is a whole number")
    if times < 1:
        raise InvalidArgumentError(f"count is how many times to do it, so at least 1, not {times}")
    return times


def button(value: Any) -> str:
    """The name of a mouse button.

    Args:
        value: What was passed.

    Returns:
        ``value``.

    Raises:
        InvalidArgumentError: No button is called that.
    """
    if value not in BUTTONS:
        raise InvalidArgumentError(
            f"no mouse button is called {value!r}; there are 'left', 'right' and 'middle'")
    return value


def modifiers(value: str | Iterable[str] | None) -> list[str]:
    """The modifier keys to hold.

    Args:
        value: Their names, as a list or as one text: ``["Ctrl", "Shift"]`` or ``"Ctrl+Shift"``.

    Returns:
        One name for each.

    Raises:
        InvalidArgumentError: One of them is not the name of a modifier key.
    """
    given = [value] if isinstance(value, str) else list(value or ())
    names = [part.strip() for name in given
             for part in text(name, "modifiers are names of keys").split("+") if part.strip()]
    for name in names:
        if name.lower() not in MODIFIERS:
            raise InvalidArgumentError(
                f"no modifier key is called {name!r}; there are 'Ctrl', 'Shift', 'Alt' and 'Meta'")
    return [MODIFIERS[name.lower()] for name in names]


def point(value: Any, what: str) -> list[int]:
    """A place, as a pair of numbers.

    Args:
        value: What was passed.
        what: What it is for, as the start of the message.

    Returns:
        ``[x, y]``, in whole pixels.

    Raises:
        TypeError: It is not a pair of numbers.
    """
    if (not isinstance(value, Sequence) or isinstance(value, str) or len(value) != 2
            or not all(isinstance(number, (int, float)) for number in value)):
        raise TypeError(f"{what} is a pair (x, y), not {value!r}")
    return [int(value[0]), int(value[1])]


def mode(value: Any) -> dict[str, str]:
    """The parameter that says how input is to reach the application.

    Args:
        value: What was passed; ``None`` for the session's own.

    Returns:
        The parameter, or none.

    Raises:
        InvalidArgumentError: There is no such mode.
    """
    if value is None:
        return {}
    if value not in MODES:
        raise InvalidArgumentError(
            f"there is no input mode {value!r}, only 'native' and 'synthetic'")
    return {"mode": value}


def exactly_one(caller: str, **given: Any) -> None:
    """Check that one of several arguments was given, and only one.

    Args:
        caller: What they were given to, for the message.
        **given: The arguments, by name. ``None`` stands for one that was not given.

    Raises:
        InvalidArgumentError: None was, or several were.
    """
    if sum(value is not None for value in given.values()) != 1:
        raise InvalidArgumentError(f"{caller} takes one of {' and '.join(given)}, and only one")


def position(value: Any) -> dict[str, list[int]]:
    """The parameter that names a point of an object.

    Args:
        value: What was passed; ``None`` for the point that the agent chooses.

    Returns:
        The parameter, or none.
    """
    return {} if value is None else {"pos": point(value, "position")}


def part(value: Any, what: str) -> str:
    """A text to be contained in another.

    Args:
        value: What was passed.
        what: What it is for, as the start of the message.

    Returns:
        ``value``.

    Raises:
        InvalidArgumentError: It is empty, which is a part of every text.
    """
    if not text(value, what):
        raise InvalidArgumentError(f"{what}, not an empty one, which everything contains")
    return value
