# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""Session: owns the transport, the timeout policy and the object map.

Everything user-facing (Application, Window, Locator) delegates its wire access here, so there is
exactly one place that knows how to talk to an agent.
"""

from __future__ import annotations

import base64
import contextlib
import os
from collections.abc import ItemsView
from typing import Any

from .errors import (
    ConnectionLostError,
    IdleTimeoutError,
    LiberaQtError,
    LiberaQtTimeoutError,
)
from .protocol import Cmd
from .transport import Transport
from .waits import TimeoutPolicy


class ObjectMap:
    """Symbolic name to selector string, so a UI change is a one-line fix.

    Nested YAML is flattened with dots, so ``login: {submit: ...}`` is reached as
    ``"login.submit"``. Every name and selector is text, the ``yes`` and ``no`` of a message box
    included, which YAML would otherwise read as true and false.

    Args:
        mapping: Nested or flat name-to-selector mapping. Empty when omitted.
    """

    def __init__(self, mapping: dict[str, Any] | None = None):
        self._flat: dict[str, str] = {}
        if mapping:
            self._flatten(mapping, prefix="")

    @classmethod
    def load(cls, path: str | os.PathLike[str] | None) -> ObjectMap:
        """Load an object map from a YAML file.

        Args:
            path: Path to the YAML file. ``None`` returns an empty map, which is the normal case
                for tests that use inline selectors.

        Returns:
            The loaded map. An entry that is not a selector does not stop it from loading;
            ``resolve()`` and ``liberaqt inspect --validate`` say what is wrong with it.

        Raises:
            LiberaQtError: The file is missing, is not YAML, or is not a mapping of names; or
                PyYAML is not installed.
        """
        if not path:
            return cls()
        if not os.path.exists(path):
            raise LiberaQtError(f"object map not found: {path}")
        try:
            import yaml  # noqa: PLC0415 - optional dependency
        except ImportError as exc:
            raise LiberaQtError(
                "object maps need PyYAML", hint="pip install 'liberaqt[yaml]'"
            ) from exc

        class TextLoader(yaml.SafeLoader):
            """Reads every scalar as text, and knows of the others only ``<<``, which merges."""

            yaml_implicit_resolvers = {
                first: [entry for entry in entries if entry[0].endswith(":merge")]
                for first, entries in yaml.SafeLoader.yaml_implicit_resolvers.items()}

        try:
            with open(path, encoding="utf-8") as fh:
                mapping = yaml.load(fh, Loader=TextLoader)
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
            raise LiberaQtError(f"the object map {path} cannot be read: {exc}") from exc
        if mapping is not None and not isinstance(mapping, dict):
            raise LiberaQtError(
                f"the object map {path} does not map names to selectors",
                hint="give each selector a name, as in  save: \"QPushButton#save\"")
        return cls(mapping)

    def _flatten(self, mapping: dict[str, Any], prefix: str) -> None:
        for key, value in mapping.items():
            full = f"{prefix}{key}"
            if isinstance(value, dict):
                self._flatten(value, prefix=f"{full}.")
            else:
                self._flat[full] = value

    def resolve(self, name: str) -> str:
        """Look up the selector for a symbolic name.

        Args:
            name: Dotted name such as ``"login.submit"``.

        Returns:
            The selector string.

        Raises:
            LiberaQtError: No such entry, or one without a selector. The hint lists names sharing
                the same first segment, which catches most typos.
        """
        try:
            selector = self._flat[name]
        except KeyError as exc:
            close = [k for k in self._flat if name.split(".")[0] in k][:5]
            raise LiberaQtError(
                f"'{name}' is not in the object map",
                hint=f"did you mean one of: {close}" if close else "check objects.yaml",
            ) from exc
        if not isinstance(selector, str) or not selector.strip():
            raise LiberaQtError(
                f"'{name}' in the object map is "
                f"{repr(selector) if selector else 'empty'}, not a selector",
                hint="put the selector in quotes: without them, YAML reads  #name  as a comment "
                     "and  [text='OK']  as a list")
        return selector

    def __len__(self) -> int:
        return len(self._flat)

    def items(self) -> ItemsView[str, str]:
        """Iterate over ``(dotted_name, selector)`` pairs.

        Returns:
            A view of the flattened entries.
        """
        return self._flat.items()


class Session:
    """The single place that knows how to talk to an agent.

    Holds the transport, the timeout policy and the object map, so the user-facing classes stay
    free of wire concerns.

    Args:
        transport: Connected transport to the agent.
        object_map: Symbolic names for selectors. Empty when omitted.
        default_timeout: Seconds actions wait by default.
        slowmo: Seconds to sleep before every command, for watching a test run.

    Attributes:
        quiet_ms: What ``wait_for_idle()`` takes for idle unless it is told otherwise.
        holds_input: Whether a key or a mouse button has been pressed to be held.
    """

    def __init__(self, transport: Transport, object_map: ObjectMap | None = None,
                 default_timeout: float = 5.0, slowmo: float = 0.0):
        self.transport = transport
        self.object_map: ObjectMap = object_map or ObjectMap()
        self.timeouts: TimeoutPolicy = TimeoutPolicy(default_timeout)
        self.slowmo = slowmo
        self.quiet_ms = 50
        self.holds_input: bool = False

    @property
    def capabilities(self) -> dict[str, Any]:
        """What the connected agent reports it can do.

        Separate from the protocol version on purpose. ``protocol`` is the strict gate on the
        wire format and a mismatch refuses the connection; this describes features *within* that
        format, which move independently -- an agent registers fewer commands than the client
        knows names for, and Quick support depends on whether Qt Quick was found when it was
        built.

        Returns:
            The capability map: ``commands``, ``quick``, ``abi`` (pointer size) and ``abi_key``
            (the plugin key this build carries, e.g. ``"liberaqt_6_7_64_gnu"``). Empty against an
            agent built before capabilities were reported. An agent built before the key was
            compiled in reports the old pointer-size-only form, ``"liberaqt_64"``.
        """
        return dict(self.transport.hello.get("capabilities") or {})

    @property
    def commands(self) -> frozenset[str]:
        """Command names this agent answers.

        Returns:
            The registered commands, or an empty set if the agent predates capability reporting --
            in which case ``supports()`` cannot tell and answers True.
        """
        return frozenset(self.capabilities.get("commands") or ())

    @property
    def selector_features(self) -> frozenset[str]:
        """Selector features beyond the base grammar that the agent evaluates.

        Returns:
            Names such as ``"has_not"``; empty for an agent that predates reporting them, which
            therefore ignores every one of them.
        """
        return frozenset(self.capabilities.get("selectors") or ())

    def supports(self, cmd: str) -> bool:
        """Whether the agent implements a command.

        Lets a caller check before acting rather than discovering it through an
        ``UnsupportedOperationError``. An older agent that reports no capabilities answers True,
        because "unknown" must not read as "missing" and the call itself still fails cleanly.

        Args:
            cmd: A ``Cmd`` value, e.g. ``"widget.links"``.

        Returns:
            True if the command is available, or if the agent does not say.

        Example:
            Skip work the agent cannot do::

                if session.supports(Cmd.LINKS):
                    links = browser.links()
        """
        known = self.commands
        return True if not known else cmd in known

    @property
    def agent_version(self) -> str:
        """Version of the agent binary, as it reported itself.

        Not compared against the client version: they are released together but installed
        separately, and the compatibility question the client actually enforces is the protocol
        version. This is here for diagnostics.
        """
        return str(self.transport.hello.get("agent") or "")

    def call(self, cmd: str, params: dict[str, Any] | None = None, timeout: float | None = None,
             selector: Any = None) -> Any:
        """Send a command and wait for its reply.

        The wire timeout is deliberately longer than the action timeout: the agent should be the
        one to report a timeout, with the context to explain it, rather than the client giving up
        first and leaving a reply in flight.

        Args:
            cmd: Protocol command name.
            params: Command parameters.
            timeout: Action timeout in seconds. Defaults to the session timeout.
            selector: Selector to attach to any error raised, for a better message.

        Returns:
            The command's result payload.

        Raises:
            LiberaQtError: The agent returned an error, translated to the matching subclass.
        """
        if self.slowmo:
            import time
            time.sleep(self.slowmo)
        return self.transport.call(cmd, params, timeout=self.timeouts.resolve(timeout) + 5.0,
                                   selector=selector)

    def wait_for_idle(self, *, timeout: float | None = None, quiet_ms: int | None = None) -> None:
        """Block until the application has dealt with its events, and keeps up with them.

        Animations that run and network requests that are under way do not count: an application
        that draws or loads something while it answers is idle.

        Args:
            timeout: Seconds to wait. Defaults to the session timeout.
            quiet_ms: For how many milliseconds it has to keep up. Defaults to ``quiet_ms``.

        Raises:
            IdleTimeoutError: The application was still busy when the timeout ran out.
        """
        # The agent takes its idle deadline from `timeout_ms` *in the parameters*, and defaults
        # to 10s when it is absent -- the envelope's timeout only governs how long the client
        # waits for a reply. Without this line every wait_for_idle(timeout=...) was silently
        # capped at ten seconds, which is nowhere near enough for an application that has just
        # been told to do real work.
        params = {"quiet_ms": self.quiet_ms if quiet_ms is None else quiet_ms,
                  "timeout_ms": int(self.timeouts.resolve(timeout) * 1000)}
        try:
            self.call(Cmd.WAIT_IDLE, params, timeout=timeout)
        except LiberaQtTimeoutError as exc:
            raise IdleTimeoutError(str(exc)) from exc

    def release_held(self) -> None:
        """Let go of every key and mouse button that is held down.

        The agent does so when the connection ends. This is for one that several tests share.
        Nothing happens when none is held, or when the application has ended.
        """
        if self.holds_input:
            self.holds_input = False
            with contextlib.suppress(ConnectionLostError):
                self.call(Cmd.RELEASE, {"all": True})

    def grab(self, handle: str | None = None,
             path: str | os.PathLike[str] | None = None) -> bytes:
        """Capture a PNG screenshot.

        Args:
            handle: Object or window to capture. ``None`` captures the active window, and the
                agent refuses when no window of the application is active.
            path: Where to write the image. When omitted, the bytes are only returned.

        Returns:
            The PNG image bytes.
        """
        result = self.call(Cmd.GRAB, {"handle": handle})
        data = base64.b64decode(result.get("png", ""))
        if path:
            with open(path, "wb") as fh:
                fh.write(data)
        return data
