# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""LiberaQT -- modern UI automation for Qt desktop applications.

A small C++ agent is loaded into the application under test through Qt's generic plugin
mechanism, exposing its live ``QObject`` tree over a loopback JSON socket. This package turns
that into locators, assertions and a pytest plugin.

Example:
    ::

        from liberaqt import liberaqt, expect

        with liberaqt() as qd:
            app = qd.launch("./build/myapp")
            win = app.window(title="Login")
            win.locator("QLineEdit#username").fill("sargis")
            win.locator("QPushButton[text='Log in']").click()
            expect(win.locator("QLabel#status")).to_have_text("Welcome, sargis")

No ``sleep()`` is needed anywhere: every action waits for its target to exist, become visible and
become enabled, then waits for the UI to settle afterwards.
"""

from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Iterator, Sequence
from typing import Any

from . import _args, selectors
from .application import Application
from .desktop import Opened, OpenedUrl, Page, UrlCapture, fetch
from .errors import (
    AgentMismatchError,
    AmbiguousSelectorError,
    ConnectionLostError,
    FetchError,
    IdleTimeoutError,
    InvalidArgumentError,
    InvalidSelectorError,
    LaunchError,
    LiberaQtError,
    LiberaQtTimeoutError,
    NotActionableError,
    ObjectNotFoundError,
    ProtocolError,
    SelectorError,
    StaleObjectError,
    UnsupportedOperationError,
)
from .expect import expect
from .locator import Locator
from .protocol import PROTOCOL_VERSION
from .session import ObjectMap, Session
from .transport import Transport
from .window import Window


def _installed_version() -> str:
    """This package's version from its metadata, where the build puts the release tag's.

    An editable install keeps the version it was installed with until ``pip install -e`` runs
    again.
    """
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("liberaqt")
    except PackageNotFoundError:        # a source tree on sys.path that was never installed
        return "0.0"


__version__ = _installed_version()
__all__ = [
    "liberaqt", "LiberaQt", "Application", "Window", "Locator", "expect", "selectors",
    "ObjectMap", "LiberaQtError", "LaunchError", "AgentMismatchError", "ConnectionLostError",
    "ProtocolError", "InvalidArgumentError", "SelectorError", "InvalidSelectorError",
    "ObjectNotFoundError", "AmbiguousSelectorError", "StaleObjectError", "NotActionableError",
    "LiberaQtTimeoutError", "IdleTimeoutError", "FetchError", "OpenedUrl", "Opened", "Page",
    "UrlCapture", "fetch", "UnsupportedOperationError", "PROTOCOL_VERSION", "__version__",
]


class LiberaQt:
    """Entry point. Owns every application it launches and cleans them up on exit.

    Use it as a context manager so a crashed test cannot leave an orphaned application process
    holding a port.

    Attributes:
        default_timeout: Seconds each action waits for its target to become actionable.
        slowmo: Seconds to sleep before every command. Useful for watching a test run.
        trace: Whether to log every protocol message, for debugging the driver itself.
        input_mode: How input reaches the application; see
            ``Application.set_input_mode()``. ``None`` leaves the agent on its own default, which is
            ``"native"``, and costs no round trip.
    """

    def __init__(self, *, default_timeout: float = 5.0, slowmo: float = 0.0, trace: bool = False,
                 input_mode: str | None = None):
        _args.mode(input_mode)
        self.default_timeout: float = default_timeout
        self.slowmo = slowmo
        self.trace = trace
        self.input_mode = input_mode
        self._apps: list[Application] = []

    # ------------------------------------------------------------------ launching
    def launch(self, executable: str | os.PathLike[str],
               args: Sequence[str | os.PathLike[str]] | None = None, *,
               cwd: str | os.PathLike[str] | None = None, env: dict[str, str] | None = None,
               qt: str | None = None, object_map: str | os.PathLike[str] | None = None,
               timeout: float = 30.0, headless: bool = False) -> Application:
        """Start an application with the agent injected, and wait for it to call home.

        Args:
            executable: Path to the application binary, or a name on ``PATH``.
            args: Arguments passed to the application itself, as a list: ``["--lang", "en"]``.
            cwd: Working directory for the new process.
            env: Variables to set for the application, laid over the current environment, e.g.
                ``{"QT_DEBUG_PLUGINS": "1"}``. The injection variables are added on top. Qt does
                not scale the application to the screen unless ``QT_ENABLE_HIGHDPI_SCALING`` is
                ``"1"`` in one of the two.
            qt: Force a Qt version such as ``"6.7"`` instead of detecting it from the binary.
                Needed when the file says nothing about Qt, as a script that starts the real
                application does.
            object_map: Path to a YAML object map, which makes ``Window.obj()`` usable.
            timeout: Seconds to wait for the agent in it to answer.
            headless: Run with the offscreen QPA platform. Linux only.

        Returns:
            A connected ``Application``.

        Raises:
            LaunchError: The executable is missing, exited early, or no agent reported from it.
            AgentMismatchError: No installed agent matches the application's Qt build.
            ConnectionLostError: The application was still too busy starting to answer.
            LiberaQtError: The object map cannot be read. Nothing has been started then.

        Warns:
            UserWarning: The agent came with another release than this client, as after an upgrade
                of the package alone. ``liberaqt agents update`` fetches the one that belongs to it.
        """
        from .launcher import launch as _launch

        names = ObjectMap.load(object_map)
        deadline = time.monotonic() + timeout
        process = _launch(executable, args=args, cwd=cwd, env=env, qt=qt,
                          timeout=timeout, headless=headless)
        transport = Transport(port=process.port, token=process.token, trace=self.trace)
        try:
            transport.connect(timeout=max(deadline - time.monotonic(), 10.0))
        except LiberaQtError as exc:
            ended = process.ended_early()
            process.terminate()
            if ended is not None:
                raise ended from exc
            raise
        session = Session(transport, names, default_timeout=self.default_timeout,
                          slowmo=self.slowmo)
        app = Application(session, process)
        self._register(app)
        return app

    def connect(self, port: int, *, token: str = "",
                object_map: str | os.PathLike[str] | None = None,
                timeout: float = 10.0) -> Application:
        """Attach to an agent that is already listening.

        For an application that something else starts with the agent's variables set, such as a
        debugger. ``docs/INJECTION.md`` lists them in section 1; give ``LIBERAQT_PORT`` a number
        there, and use the same here. The process is not ours, so ``close()`` disconnects and never
        ends it.

        Args:
            port: Loopback port the agent is listening on.
            token: Value of ``LIBERAQT_TOKEN`` the agent was started with.
            object_map: Path to a YAML object map.
            timeout: Seconds to wait for the agent to answer. It cannot while the application is
                busy, as many are while they start.

        Returns:
            A connected ``Application``.

        Raises:
            ConnectionLostError: Nothing is listening, nothing answered in time, or the token was
                rejected.
            LiberaQtError: The object map cannot be read.
        """
        return self._attach(port, token, object_map, timeout, confirm=True)

    def _attach(self, port: int, token: str, object_map: str | os.PathLike[str] | None,
                timeout: float, confirm: bool) -> Application:
        """Connect to an agent, and with ``confirm`` make sure that it took the token."""
        names = ObjectMap.load(object_map)
        deadline = time.monotonic() + timeout
        transport = Transport(port=port, token=token, trace=self.trace)
        transport.connect(timeout=timeout)
        if confirm:
            transport.confirm(max(deadline - time.monotonic(), 0.1))
        session = Session(transport, names, default_timeout=self.default_timeout,
                          slowmo=self.slowmo)
        app = Application(session)
        self._register(app)
        return app

    def _register(self, app: Application) -> None:
        """Track an application for cleanup, and apply the session-wide options to it."""
        self._apps.append(app)
        app._owner = self
        if self.input_mode is not None:
            app.set_input_mode(self.input_mode)

    # ------------------------------------------------------------------ settings
    def set_default_timeout(self, timeout: float) -> None:
        """Change the default action timeout, including for already-launched applications.

        Args:
            timeout: Seconds.
        """
        self.default_timeout = timeout
        for app in self._apps:
            app._session.timeouts.default = timeout

    @contextlib.contextmanager
    def timeout(self, seconds: float) -> Iterator[None]:
        """Temporarily change the default timeout, restoring it on exit.

        Args:
            seconds: Timeout to use inside the block.

        Yields:
            None.
        """
        previous = self.default_timeout
        self.set_default_timeout(seconds)
        try:
            yield
        finally:
            self.set_default_timeout(previous)

    # ------------------------------------------------------------------ lifecycle
    def close(self) -> None:
        """Close every application this instance launched, newest first.

        Never raises: a teardown failure must not mask whatever the test was actually reporting.
        """
        for app in reversed(self._apps):
            try:
                app.close()
            except Exception:  # noqa: BLE001 - teardown must never mask the real failure
                pass
        self._apps.clear()

    def __enter__(self) -> LiberaQt:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


def liberaqt(*, default_timeout: float = 5.0, slowmo: float = 0.0, trace: bool = False,
             input_mode: str | None = None) -> LiberaQt:
    """Construct a ``LiberaQt``.

    A lowercase alias, purely so that ``with liberaqt() as qd:`` reads well at the top of a test.

    Args:
        default_timeout: As for ``LiberaQt``, like the rest.
        slowmo: Seconds to sleep before every command.
        trace: Whether to log every protocol message.
        input_mode: How input reaches the application.

    Returns:
        A new ``LiberaQt``.
    """
    return LiberaQt(default_timeout=default_timeout, slowmo=slowmo, trace=trace,
                    input_mode=input_mode)
