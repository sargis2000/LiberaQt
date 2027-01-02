"""Transport tests against a fake agent -- a plain socket server speaking the protocol."""

import contextlib
import json
import socket
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from liberaqt import LiberaQt
from liberaqt.errors import ConnectionLostError, LiberaQtError, ObjectNotFoundError
from liberaqt.errors import TimeoutError as LiberaQtTimeoutError
from liberaqt.launcher import AgentEndpoint
from liberaqt.protocol import PROTOCOL_VERSION
from liberaqt.transport import Transport
from liberaqt.window import Window


class FakeAgent:
    """Minimal in-process agent: hello, auth, and a scripted response table."""

    def __init__(self, responses=None, events=None):
        self.responses = responses or {}
        self.events = events or []
        self.requests = []
        self._server = socket.socket()
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(1)
        self.port = self._server.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        conn, _ = self._server.accept()
        with conn:
            conn.sendall(json.dumps({
                "type": "hello", "protocol": PROTOCOL_VERSION, "agent": "test",
                "qt": "6.7.0", "platform": "linux", "pid": 1,
            }).encode() + b"\n")
            for event in self.events:
                conn.sendall(json.dumps(event).encode() + b"\n")
            buf = b""
            while True:
                chunk = conn.recv(65536)
                if not chunk:
                    return
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    msg = json.loads(line)
                    if msg.get("type") == "auth":
                        if not self._admits(conn, msg["token"]):
                            return
                        continue
                    self.requests.append(msg)
                    reply = dict(self.responses.get(msg["cmd"],
                                                    {"ok": True, "result": {}}))
                    reply["id"] = msg["id"]
                    conn.sendall(json.dumps(reply).encode() + b"\n")

    def _admits(self, conn, token):
        return True


@pytest.fixture
def agent():
    return FakeAgent()


def test_handshake_reports_agent_metadata(agent):
    t = Transport(port=agent.port, token="tok")
    hello = t.connect()
    assert hello["qt"] == "6.7.0"
    assert hello["protocol"] == PROTOCOL_VERSION
    t.close()


def test_round_trip_call(agent):
    agent.responses["session.ping"] = {"ok": True, "result": {"pong": True}}
    t = Transport(port=agent.port, token="tok")
    t.connect()
    assert t.call("session.ping") == {"pong": True}
    assert agent.requests[0]["cmd"] == "session.ping"
    t.close()


def test_agent_error_becomes_a_typed_exception(agent):
    agent.responses["object.find"] = {
        "ok": False,
        "error": {"code": "not_found", "message": "nope",
                  "data": {"near_misses": [{"class": "QPushButton", "text": "Ok"}]}},
    }
    t = Transport(port=agent.port, token="tok")
    t.connect()
    with pytest.raises(ObjectNotFoundError) as excinfo:
        t.call("object.find", {"selector": {}})
    assert "Ok" in str(excinfo.value)
    t.close()


def test_events_reach_listeners():
    agent = FakeAgent(events=[{"type": "event", "event": "window.opened",
                               "data": {"title": "Login"}}])
    seen = []
    t = Transport(port=agent.port, token="tok")
    t.on("window.opened", seen.append)
    t.connect()
    t.call("session.ping")           # round trip guarantees the event was processed first
    assert seen and seen[0]["title"] == "Login"
    t.close()


def test_call_without_connection_raises():
    t = Transport(port=1, token="tok")
    with pytest.raises(LiberaQtError):
        t.call("session.ping")


def test_long_messages_of_several_threads_stay_whole(agent):
    """One goes out in pieces, and another thread's could end up between two of them."""
    t = Transport(port=agent.port, token="tok")
    t.connect()
    letters = "abcdefgh"
    with ThreadPoolExecutor(len(letters)) as threads:
        list(threads.map(
            lambda letter: t.call("input.type", {"text": letter * 1_000_000}), letters))
    t.close()
    assert sorted(request["params"]["text"][:1] for request in agent.requests) == [*letters]
    assert all(len(set(request["params"]["text"])) == 1 for request in agent.requests)


def test_history_is_bounded(agent):
    t = Transport(port=agent.port, token="tok")
    t.connect()
    t.history_limit = 10
    for _ in range(30):
        t.call("session.ping")
    assert len(t.history) <= 10
    t.close()


# ------------------------------------------------------------------ an application that quits


class QuittingAgent(FakeAgent):
    """Answers what it is asked, and is gone when the client waits for the application to settle.

    ``announced`` is what tells an application that quit from one that crashed.
    """

    def __init__(self, announced: bool):
        self.announced = announced
        self.released = threading.Event()
        super().__init__(responses={
            "object.find": {"ok": True, "result": {"handles": ["w1/b1"]}},
            "object.info": {"ok": True, "result": {"handle": "w1/b1", "class": "QPushButton"}},
        })

    def _serve(self):
        conn, _ = self._server.accept()
        conn.settimeout(5.0)
        conn.sendall(json.dumps({"type": "hello", "protocol": PROTOCOL_VERSION, "agent": "test",
                                 "qt": "6.7.0", "platform": "test", "pid": 1}).encode() + b"\n")
        for line in conn.makefile():
            message = json.loads(line)
            if message.get("type") == "auth":
                continue
            self.requests.append(message)
            if message["cmd"] == "sync.wait_idle":
                break
            reply = self.responses.get(message["cmd"], {"ok": True, "result": {}})
            conn.sendall(json.dumps({**reply, "id": message["id"]}).encode() + b"\n")
        if self.announced:
            conn.sendall(b'{"type": "event", "event": "app.about_to_quit", "data": {}}\n')
        conn.shutdown(socket.SHUT_WR)
        with contextlib.suppress(OSError):
            if not conn.recv(100):
                self.released.set()
        conn.close()


#: Everything that waits for the application to settle after it has done something.
LAST_ACTIONS = {
    "menu": lambda win: win.menu("File > Quit").trigger(),
    "click": lambda win: win.locator("QPushButton[text='Discard']").click(),
    "key": lambda win: win.keyboard.press("Ctrl+Q"),
    "typing": lambda win: win.keyboard.type("<Ctrl+Q>"),
    "mouse": lambda win: win.mouse.click(5, 5),
    "close": lambda win: win.close(),
}


@pytest.fixture
def quitting(request):
    agent = QuittingAgent(announced=request.param)
    with LiberaQt() as lq:
        app = lq.connect(agent.port, token="tok")
        yield agent, app, Window(app._session, "w1")


@pytest.mark.parametrize("quitting", [True], indirect=True, ids=["announced"])
@pytest.mark.parametrize("action", LAST_ACTIONS.values(), ids=LAST_ACTIONS)
def test_an_action_that_makes_the_application_quit_has_worked(quitting, action):
    """File > Quit did what it was clicked for, and raised ConnectionLostError for it."""
    agent, app, win = quitting
    action(win)
    assert agent.requests[-1]["cmd"] == "sync.wait_idle", "control: it was gone after the action"
    with pytest.raises(ConnectionLostError, match="the application has quit"):
        win.keyboard.press("Ctrl+N")
    assert not app.is_running


@pytest.mark.parametrize("quitting", [False], indirect=True, ids=["unannounced"])
@pytest.mark.parametrize("action", LAST_ACTIONS.values(), ids=LAST_ACTIONS)
def test_an_action_that_makes_the_application_crash_has_not(quitting, action):
    """A test whose last click crashes the application would pass."""
    _, _, win = quitting
    with pytest.raises(ConnectionLostError):
        action(win)


@pytest.mark.parametrize("quitting", [True, False], indirect=True,
                         ids=["announced", "unannounced"])
def test_the_client_lets_go_when_the_application_does(quitting):
    """The agent waits for it, to know that its last words have been read.

    Windows takes back what has not been when a connection is closed with a request unread in it.
    """
    agent, _, win = quitting
    with contextlib.suppress(ConnectionLostError):
        win.close()
    assert agent.released.wait(2.0)


# ------------------------------------------------------------------ losing the agent mid-call


class DroppingAgent(FakeAgent):
    """Says hello, then drops the connection on the first request instead of answering.

    ``reset`` aborts it (RST: WinError 10054 on Windows, ECONNRESET elsewhere), which is what a
    process that exits mid-request looks like; otherwise it closes cleanly.
    """

    def __init__(self, reset: bool):
        self.reset = reset
        super().__init__()

    def _serve(self):
        conn, _ = self._server.accept()
        conn.sendall(json.dumps({
            "type": "hello", "protocol": PROTOCOL_VERSION, "agent": "test",
            "qt": "6.7.0", "platform": "linux", "pid": 1,
        }).encode() + b"\n")
        buf = b""
        while b'"cmd"' not in buf:
            chunk = conn.recv(65536)
            if not chunk:
                return
            buf += chunk
        if self.reset:
            conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        conn.close()


@pytest.mark.parametrize("reset", [True, False], ids=["reset", "closed"])
def test_losing_the_agent_mid_call_is_always_connection_lost(reset):
    """One event, one exception type.

    Measured on Libero, clicking OK in a core configurator -- which closes the configurator
    before it can reply: the same click raised ``ConnectionLostError`` on some runs and
    ``LiberaQtError: [internal] [WinError 10054]`` on others, depending on which side of the
    race the reader thread was on. Code catching the first missed the second.
    """
    agent = DroppingAgent(reset=reset)
    t = Transport(port=agent.port, token="tok")
    t.connect()
    with pytest.raises(ConnectionLostError):
        t.call("input.click", {"handle": "o1"}, timeout=5.0)
    t.close()


def test_a_call_racing_a_dead_reader_fails_at_once_rather_than_timing_out(monkeypatch):
    """The reader can die between the connection check and the request being registered.

    The request is then in nobody's pending table, so nothing ever answers it and the caller
    used to sit out its whole timeout before reporting a TimeoutError -- a third exception type
    for the same lost connection.
    """
    t = Transport(port=1, token="tok")

    class AcceptsAnything:
        def sendall(self, data):
            pass

    t._sock = AcceptsAnything()
    t._failure = ConnectionResetError(10054, "reset")
    t._closed.set()
    monkeypatch.setattr(Transport, "is_connected", property(lambda self: True))

    started = time.monotonic()
    with pytest.raises(ConnectionLostError):
        t.call("session.ping", timeout=2.0)
    assert time.monotonic() - started < 1.0


# ------------------------------------------------------------------ an agent that has a client


class BusyAgent(FakeAgent):
    """Turns its first ``refusals`` clients away, as an agent does while it still has one."""

    def __init__(self, refusals: int, says: bytes = b"another client is already connected"):
        self.refusals = refusals
        self.says = says
        super().__init__()

    def _serve(self):
        while self.refusals > 0:
            conn, _ = self._server.accept()
            if self.says:
                conn.sendall(b'{"type":"error","message":"' + self.says + b'"}\n')
            conn.close()
            self.refusals -= 1
        super()._serve()


def test_a_client_that_is_still_leaving_is_waited_for():
    """Reconnecting at once after a disconnect meets an agent that has not noticed it yet.

    Measured on Linux, in one run of six: the answer "another client is already connected" was
    passed over, and five seconds later the client gave up on the greeting, though the agent was
    free by then.
    """
    agent = BusyAgent(refusals=2)
    t = Transport(port=agent.port, token="tok")
    assert t.connect(timeout=5.0)["qt"] == "6.7.0"
    assert t.call("session.ping") == {}
    t.close()


@pytest.mark.parametrize("says, expected", [
    (b"another client is already connected", "another client is already connected"),
    (b"", "closed the connection before"),
], ids=["taken", "gone"])
def test_a_refused_connection_says_why_and_at_once(says, expected):
    """Both used to be "agent never sent a hello banner", after five seconds."""
    agent = BusyAgent(refusals=10_000, says=says)
    t = Transport(port=agent.port, token="tok")
    started = time.monotonic()
    with pytest.raises(ConnectionLostError, match=expected):
        t.connect(timeout=0.5)
    assert time.monotonic() - started < 2.0
    assert not t.is_connected


class GuardedAgent(FakeAgent):
    """Takes one token alone. ``says`` is what a client with another one gets to read."""

    def __init__(self, says=b""):
        self.says = says
        super().__init__()

    def _admits(self, conn, token):
        if token != "right" and self.says:
            conn.sendall(b'{"type":"error","message":"' + self.says + b'"}\n')
        return token == "right"


@pytest.mark.parametrize("says, expected", [
    (b"authentication failed", "refused the connection: authentication failed"),
    # Windows takes back what has not been read when a request is still on its way.
    (b"", "refused the connection: it closed it when it was given the token"),
], ids=["told", "dropped"])
def test_a_wrong_token_is_refused_where_it_is_given(says, expected):
    """connect() returned an application, and the first use of that said that it had crashed."""
    agent = GuardedAgent(says)
    with LiberaQt() as lq:
        with pytest.raises(ConnectionLostError, match=expected) as refused:
            lq.connect(agent.port, token="wrong")
        assert "LIBERAQT_TOKEN" in str(refused.value)
        assert not lq._apps, "nothing is left to close"


def test_a_right_token_is_not():
    agent = GuardedAgent()
    with LiberaQt() as lq:
        assert lq.connect(agent.port, token="right").is_running


class MuteAgent(FakeAgent):
    """Greets, and answers nothing after that: its application is busy starting up."""

    def _admits(self, conn, token):
        while conn.recv(65536):
            pass
        return False


def test_an_application_too_busy_to_answer_is_not_connected_to_for_ever():
    agent = MuteAgent()
    with LiberaQt() as lq:
        with pytest.raises(ConnectionLostError, match="did not answer within"):
            lq.connect(agent.port, timeout=0.1)


def test_a_child_may_be_busy_after_its_greeting(agent):
    """Its token is its parent's, which is right, so there is nothing to wait for."""
    busy = MuteAgent()
    with LiberaQt() as lq:
        app = lq.connect(agent.port)
        started = time.monotonic()
        assert app.attach_child(AgentEndpoint(pid=1, port=busy.port)).is_running
        assert time.monotonic() - started < 1.0


class SlowAgent(FakeAgent):
    """Accepts at once and greets later, as an agent in an application that is starting does."""

    def __init__(self, delay: float):
        self.delay = delay
        super().__init__()

    def _serve(self):
        time.sleep(self.delay)
        with contextlib.suppress(ConnectionError):      # the client has given up meanwhile
            super()._serve()


def test_the_greeting_is_waited_for_as_long_as_was_asked():
    """It was five seconds, whatever the caller allowed, and the system accepts for the agent.

    An application busy for longer between loading the agent and its event loop could therefore
    not be launched at all, not even with ``launch(timeout=120)``.
    """
    agent = SlowAgent(delay=1.0)
    t = Transport(port=agent.port, token="tok")
    started = time.monotonic()
    with pytest.raises(ConnectionLostError, match="did not answer within"):
        t.connect(timeout=0.2)
    assert time.monotonic() - started < 0.9, "it waited past the timeout it was given"
    assert not t.is_connected, "the agent would keep this client, and refuse the next"


def test_a_launch_gives_the_greeting_the_time_that_is_left(monkeypatch):
    allowed = []

    class Process:
        port, token = 1, "tok"

        def ended_early(self):
            return None

        def terminate(self):
            pass

    def connect(self, timeout):
        allowed.append(timeout)
        raise ConnectionLostError("busy")

    monkeypatch.setattr("liberaqt.launcher.launch", lambda *a, **k: Process())
    monkeypatch.setattr(Transport, "connect", connect)
    with LiberaQt() as lq:
        for timeout in (120.0, 1.0):
            with pytest.raises(ConnectionLostError):
                lq.launch("app", timeout=timeout)
    assert allowed == [pytest.approx(120.0, abs=1.0), 10.0]


def test_attaching_gives_the_greeting_the_time_that_was_asked_for(agent, monkeypatch):
    """It was 10 seconds, though a child answers only once it is done starting up.

    Qt Assistant, started for Linguist's manual, needs up to 29 for its first start on a busy
    machine. The hint named launch(timeout=...), which has no part in that.
    """
    allowed = []

    def connect(self, timeout):
        allowed.append(timeout)
        raise ConnectionLostError("busy")

    child = AgentEndpoint(pid=1, port=1)
    with LiberaQt() as lq:
        app = lq.connect(agent.port, token="tok")
        with monkeypatch.context() as busy:
            busy.setattr(Transport, "connect", connect)
            for attach in (lambda: app.attach_child(child, timeout=120.0),
                           lambda: app.attach_child(child, timeout=1.0),
                           lambda: lq.connect(1, timeout=60.0), lambda: lq.connect(1)):
                with pytest.raises(ConnectionLostError):
                    attach()
    assert allowed == [pytest.approx(120.0, abs=1.0), 10.0, 60.0, 10.0]


# ------------------------------------------------------------------ an application that is gone


def test_what_became_of_the_application_is_said_to_whoever_asks_next(agent):
    """It was "not connected; did the application exit?", for a crash and for File > Quit alike.

    Under a fixture that several tests share, the test that is told is not the one it happened in.
    """
    t = Transport(port=agent.port, token="tok")
    with pytest.raises(ConnectionLostError, match="not connected to an agent"):
        t.call("session.ping")
    t.connect()
    t._closed.set()                                 # as the reader does when the socket ends
    with pytest.raises(ConnectionLostError, match="is gone: it has crashed, or something ended it"):
        t.call("session.ping")
    t.lost_during = "test_a.py::test_x"
    with pytest.raises(ConnectionLostError, match=r"ended it, during test_a\.py::test_x"):
        t.call("session.ping")
    t.has_quit = True
    with pytest.raises(ConnectionLostError, match=r"has quit, during test_a\.py::test_x"):
        t.call("session.ping")
    t.close()
    with pytest.raises(ConnectionLostError, match="the application has quit"):
        t.call("session.ping")


# ------------------------------------------------------------------ passwords and the trace


#: The commands that write a text, with a password in it.
WRITING = {
    "input.type_text": {"handle": "o1", "text": "hunter2"},
    "input.set_text": {"handle": "o1", "text": "hunter2"},
    "object.set_property": {"handle": "o1", "name": "text", "value": "hunter2"},
}


def _recorded(transport, cmd):
    return next(entry["msg"] for entry in reversed(transport.history)
                if entry["msg"].get("cmd") == cmd)


@pytest.mark.parametrize("cmd", WRITING)
@pytest.mark.parametrize("answer, shown", [
    ({"ok": True, "result": {}}, True),
    ({"ok": True, "result": {"secret": True}}, False),
    # Nothing says then what kind of field it was, and the text was one that somebody thought of.
    ({"ok": False, "error": {"code": "not_actionable", "message": "it is disabled"}}, False),
], ids=["a field", "a password field", "refused"])
def test_a_text_is_in_the_trace_only_if_it_went_into_no_password_field(agent, cmd, answer, shown):
    """``liberaqt-trace/`` had every password that a failing test had typed, and CI uploads it."""
    agent.responses[cmd] = answer
    t = Transport(port=agent.port, token="tok")
    t.connect()
    with contextlib.suppress(LiberaQtError):
        t.call(cmd, WRITING[cmd])
    assert agent.requests[-1]["params"] == WRITING[cmd], "what is sent has to have it"
    text = _recorded(t, cmd)["params"]["value" if cmd == "object.set_property" else "text"]
    assert text == ("hunter2" if shown else "<withheld>")
    assert ("hunter2" in repr(t.history)) is shown
    t.close()


def test_a_text_that_is_not_answered_for_yet_is_not_in_the_trace(agent):
    t = Transport(port=agent.port, token="tok")
    t._record({"id": 1, "cmd": "input.type_text", "params": {"text": "hunter2"}}, True)
    assert "hunter2" not in repr(t.history)


def test_what_is_read_from_a_password_field_is_not_in_the_trace_either(agent):
    answers = {
        "object.info": {"text": "hunter2", "secret": True, "geometry": [0, 0, 9, 9]},
        "object.get_property": {"value": "hunter2", "exists": True, "secret": True},
        "object.list_properties": {"properties": [
            {"name": "text", "value": "hunter2", "secret": True},
            {"name": "maxLength", "value": 32767}]},
    }
    agent.responses.update({cmd: {"ok": True, "result": result}
                            for cmd, result in answers.items()})
    t = Transport(port=agent.port, token="tok")
    t.connect()
    for cmd, result in answers.items():
        assert t.call(cmd) == result, "a test may read it, and assert about it"
    assert "hunter2" not in repr(t.history)
    assert "32767" in repr(t.history) and "[0, 0, 9, 9]" in repr(t.history), "the rest is there"
    t.close()


def test_a_trace_that_is_printed_shows_a_text_once_it_is_known_to_be_none(agent, capsys):
    """The request is printed as it goes, which is before anybody knows."""
    t = Transport(port=agent.port, token="tok", trace=True)
    t.connect()
    t.call("input.type_text", {"handle": "o1", "text": "Yerevan"})
    agent.responses["input.type_text"] = {"ok": True, "result": {"secret": True}}
    t.call("input.type_text", {"handle": "o2", "text": "hunter2"})
    t.close()
    printed = capsys.readouterr().out
    assert 'the text of 1 was "Yerevan"' in printed
    assert "hunter2" not in printed and printed.count("<withheld>") == 2


def test_an_empty_text_is_no_secret(agent):
    """``clear()`` writes one, and a trace that hides it hides what the test did."""
    agent.responses["input.set_text"] = {"ok": True, "result": {"secret": True}}
    t = Transport(port=agent.port, token="tok")
    t.connect()
    t.call("input.set_text", {"handle": "o1", "text": ""})
    assert _recorded(t, "input.set_text")["params"]["text"] == ""
    t.close()


def test_a_command_without_an_answer_says_that_there_was_none(agent):
    """How an action knows that it was sent, and may be carried out yet: never send it again."""
    t = Transport(port=agent.port, token="tok")
    t.connect()
    agent.responses["input.click"] = {"ok": False, "error": {"code": "timeout", "message": "own"}}
    with pytest.raises(LiberaQtTimeoutError) as reported:
        t.call("input.click", timeout=0)
    assert "unanswered" not in reported.value.data, "the agent did answer: with a timeout"

    t._dispatch = lambda message: None              # the reply arrives, and nobody hears it
    with pytest.raises(LiberaQtTimeoutError) as silent:
        t.call("input.click", timeout=0)
    assert silent.value.data["unanswered"] == "input.click"
    t.close()
