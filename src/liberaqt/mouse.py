# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""Window-scoped mouse input.

Coordinate-based interaction is supported because sometimes there is no object to target
(custom-painted canvases, chart areas). It is deliberately not the ergonomic path -- prefer
locators, which survive layout changes.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from . import _args
from .protocol import Cmd
from .waits import settle

if TYPE_CHECKING:
    from .session import Session


class Mouse:
    """Raw mouse input at window coordinates.

    Reach it through ``Window.mouse``. Coordinates are relative to the window's top-left corner.
    There is no object to wait for, so what cannot be done now is an error at once: a point outside
    the window, or a window that a modal dialog keeps the user from.

    Args:
        session: The wire session used for every command.
        window_handle: Window the coordinates are relative to. ``None`` targets the screen.
    """

    def __init__(self, session: Session, window_handle: str | None = None):
        self._session = session
        self._window = window_handle

    def click(self, x: int, y: int, *, button: str = "left",
              modifiers: str | Iterable[str] | None = None, count: int = 1,
              mode: str | None = None) -> None:
        """Click at a point, then wait for the UI to settle.

        Args:
            x: Horizontal position in window pixels.
            y: Vertical position in window pixels.
            button: ``"left"``, ``"right"`` or ``"middle"``.
            modifiers: Held modifiers, e.g. ``["Ctrl", "Shift"]`` or ``"Ctrl+Shift"``.
            count: Number of clicks; ``2`` is a double click.
            mode: ``"native"`` or ``"synthetic"`` for this call only, overriding the session
                default set by ``Application.set_input_mode()``.
        """
        self._session.call(Cmd.CLICK, self._params(
            mode, pos=_args.point((x, y), "the place to click"), button=_args.button(button),
            modifiers=_args.modifiers(modifiers), count=_args.count(count)))
        settle(self._session, f"{Cmd.CLICK} at ({x}, {y})")

    def move(self, x: int, y: int, *, mode: str | None = None) -> None:
        """Move the pointer without pressing anything.

        Args:
            x: Horizontal position in window pixels.
            y: Vertical position in window pixels.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        self._session.call(Cmd.HOVER, self._params(
            mode, pos=_args.point((x, y), "the place to move to")))

    def down(self, button: str = "left", *, mode: str | None = None) -> None:
        """Press and hold a button at the current position.

        Pair with ``up()`` to build gestures that ``drag()`` does not cover. The button stays down
        until then. If the test fails in between, the pytest plugin lets go of it, and so does the
        end of the connection.

        To drag something, ``move()`` at least twice before ``up()``: the lists, tables and trees of
        Qt 5 pick a row up on the second move.

        Args:
            button: ``"left"``, ``"right"`` or ``"middle"``.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        params = self._params(mode, button=_args.button(button))
        self._session.holds_input = True
        self._session.call(Cmd.PRESS, params)

    def up(self, button: str = "left", *, mode: str | None = None) -> None:
        """Release a held button at the current position, which drops what is being dragged.

        Args:
            button: ``"left"``, ``"right"`` or ``"middle"``.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        self._session.call(Cmd.RELEASE, self._params(mode, button=_args.button(button)))

    def drag(self, from_xy: tuple[float, float], to_xy: tuple[float, float], *, steps: int = 10,
             mode: str | None = None) -> None:
        """Press, move in steps, and release.

        Args:
            from_xy: ``(x, y)`` to start from.
            to_xy: ``(x, y)`` to finish at.
            steps: Intermediate move events. More steps look more human, which matters for
                widgets that only start a drag after a movement threshold, or on a second move.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        self._session.call(Cmd.DRAG, self._params(
            mode, from_pos=_args.point(from_xy, "the start of a drag"),
            to_pos=_args.point(to_xy, "the end of a drag"),
            steps=_args.whole(steps, "steps is a whole number")))
        settle(self._session, f"{Cmd.DRAG} from {from_xy} to {to_xy}")

    def wheel(self, x: int, y: int, *, dx: int = 0, dy: int = 0,
              mode: str | None = None) -> None:
        """Scroll the wheel over a point.

        Args:
            x: Horizontal position in window pixels.
            y: Vertical position in window pixels.
            dx: Horizontal scroll in wheel steps.
            dy: Vertical scroll in wheel steps. Positive scrolls down.
            mode: ``"native"`` or ``"synthetic"`` for this call only.
        """
        self._session.call(Cmd.WHEEL, self._params(
            mode, pos=_args.point((x, y), "the place to scroll at"),
            dx=_args.whole(dx, "dx is a whole number of steps"),
            dy=_args.whole(dy, "dy is a whole number of steps")))
        settle(self._session, f"{Cmd.WHEEL} at ({x}, {y})")

    def _params(self, mode: str | None, **params: Any) -> dict[str, Any]:
        """The parameters of a command, aimed at the window."""
        return {"handle": self._window, **params, **_args.mode(mode)}
