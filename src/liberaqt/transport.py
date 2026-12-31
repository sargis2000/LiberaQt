# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""Newline-delimited JSON over a loopback TCP socket.

One background reader thread demultiplexes responses (correlated by ``id``) from unsolicited
events. ``call()`` blocks the calling thread on a per-request Event, so the public API stays
synchronous while the wire protocol stays async.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import socket
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

from .errors import (
    ConnectionLostError,
    LiberaQtError,
    ProtocolError,
    TimeoutError,
    from_agent_error,
)
from .protocol import PROTOCOL_VERSION, Event

#: A string longer than this is replaced in the *recorded* history (never on the wire).
ELIDE_OVER = 2048

#: Likewise a list longer than this keeps only its first items. Without it a single
#: ``to_records()`` on Qt Assistant's index -- 34,517 rows of short strings, which the string
#: limit never touches -- held about a megabyte in every history slot it occupied.
ELIDE_ITEMS = 50


def _elide_large(value: Any) -> Any:
    """A copy of a message with every oversized string replaced by its length.

    A failure trace carried the screenshot a second time, as 126 KB of base64 inside the
    ``screen.grab`` response, beside the PNG that was already written next to it. Only the copy
    kept for diagnostics is trimmed; what is sent and received is untouched.

    Args:
        value: A decoded JSON value.

    Returns:
        The same structure, with long strings elided.
    """
    if isinstance(value, str):
        return value if len(value) <= ELIDE_OVER else f"<{len(value)} chars elided>"
    if isinstance(value, dict):
        return {k: _elide_large(v) for k, v in value.items()}
    if isinstance(value, list):
        kept = [_elide_large(v) for v in value[:ELIDE_ITEMS]]
        if len(value) > ELIDE_ITEMS:
            kept.append(f"<{len(value) - ELIDE_ITEMS} more items elided>")
        return kept
    return value


class _Pending:
    __slots__ = ("event", "response", "failure")

    def __init__(self) -> None:
        self.event = threading.Event()
        self.response: dict | None = None
        #: Why the reader stopped before this request was answered.
        self.failure: BaseException | None = None


class Transport:
    """Synchronous request/response client for the liberaqt agent."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0, token: str = "",
                 trace: bool = False):
        self.host = host
        self.port = port
        self.token = token
        self.trace = trace
        self.hello: dict[str, Any] = {}
        #: Whether the application has said that it is quitting. Its connection ends with that, as
        #: it does in a crash, which says nothing.
        self.has_quit = False
        # Attached to failure reports. The first `history_head` messages are kept for good -- the
        # handshake and whatever set up the state under test -- and the rest roll. A plain "last
        # 200" was exactly one default-timeout retry loop (5 s / 50 ms x request+response), so a
        # timeout failure evicted everything except 200 identical polls.
        self.history: list[dict] = []
        self.history_limit = 400
        self.history_head = 50

        self._sock: socket.socket | None = None
        self._ids = itertools.count(1)
        self._pending: dict[int, _Pending] = {}
        self._lock = threading.Lock()
        self._reader: threading.Thread | None = None
        self._closed = threading.Event()
        self._listeners: dict[str, list[Callable[[dict], None]]] = {}
        self._buffer = b""
        self._failure: BaseException | None = None
        #: What the agent said instead of a greeting, when it turned this client away.
        self._refusal: str | None = None

    # ------------------------------------------------------------------ lifecycle

    def connect(self, timeout: float = 10.0) -> dict:
        """Connect to the agent, check protocol versions, and authenticate.

        Retries the connection while the agent finishes starting up, or while it still has a
        client: one that has just left may not have been noticed yet. Then refuses to proceed on
        a protocol mismatch: an agent binary left over from an older install would otherwise fail
        later in a much more confusing way.

        Args:
            timeout: Seconds to allow for all of it. The agent answers from the application's
                event loop, so not while that is busy starting up.

        Returns:
            The agent's hello payload: protocol version, Qt version, process id.

        Raises:
            ConnectionLostError: Nothing accepted a connection or answered in time, or another
                client has the agent.
            ProtocolError: The agent speaks a different protocol version.
        """
        deadline = time.monotonic() + timeout
        while True:
            self._open(deadline)
            try:
                self.hello = self._await_hello(max(deadline - time.monotonic(), 0.1))
                break
            except ConnectionLostError:
                if self._refusal is None or time.monotonic() >= deadline:
                    self.close()        # or the agent keeps this client, and turns others away
                    raise
                time.sleep(0.05)

        if self.hello.get("protocol") != PROTOCOL_VERSION:
            self.close()
            raise ProtocolError(
                f"agent speaks protocol {self.hello.get('protocol')}, "
                f"client speaks {PROTOCOL_VERSION}",
                hint="Run `liberaqt agents install` to refresh the agent binary.",
            )
        self._send({"type": "auth", "token": self.token, "protocol": PROTOCOL_VERSION})
        return self.hello

    def _open(self, deadline: float) -> None:
        """Connect the socket and start reading it.

        Args:
            deadline: When to stop trying, on the monotonic clock. There is always one attempt.

        Raises:
            ConnectionLostError: Nothing accepted a connection by then.
        """
        while True:
            try:
                sock = socket.create_connection((self.host, self.port), timeout=2.0)
                break
            except OSError as exc:               # agent not listening yet
                if time.monotonic() >= deadline:
                    raise ConnectionLostError(
                        f"could not connect to agent at {self.host}:{self.port}: {exc}"
                    ) from exc
                time.sleep(0.05)
        sock.settimeout(None)

        if self._reader is not None:
            self._reader.join(timeout=1.0)       # it ended with the connection before this one
        self._sock, self._buffer = sock, b""
        self._failure = self._refusal = None
        self.has_quit = False
        self._closed.clear()
        self._reader = threading.Thread(target=self._read_loop, name="liberaqt-reader", daemon=True)
        self._reader.start()

    def close(self) -> None:
        """Shut the socket down and stop the reader thread. Safe to call more than once."""
        self._closed.set()
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()

    @property
    def is_connected(self) -> bool:
        """Whether the socket is open and has not been closed."""
        return self._sock is not None and not self._closed.is_set()

    @property
    def was_dropped(self) -> bool:
        """Whether the connection ended at the other end: the application quit, or crashed."""
        return self._sock is not None and self._closed.is_set()

    # ------------------------------------------------------------------ requests

    def call(self, cmd: str, params: dict | None = None, timeout: float = 10.0,
             selector: Any = None) -> Any:
        """Send a command and block until the response arrives.

        Replies are correlated by request id, so several callers can share one connection.

        Args:
            cmd: Protocol command name.
            params: Command parameters.
            timeout: Seconds to wait. The local wait is slightly longer than the value sent to
                the agent, so the agent gets to report its own timeout with context first.
            selector: Selector to attach to any error raised, for a better message.

        Returns:
            The command's result payload.

        Raises:
            ConnectionLostError: The socket is not open, or dropped before the reply arrived: the
                application has quit, or crashed.
            TimeoutError: No reply arrived -- either the AUT's GUI thread is blocked or
                this process is not reading the socket. See :meth:`_timeout_hint`. ``data`` then
                has the command under ``"unanswered"``, and it may be carried out yet.
            LiberaQtError: The agent reported an error, translated to the matching subclass.
        """
        if not self.is_connected:
            raise ConnectionLostError(
                "the application has quit" if self.has_quit else "not connected to an agent",
                data={"failure": repr(self._failure)} if self._failure else None,
            )

        req_id = next(self._ids)
        pending = _Pending()
        with self._lock:
            self._pending[req_id] = pending
        # The reader may have died since the check above, after handing out its failure to
        # everything pending -- which did not yet include this. Nothing would ever answer it.
        if self._closed.is_set():
            with self._lock:
                self._pending.pop(req_id, None)
            raise self._lost(cmd, self._failure)

        message = {
            "id": req_id,
            "cmd": cmd,
            "params": params or {},
            "timeout_ms": int(timeout * 1000),
        }
        self._send(message)

        if not pending.event.wait(timeout + 1.0):
            with self._lock:
                self._pending.pop(req_id, None)
            raise TimeoutError(
                f"no response to {cmd} within {timeout:.1f}s",
                hint=self._timeout_hint(),
                # Tells it from a timeout that the agent reports, which is an answer.
                data={"unanswered": cmd},
            )

        if pending.failure is not None:
            raise self._lost(cmd, pending.failure)
        response = pending.response or {}
        if not response.get("ok", False):
            raise from_agent_error(response.get("error", {}), selector=selector)
        return response.get("result")

    def _lost(self, cmd: str, failure: BaseException | None) -> LiberaQtError:
        """The error for a request the reader stopped before answering.

        A dropped connection is one event, so it is one exception type, whichever way the
        socket reported it: a clean close, or a reset (``WinError 10054``) from a process that
        exited mid-request -- which used to surface as ``LiberaQtError: [internal]`` instead.
        Anything else that stopped the reader is a protocol fault.

        Args:
            cmd: The command that was waiting.
            failure: What stopped the reader.

        Returns:
            The exception to raise, chained to ``failure`` by the caller's ``raise``.
        """
        if self.has_quit:
            error: LiberaQtError = ConnectionLostError(
                f"the application has quit, without an answer to {cmd}")
        elif failure is None or isinstance(failure, (OSError, ConnectionLostError)):
            error = ConnectionLostError(
                f"the connection to the agent was lost while waiting for {cmd}: {failure}"
            )
        else:
            error = ProtocolError(f"the agent's reply to {cmd} could not be read: {failure!r}")
        error.__cause__ = failure
        return error

    def _timeout_hint(self) -> str:
        """Why no reply arrived. Two very different causes look identical from here.

        The obvious one is that the agent never ran the command, because the application's GUI
        thread is blocked. The other is that the reply arrived and *this* process never read it,
        because the reader thread below is not running -- which is what happens under a debugger:
        pydevd suspends every Python thread at a breakpoint, socket readers included.

        Naming only the first sends people hunting through an application that is working
        perfectly, which is exactly what it did. So the hint reports what can be observed rather
        than guessing.

        Returns:
            A hint naming the likely cause.
        """
        if self._reader is None or not self._reader.is_alive():
            return ("This client's reader thread is not running, so no reply can ever be read. "
                    "Was the transport closed?")
        if sys.gettrace() is not None:
            return (
                "A trace function is installed on this thread, so a debugger is probably "
                "attached. pydevd suspends every thread at a breakpoint -- including this "
                "client's socket reader -- so the reply arrives and is never read, and the "
                "application is most likely fine. Set PYDEVD_UNBLOCK_THREADS_TIMEOUT=2 in the "
                "debug configuration, or print from the test body instead of using the debug "
                "console. Failing that, the AUT's GUI thread may be blocked by a modal loop."
            )
        return "The GUI thread is probably blocked. Check for a modal loop in the AUT."

    def on(self, event_name: str, callback: Callable[[dict], None]) -> None:
        """Register a callback for an agent event.

        Callbacks run on the reader thread, so they must not block or call back into the driver.

        Args:
            event_name: Event name; see :class:`~liberaqt.protocol.Event`.
            callback: Called with the event's data payload.
        """
        self._listeners.setdefault(event_name, []).append(callback)

    # ------------------------------------------------------------------ internals

    def _send(self, message: dict) -> None:
        sock = self._sock
        if sock is None:
            raise ConnectionLostError("socket is closed")
        line = json.dumps(message, separators=(",", ":")).encode("utf-8") + b"\n"
        self._record(message, outgoing=True)
        try:
            sock.sendall(line)
        except OSError as exc:
            raise ConnectionLostError(f"send failed: {exc}") from exc

    def _await_hello(self, timeout: float) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.hello:
                return self.hello
            if self._closed.is_set():
                where = f"the agent at {self.host}:{self.port}"
                if self._refusal is not None:
                    raise ConnectionLostError(
                        f"{where} refused the connection: {self._refusal}",
                        hint="An agent serves one client at a time. End the other one: a test "
                             "run, a script or a `liberaqt inspect` that is still connected.")
                raise ConnectionLostError(
                    f"{where} closed the connection before it said hello",
                    hint="The application is probably exiting.")
            time.sleep(0.01)
        raise ConnectionLostError(
            f"the agent at {self.host}:{self.port} did not answer within {timeout:.0f}s",
            hint="It answers from the application's event loop, so the application is busy or "
                 "blocked. Give one that is slow to start longer: launch(), attach_child() and "
                 "connect() take a timeout.")

    def _read_loop(self) -> None:
        try:
            while not self._closed.is_set():
                sock = self._sock
                if sock is None:
                    return
                chunk = sock.recv(65536)
                if not chunk:
                    raise ConnectionLostError("agent closed the connection")
                self._buffer += chunk
                while b"\n" in self._buffer:
                    raw, self._buffer = self._buffer.split(b"\n", 1)
                    if raw.strip():
                        self._dispatch(json.loads(raw.decode("utf-8")))
        except Exception as exc:                     # noqa: BLE001 - surfaced to callers
            self._failure = exc
            self._closed.set()
            with self._lock:
                pending, self._pending = self._pending, {}
            for p in pending.values():
                p.failure = exc
                p.event.set()
            # An application that is quitting waits for this, to know that it has been heard.
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)

    def _dispatch(self, message: dict) -> None:
        self._record(message, outgoing=False)
        msg_type = message.get("type")
        if msg_type == "hello":
            self.hello = message
            return
        if msg_type == "event":
            if message.get("event") == Event.APP_ABOUT_TO_QUIT:
                self.has_quit = True
            for cb in self._listeners.get(message.get("event", ""), []):
                try:
                    cb(message.get("data", {}))
                except Exception:                    # noqa: BLE001 - listener must not kill reader
                    pass
            return
        req_id = message.get("id")
        if req_id is None:
            if msg_type == "error" and not self.hello:
                self._refusal = str(message.get("message", ""))
            return
        with self._lock:
            pending = self._pending.pop(req_id, None)
        if pending is not None:
            pending.response = message
            pending.event.set()

    def _record(self, message: dict, outgoing: bool) -> None:
        # The history is written to liberaqt-trace/ on failure, which CI uploads as an artifact,
        # and --liberaqt-trace prints it. The per-launch token has no place in either: while an
        # application is still running it is a credential for a remote-code-execution surface.
        if "token" in message:
            message = {**message, "token": "<redacted>"}
        message = _elide_large(message)
        entry = {"dir": ">" if outgoing else "<", "t": time.time(), "msg": message}
        self.history.append(entry)
        excess = len(self.history) - self.history_limit
        if excess > 0:
            # Clamped, or a limit set below the head would never trim at all: the delete would
            # start past the end of the list and the history would grow without bound.
            head = min(self.history_head, self.history_limit // 4)
            del self.history[head:head + excess]
        if self.trace:
            print(f"{entry['dir']} {json.dumps(message)[:400]}")
