# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""Application handle: the top-level object a test interacts with."""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, Any

from . import _args
from .desktop import DEFAULT_SCHEMES, ExpectOpened, UrlCapture
from .errors import (
    AmbiguousSelectorError,
    ConnectionLostError,
    InvalidArgumentError,
    LiberaQtError,
    ObjectNotFoundError,
    UnsupportedOperationError,
)
from .launcher import AgentEndpoint
from .protocol import EVENTS, Cmd
from .session import Session
from .waits import retry
from .window import Window

if TYPE_CHECKING:
    from . import LiberaQt
    from .launcher import LaunchedProcess


class Application:
    """A running application under test.

    Obtained from ``LiberaQt.launch()`` or ``LiberaQt.connect()``, never constructed directly.
    Everything a test does starts here, usually by finding a window.

    Args:
        session: The wire session used for every command.
        process: The launched process, when we started it. ``None`` when attached to an agent
            that was already running, in which case its lifetime is not ours to end.
    """

    def __init__(self, session: Session, process: LaunchedProcess | None = None):
        self._session = session
        self._process = process
        self._owner: LiberaQt | None = None     # set by its _register, for attach_child
        self._child = False     # set by attach_child: started by an application we launched
        self._closed = False

    # ------------------------------------------------------------------ child agents
    @property
    def token(self) -> str:
        """The secret this application's agent requires, or empty when we merely attached."""
        return self._process.token if self._process else ""

    @property
    def child_agents(self) -> list[AgentEndpoint]:
        """Agents running in processes this application spawned.

        A Qt child inherits the injection environment, so it loads the agent and publishes a
        port of its own. That is what makes an out-of-process dialog drivable: Libero's core
        configurator is a separate ``coreconfig.exe``, invisible to this application's agent
        because it is a different process entirely, and reachable only through its own.

        Only processes still running are listed. A child that has exited -- a configurator
        whose OK was pressed -- drops out, although the port file it wrote is left behind.

        Empty when this application was attached rather than launched -- there is no process
        tree of ours to look in.
        """
        return self._process.child_agents() if self._process else []

    def wait_for_child_agent(self, *, pid: int | None = None,
                             timeout: float = 30.0) -> AgentEndpoint:
        """Wait for a running child process to publish an agent, and return it.

        Spawning one is not instant -- Libero's configurator takes several seconds to come up --
        so polling beats a fixed sleep. A child that has exited is never returned: once one
        configurator has closed, the next wait is for the next one, not the one that closed.

        Args:
            pid: Wait for this process specifically, rather than for any child.
            timeout: Seconds to wait.

        Returns:
            The ``AgentEndpoint`` that appeared.

        Raises:
            LiberaQtTimeoutError: No child agent appeared in time.
        """
        def once():
            for endpoint in self.child_agents:
                if pid is None or endpoint.pid == pid:
                    return endpoint
            raise LiberaQtError("no child agent has published a port yet")

        return retry(once, timeout=timeout, description="a child agent to appear")

    def attach_child(self, endpoint: AgentEndpoint | None = None, *, pid: int | None = None,
                     object_map: str | os.PathLike[str] | None = None,
                     timeout: float = 30.0) -> Application:
        """Connect to an agent in a process this application spawned.

        The token is shared by inheritance, so nothing extra is needed to authenticate.

        Args:
            endpoint: A specific endpoint from ``child_agents``. Omit to take the first
                child that appears, waiting for one if necessary.
            pid: Wait for this process specifically, when ``endpoint`` is omitted.
            object_map: Path to a YAML object map for the child.
            timeout: Seconds to wait for the child: for one to appear, when none is given, and
                for it to answer, which it does only once it is done starting up.

        Returns:
            A connected ``Application`` for the child process.

        Raises:
            LiberaQtError: This application was attached rather than launched, so it has no
                process tree to search.
            LiberaQtTimeoutError: No child agent appeared in time.
            ConnectionLostError: The child was still too busy starting to answer.
        """
        deadline = time.monotonic() + timeout
        if self._owner is None:
            raise LiberaQtError(
                "attach_child needs the LiberaQt that launched this application",
                hint="Use LiberaQt.connect(port, token=...) directly when attaching by hand.",
            )
        if endpoint is None:
            endpoint = self.wait_for_child_agent(timeout=timeout, pid=pid)
        child = self._owner._attach(endpoint.port, self.token, object_map,
                                    timeout=max(deadline - time.monotonic(), 10.0), confirm=False)
        child._child = True
        return child

    # ------------------------------------------------------------------ info
    @property
    def info(self) -> dict[str, Any]:
        """Live details from the agent.

        ``qt`` is the Qt version, ``pid`` the process id and ``app`` the application's name.
        ``platform`` is how Qt reaches the screen: ``windows``, ``xcb`` (X11), ``wayland`` or
        ``offscreen``.
        """
        return self._session.call(Cmd.INFO)

    @property
    def pid(self) -> int | None:
        """Process id of the application, or ``None`` if the agent never reported one.

        The application's own, also when what was launched is a script that started it.
        """
        return (self._process.agent_pid if self._process
                else self._session.transport.hello.get("pid"))

    @property
    def qt_version(self) -> str:
        """Qt version the application is running, e.g. ``"6.7.3"``, from the handshake."""
        return self._session.transport.hello.get("qt", "")

    @property
    def capabilities(self) -> dict[str, Any]:
        """What the connected agent reports it can do: commands, Quick support, ABI.

        See ``Session.capabilities`` for why this is separate from the protocol version.
        """
        return self._session.capabilities

    def supports(self, cmd: str) -> bool:
        """Whether the agent implements a command.

        Args:
            cmd: A ``Cmd`` value.

        Returns:
            True if available, or if the agent is too old to say.
        """
        return self._session.supports(cmd)

    @property
    def agent_version(self) -> str:
        """Version of the agent binary this application loaded."""
        return self._session.agent_version

    @property
    def logs(self) -> list[str]:
        """Captured stdout and stderr, oldest first.

        Empty when attached to an already-running process, since its output goes wherever it was
        already going. Trimmed to the most recent few thousand lines.
        """
        return list(self._process.log_lines) if self._process else []

    @property
    def is_running(self) -> bool:
        """Whether the application is still alive."""
        if self._process is not None:
            return self._process.is_running
        return self._session.transport.is_connected

    # ------------------------------------------------------------------ settings
    def set_input_mode(self, mode: str) -> None:
        """Choose how mouse and keyboard events reach the application.

        ``"native"``, the default, hands each event to Qt at the same seam a platform plugin uses,
        so Qt routes it exactly as it routes a real one: it hit-tests for the receiver, tracks
        hover and enter/leave, holds the implicit grab between press and release, derives double
        clicks, moves focus to what was clicked, and refuses input to a window a modal dialog has
        disabled. Anything a person could not do -- clicking a widget that is scrolled out of
        sight, typing into a field behind a modal -- fails instead of quietly succeeding.

        ``"synthetic"`` delivers each event straight to one widget instead. None of the above
        happens, so a click does not focus what it hits and typing afterwards goes nowhere; in
        exchange it still reaches a target that is off-screen or covered. Useful for setting up
        state, and as an escape hatch when a target cannot be reached any other way.

        Args:
            mode: ``"native"`` or ``"synthetic"``.

        Raises:
            InvalidArgumentError: There is no such mode.
            UnsupportedOperationError: The agent predates this option, so the mode it is using is
                not the one that was asked for.
        """
        _args.mode(str(mode))
        result = self._session.call(Cmd.SET_OPTIONS, {"input_mode": mode}) or {}
        if "input_mode" not in (result.get("accepted") or []):
            raise UnsupportedOperationError(
                f"this agent ignores input_mode, so it is not running in {mode!r} mode; "
                "rebuild the agent to choose the input delivery mode"
            )

    # ------------------------------------------------------------------ windows
    @property
    def windows(self) -> list[Window]:
        """Every visible top-level window, widget and Qt Quick alike, the oldest first.

        Two ``Window`` objects are equal when they stand for the same window, so
        ``dialog in app.windows`` says whether it is still open.
        """
        entries = self._session.call(Cmd.WINDOW_LIST) or []
        return [Window(self._session, e["handle"], e) for e in entries]

    def window(self, title: str | None = None, *, index: int | None = None,
               timeout: float | None = None) -> Window:
        """Wait for a window and return it.

        Retries until the window appears, so it is safe to call immediately after an action that
        opens a dialog.

        Args:
            title: Exact window title to match. Without it, any window matches.
            index: Which of the matching windows to take, the oldest being 0. Without it, that is
                the oldest of all the windows, or the only one with the title.
            timeout: Seconds to wait. Defaults to the session timeout.

        Returns:
            The matching ``Window``.

        Raises:
            LiberaQtTimeoutError: No window matched within the timeout, and the message lists the
                titles that there were. Or several have the title, and no ``index`` was given.
        """
        if title is not None:
            _args.text(title, "window() takes a title")
        at = 0 if index is None else _args.whole(index, "index is a whole number")
        timeout = self._session.timeouts.resolve(timeout)

        def once() -> Window:
            every = self._session.call(Cmd.WINDOW_LIST) or []
            entries = ([e for e in every if e.get("title") == title]
                       if title is not None else every)
            count = len(entries)
            if not -count <= at < count:
                # In the message, not just in `data`: nothing renders `data`, so collecting the
                # titles and leaving them there cost a second WINDOW_LIST and told nobody.
                available = [e.get("title", "") for e in every]
                listed = ", ".join(repr(t) for t in available) if available else "none"
                raise ObjectNotFoundError(None, hint="", data={"available": available}, message=(
                    (f"only {count} window{'s' if count > 1 else ''}" if count else "no window")
                    + (f" matching title={title!r}" if title is not None else "")
                    + (f", so none with index={index}" if count else "")
                    + f"; there is: {listed}"))
            if count > 1 and title is not None and index is None:
                raise AmbiguousSelectorError(
                    title, total=count, message=f"{count} windows have the title {title!r}",
                    hint="Give the index of the one that is meant, counted from 0, the oldest "
                         "first.")
            return Window(self._session, entries[at]["handle"], entries[at])

        return retry(once, timeout=timeout, description=f"window(title={title!r})")

    def wait_for_window(self, title: str, *, timeout: float | None = None) -> Window:
        """Wait for the window with a title, as ``window()`` does; the name says what for.

        For a window whose title is not known before, there is ``expect_opened()``.

        Args:
            title: Exact window title to match.
            timeout: Seconds to wait. Defaults to the session timeout.

        Returns:
            The matching ``Window``.

        Raises:
            LiberaQtTimeoutError: As for ``window()``.
        """
        return self.window(_args.text(title, "wait_for_window() takes a title"), timeout=timeout)

    # ------------------------------------------------------------------ outside the application
    def capture_urls(self, *, schemes: str | Iterable[str] = DEFAULT_SCHEMES,
                     passthrough: bool = False) -> UrlCapture:
        """Record every URL and document the application hands to the desktop.

        A Help menu or a documentation link opens its page in a browser that no agent can see into.
        While a capture runs, the agent records the hand-off instead -- through ``QDesktopServices``
        everywhere, and the Windows shell as well -- and the page can then be read with
        ``OpenedUrl.fetch()``. Without ``passthrough`` nothing actually opens, which is what a test
        on a build machine wants.

        Args:
            schemes: URL schemes to intercept. ``"file"`` covers documents opened by path too.
            passthrough: Also let the desktop open each one, as it would have.

        Returns:
            A started ``UrlCapture``; use it as a context manager so it is always released.

        Raises:
            UnsupportedOperationError: The agent predates URL capture.

        Example:
            Every page a menu opens, read without a browser::

                with app.capture_urls() as capture:
                    win.menu("Help > Release Notes").trigger()
                    page = capture.wait().fetch()
                assert page.ok and "Release Notes" in page.title
        """
        return UrlCapture(self._session, schemes, passthrough).start()

    def expect_opened(self, *, kind: str | None = None, timeout: float = 10.0,
                      schemes: str | Iterable[str] = DEFAULT_SCHEMES,
                      passthrough: bool = False) -> ExpectOpened:
        """Find out what the actions in a ``with`` block opened, whatever it was.

        Documentation opens in one of three ways, and a test should not have to know which in
        advance: a URL or document handed to the desktop, a Qt application started as a child
        process (Qt Assistant, say), or a new window inside the application. The block's actions
        run with a URL capture on, and when the block ends this waits for the first of the
        three to appear.

        Args:
            kind: Accept only ``"url"``, ``"process"`` or ``"window"``; any of them when
                ``None``.
            timeout: Seconds to wait after the block.
            schemes: URL schemes to intercept.
            passthrough: Also let the desktop open a captured URL.

        Returns:
            An ``ExpectOpened``, whose ``value`` is the ``Opened`` once the block has ended.

        Raises:
            LiberaQtTimeoutError: Nothing opened in time. The cause names every place that was
                watched.

        Example:
            A help entry, whichever way it opens::

                with app.expect_opened() as opened:
                    win.menu("Help > Help Topics").trigger()
                target = opened.value
                if target.kind == "url":
                    assert target.url.fetch().title == "Libero SoC Design Suite Help Documentation"
                elif target.kind == "process":
                    viewer = app.attach_child(target.child)
        """
        return ExpectOpened(self, timeout=timeout, kind=kind, schemes=schemes,
                            passthrough=passthrough)

    # ------------------------------------------------------------------ misc
    def screenshot(self, path: str | os.PathLike[str] | None = None) -> bytes:
        """Grab the application's active window as a PNG.

        An application in the background has no active window, which is common with several
        applications running. ``Window.screenshot()`` grabs one window whatever is in front, so
        prefer it, once per window in ``windows`` for all of them.

        Args:
            path: Where to write the image. When omitted, the bytes are only returned.

        Returns:
            The PNG image bytes.

        Raises:
            UnsupportedOperationError: None of the application's windows is active, or the active
                one cannot be grabbed.
        """
        return self._session.grab(path=path)

    def wait_for_idle(self, *, timeout: float | None = None, quiet_ms: int | None = None) -> None:
        """Block until the UI settles: until it has dealt with its events, and keeps up with them.

        Actions already do this, so it is only needed after something the driver did not perform
        itself, such as work triggered by an invoked slot. An animation that runs and a request
        that waits for the network do not count as busy: assert on what they lead to instead.

        Args:
            timeout: Seconds to wait. Defaults to the session timeout.
            quiet_ms: For how many milliseconds the application has to keep up. 50 by default.

        Raises:
            IdleTimeoutError: The application was still busy when the timeout ran out.
        """
        self._session.wait_for_idle(timeout=timeout, quiet_ms=quiet_ms)

    def on(self, event: str, callback: Callable[[dict[str, Any]], None]) -> None:
        """Be told of something that happens in the application.

        The callback runs on the transport's reader thread, so it should hand work off rather
        than block or call back into the driver.

        Args:
            event: ``"window.opened"`` or ``"window.closed"``, for a window that shows or goes, or
                ``"app.about_to_quit"``.
            callback: Called with the event's data: for a window, its ``handle`` and ``title``.

        Raises:
            InvalidArgumentError: There is no such event, so the callback would never be called.
        """
        if event not in EVENTS:
            raise InvalidArgumentError(f"there is no event {event!r}; there are "
                                       + ", ".join(map(repr, sorted(EVENTS))))
        self._session.transport.on(event, callback)

    # ------------------------------------------------------------------ lifecycle
    def close(self, *, timeout: float = 5.0) -> int:
        """Ask the application to quit, then terminate it if it does not.

        An application that quits is given ``timeout`` seconds for it, to save its settings and
        whatever else it does at the end. One that will not quit is terminated at once: a window
        refused to close, or asks something first, such as whether to save changes. Answer that
        before closing the application if the answer matters.

        A child from ``attach_child()`` is asked to quit and no more. An application that
        ``LiberaQt.connect()`` attached to is left running, since it was not started here.

        Idempotent, and never raises: it is normal for the socket to drop while the application
        is on its way out.

        Args:
            timeout: Seconds to allow for a graceful exit before terminating.

        Returns:
            The process exit code, which is the application's own when it quit by itself, or 0
            when we did not own the process.
        """
        if self._closed:
            return 0
        self._closed = True
        deadline = time.monotonic() + timeout
        quitting = (self._process is not None or self._child) and self._quit(timeout)
        self._session.transport.close()
        if self._process is None:
            return 0
        if quitting:
            self._process.wait(deadline - time.monotonic())
        return self._process.terminate(timeout=timeout)

    def _quit(self, timeout: float) -> bool:
        """Ask the application to quit.

        Args:
            timeout: Seconds to wait for its answer.

        Returns:
            Whether it is going to.
        """
        transport = self._session.transport
        if not transport.is_connected:
            return transport.was_dropped        # and on its way already, or nobody can ask it
        try:
            reply = transport.call(Cmd.QUIT, {"force": False}, timeout=timeout)
        except ConnectionLostError:
            return True                 # it was gone before it could answer
        except LiberaQtError:
            return False
        return (reply or {}).get("quitting", True)      # agents up to 0.1.0.dev8 do not say

    def kill(self) -> int:
        """Terminate the application immediately, without asking it to quit.

        For a hung application that will not respond to ``close()``. Whatever the application was
        writing stays half written. On Linux that can be the lock on its settings file, which then
        keeps the next one waiting for up to 30 seconds.

        Returns:
            The process exit code, or 0 when we did not own the process.
        """
        self._closed = True
        self._session.transport.close()
        if self._process is not None:
            return self._process.kill()
        return 0

    def __enter__(self) -> Application:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def __repr__(self) -> str:
        return f"<Application pid={self.pid} qt={self.qt_version}>"
