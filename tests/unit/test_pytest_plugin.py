"""The pytest plugin: configuration precedence, failure diagnostics, and what they contain.

Nothing covered this module before, and a QA pass found four high-severity defects in it that had
been there since the first commit: the command line losing to ``liberaqt.toml``, ``app_session``
failures leaving no evidence at all, a misspelt config key silently skipping a whole suite, and
diagnostics filenames that collided -- or, on Windows, vanished into NTFS alternate data streams.

The configuration tests run real inner pytest sessions through ``pytester``, since precedence is
a property of how pytest, the plugin and the file interact, not of any one function.
"""

import re
import warnings
from pathlib import Path
from types import SimpleNamespace

import pytest

from liberaqt import pytest_plugin
from liberaqt.errors import ConnectionLostError, UnsupportedOperationError
from liberaqt.pytest_plugin import TRACE_DIR, _stem, _write_diagnostics
from liberaqt.transport import Transport

pytest_plugins = ["pytester"]

REPORTS_TIMEOUT = "def test_x(liberaqt_config):\n    print('TIMEOUT', liberaqt_config['timeout'])\n"


def _run(pytester, *args):
    return pytester.runpytest("-s", "-p", "no:cacheprovider", *args)


# ------------------------------------------------------------------ precedence


def test_the_command_line_beats_the_config_file(pytester):
    """The standard CI move: a generous checked-in config, shortened on the command line."""
    pytester.makefile(".toml", liberaqt="[liberaqt]\ntimeout = 10\n")
    pytester.makepyfile(REPORTS_TIMEOUT)
    _run(pytester, "--liberaqt-timeout", "1").stdout.fnmatch_lines(["*TIMEOUT 1.0*"])


def test_the_config_file_beats_the_default(pytester):
    pytester.makefile(".toml", liberaqt="[liberaqt]\ntimeout = 10\n")
    pytester.makepyfile(REPORTS_TIMEOUT)
    _run(pytester).stdout.fnmatch_lines(["*TIMEOUT 10*"])


def test_with_neither_the_default_applies(pytester):
    pytester.makepyfile(REPORTS_TIMEOUT)
    _run(pytester).stdout.fnmatch_lines([f"*TIMEOUT {pytest_plugin.DEFAULT_TIMEOUT}*"])


# ------------------------------------------------------------------ a config that is ignored


def test_an_unknown_key_is_named(pytester):
    """A misspelt `executable` turned a whole live suite into skips, which read as a pass."""
    pytester.makefile(".toml", liberaqt='[liberaqt]\nexecutible = "app.exe"\n')
    pytester.makepyfile(REPORTS_TIMEOUT)
    result = _run(pytester)
    result.stdout.fnmatch_lines(["*unknown key(s) executible*"])


def test_a_tool_section_is_pointed_out(pytester):
    pytester.makefile(".toml", liberaqt='[tool.liberaqt]\nexecutable = "app.exe"\n')
    pytester.makepyfile(REPORTS_TIMEOUT)
    # fnmatch reads [...] as a character class, so the literal brackets are escaped as [[] and []].
    wanted = "*has [[]tool.liberaqt[]]; this file wants [[]liberaqt[]]*"
    _run(pytester).stdout.fnmatch_lines([wanted])


def test_the_skip_names_the_file_it_looked_at(pytester):
    """Identical messages for "no file" and "file without an executable" helped nobody."""
    pytester.makefile(".toml", liberaqt="[liberaqt]\ntimeout = 3\n")
    pytester.makepyfile("def test_x(app):\n    pass\n")
    result = _run(pytester, "-rs")
    result.stdout.fnmatch_lines(["*no `executable` in *liberaqt.toml*"])


def test_a_file_that_is_not_toml_is_named(pytester):
    """It was the parser's own error: a line and a column, and not of which file."""
    pytester.makefile(".toml", liberaqt="[liberaqt]\nexecutable = C:/app.exe\n")
    pytester.makepyfile(REPORTS_TIMEOUT)
    result = _run(pytester)
    result.stdout.fnmatch_lines(["*liberaqt.toml cannot be read: *line 2*"])
    result.assert_outcomes(errors=1)


def test_the_skip_says_when_there_is_no_file_at_all(pytester):
    pytester.makepyfile("def test_x(app):\n    pass\n")
    result = _run(pytester, "-rs")
    result.stdout.fnmatch_lines(["*no *liberaqt.toml, no --liberaqt-exe, no LIBERAQT_EXE*"])


# ------------------------------------------------------------------ the executable path


def test_a_relative_executable_is_relative_to_the_config(tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "app.exe").write_bytes(b"")
    (tmp_path / "liberaqt.toml").write_text('[liberaqt]\nexecutable = "bin/app.exe"\n')
    cfg = pytest_plugin._load_config(tmp_path)
    assert Path(cfg["executable"]) == tmp_path / "bin" / "app.exe"


def test_a_relative_object_map_is_relative_to_the_config(tmp_path):
    (tmp_path / "objects.yaml").write_text("login:\n  ok: QPushButton\n")
    (tmp_path / "liberaqt.toml").write_text('[liberaqt]\nobject_map = "objects.yaml"\n')
    cfg = pytest_plugin._load_config(tmp_path)
    assert Path(cfg["object_map"]) == tmp_path / "objects.yaml"


def test_a_bare_name_is_left_for_path_lookup(tmp_path):
    (tmp_path / "liberaqt.toml").write_text('[liberaqt]\nexecutable = "someapp"\n')
    assert pytest_plugin._load_config(tmp_path)["executable"] == "someapp"


# ------------------------------------------------------------------ diagnostics filenames


@pytest.mark.parametrize("nodeid", [
    "tests/test_a.py::test_x[C:/Qt/6.7.3/mingw_64/bin/assistant.exe]",
    "tests/test_a.py::test_x[a|b]",
    "tests/test_a.py::test_x[<>\"?*]",
])
def test_a_stem_is_safe_on_every_filesystem(nodeid):
    """A `:` in a parametrize id sent the artifacts into an NTFS alternate data stream."""
    stem = _stem(nodeid)
    assert stem
    assert not set(stem) - set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-")


def test_two_tests_with_the_same_name_do_not_collide():
    """The bare test name collided between files, and the second screenshot replaced the first."""
    assert _stem("pkg_a/test_x.py::test_same") != _stem("pkg_b/test_x.py::test_same")


def test_a_very_long_id_is_bounded():
    assert len(_stem("t.py::test[" + "x" * 1000 + "]")) <= 150


def test_long_ids_that_differ_only_at_the_end_do_not_collide():
    """The cap kept the first 150 characters, so a long path pushed out the test name itself.

    Measured on Libero: a test under a deep temporary directory, with pytest's rootdir at a
    drive root, was saved as ``..._test_a_failure_leaves_its_e`` -- a sibling test with the
    same prefix would have overwritten its evidence.
    """
    deep = "Users/someone/AppData/Local/Temp/" + "nested/" * 20 + "test_inner.py::"
    first = _stem(deep + "test_a_failure_leaves_its_evidence")
    second = _stem(deep + "test_a_failure_leaves_its_else")
    assert first != second
    assert first.endswith("test_a_failure_leaves_its_evidence"), first
    assert len(first) <= 150 and len(second) <= 150


def test_a_short_id_keeps_its_readable_stem():
    assert _stem("tests/test_x.py::test_y[a:b]") == "tests_test_x.py_test_y_a_b"


# ------------------------------------------------------------------ what gets captured


class FakeWindow:
    def __init__(self, title="Main", active=False, refuse=None):
        self._cached = {"title": title, "active": active}
        self._refuse = refuse

    def screenshot(self, path):
        if self._refuse:
            raise UnsupportedOperationError(f"[unsupported] {self._refuse}")
        Path(path).write_bytes(b"png of " + self._cached["title"].encode())


class FakeApp:
    """What the agent does: ``screenshot()`` grabs the active window, and raises without one."""

    def __init__(self, pid, closed=False, windows=None, lost=False):
        self.pid = pid
        self._closed = closed
        self._windows = [FakeWindow(active=True)] if windows is None else windows
        self._lost = lost
        self._session = SimpleNamespace(transport=SimpleNamespace(history=[{"pid": pid}]))

    def _check(self):
        if self._lost:
            raise ConnectionLostError("the agent closed the connection")

    @property
    def windows(self):
        self._check()
        return list(self._windows)

    def screenshot(self, path):
        self._check()
        active = [w for w in self._windows if w._cached["active"]]
        if not active:
            raise UnsupportedOperationError("[unsupported] nothing to grab")
        active[0].screenshot(path)


def _item(tmp_path, nodeid="tests/test_a.py::test_x"):
    return SimpleNamespace(config=SimpleNamespace(rootdir=tmp_path), nodeid=nodeid)


def _pictures(tmp_path):
    return {p.name: p.read_bytes() for p in sorted((tmp_path / TRACE_DIR).glob("*.png"))}


def test_every_running_application_is_captured(tmp_path):
    """app_session got nothing, and a second process's failure was reported from the first."""
    driver = SimpleNamespace(_apps=[FakeApp(101), FakeApp(202)])
    _write_diagnostics(_item(tmp_path), driver)
    written = sorted(p.name for p in (tmp_path / TRACE_DIR).iterdir())
    assert any("pid101" in n and n.endswith(".png") for n in written)
    assert any("pid202" in n and n.endswith(".png") for n in written)
    assert sum(n.endswith(".jsonl") for n in written) == 2


def test_a_closed_application_is_skipped(tmp_path):
    driver = SimpleNamespace(_apps=[FakeApp(101, closed=True), FakeApp(202)])
    _write_diagnostics(_item(tmp_path), driver)
    written = [p.name for p in (tmp_path / TRACE_DIR).iterdir()]
    assert written and not any("pid" in n for n in written), "one app running needs no suffix"


def test_a_failed_capture_is_reported_not_swallowed(tmp_path):
    """A silent `except: pass` made a missing screenshot indistinguishable from a passing test."""
    driver = SimpleNamespace(_apps=[FakeApp(101, lost=True)])
    with pytest.warns(UserWarning, match="no screenshot"):
        _write_diagnostics(_item(tmp_path), driver)
    # The protocol log is still worth having when the screenshot is not.
    assert list((tmp_path / TRACE_DIR).glob("*.jsonl"))


def test_an_application_in_the_background_still_gets_its_picture(tmp_path):
    """No window active is the normal state of an application behind another one.

    The plugin asked for the active window, and the agent has none to give. Measured with Qt
    Assistant behind Qt Linguist: ``nothing to grab``, a warning, and no PNG for Assistant at
    all, while ``win.screenshot()`` of the same window returned 1536x864.
    """
    driver = SimpleNamespace(_apps=[FakeApp(101, windows=[FakeWindow("Main")])])
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        _write_diagnostics(_item(tmp_path), driver)
    assert _pictures(tmp_path) == {"tests_test_a.py_test_x.png": b"png of Main"}


def test_every_window_is_captured_not_only_the_active_one(tmp_path):
    """With a dialog open, only the dialog was saved: the window behind it is evidence too."""
    windows = [FakeWindow("Main"), FakeWindow("Save As", active=True)]
    driver = SimpleNamespace(_apps=[FakeApp(101, windows=windows)])
    _write_diagnostics(_item(tmp_path), driver)
    assert _pictures(tmp_path) == {
        "tests_test_a.py_test_x.window1.png": b"png of Main",
        "tests_test_a.py_test_x.window2.png": b"png of Save As",
    }


def test_a_window_that_cannot_be_grabbed_is_named_and_the_rest_are_kept(tmp_path):
    # What an agent built without Qt Quick answers for a Quick window.
    refusal = ("nothing to grab: QQuickWindow is not a widget's window, and this agent was built "
               "without Qt Quick support")
    windows = [FakeWindow("Main"), FakeWindow("", refuse=refusal)]
    driver = SimpleNamespace(_apps=[FakeApp(101, windows=windows)])
    with pytest.warns(UserWarning, match=r"no screenshot of window 2 for .*without Qt Quick"):
        _write_diagnostics(_item(tmp_path), driver)
    assert list(_pictures(tmp_path)) == ["tests_test_a.py_test_x.window1.png"]


def test_a_refused_window_is_named_by_its_title(tmp_path):
    windows = [FakeWindow("Main"), FakeWindow("Save As", refuse="nothing to grab")]
    driver = SimpleNamespace(_apps=[FakeApp(101, windows=windows)])
    with pytest.warns(UserWarning, match=r"no screenshot of window 2 \('Save As'\) for "):
        _write_diagnostics(_item(tmp_path), driver)


def test_an_application_with_no_window_says_so(tmp_path):
    driver = SimpleNamespace(_apps=[FakeApp(101, windows=[])])
    with pytest.warns(UserWarning, match="no screenshot for .*: the application has no visible"):
        _write_diagnostics(_item(tmp_path), driver)
    assert not _pictures(tmp_path)
    assert list((tmp_path / TRACE_DIR).glob("*.jsonl"))


def test_the_previous_runs_evidence_is_cleared_at_start(tmp_path):
    """A green run left the last red run's screenshot in place, indistinguishable from a new one."""
    trace = tmp_path / TRACE_DIR
    trace.mkdir()
    (trace / "old.png").write_bytes(b"png")
    (trace / "old.jsonl").write_text("{}")
    (trace / "notes.txt").write_text("the user's, not ours")

    session = SimpleNamespace(config=SimpleNamespace(rootdir=tmp_path))
    pytest_plugin.pytest_sessionstart(session)

    assert sorted(p.name for p in trace.iterdir()) == ["notes.txt"]


def test_an_xdist_worker_clears_nothing(tmp_path):
    trace = tmp_path / TRACE_DIR
    trace.mkdir()
    (trace / "other_worker.png").write_bytes(b"png")
    session = SimpleNamespace(config=SimpleNamespace(rootdir=tmp_path, workerinput={}))
    pytest_plugin.pytest_sessionstart(session)
    assert (trace / "other_worker.png").exists()


# ------------------------------------------------------------------ between two tests


class SharedApp:
    """An application that several tests use, as far as the plugin has to do with it between them.

    Args:
        held: What :meth:`Session.release_held` raises, or None.
        gone: Whether the application has ended by itself.
    """

    def __init__(self, held=None, gone=False, closed=False):
        self.released = 0
        self._held, self._closed = held, closed
        self._session = self
        self.transport = SimpleNamespace(was_dropped=gone, lost_during="")

    def release_held(self):
        self.released += 1
        if self._held:
            raise self._held


def _after(nodeid, *applications):
    stash = {pytest_plugin._DRIVER: SimpleNamespace(_apps=list(applications))}
    pytest_plugin.pytest_runtest_teardown(
        SimpleNamespace(config=SimpleNamespace(stash=stash), nodeid=nodeid))


def test_a_key_that_a_test_left_down_is_let_go_of_before_the_next_one():
    """A failure between ``down("Shift")`` and ``up`` left it down for every later test."""
    shared, closed = SharedApp(), SharedApp(closed=True)
    _after("test_a.py::test_x", shared, closed)
    assert (shared.released, closed.released) == (1, 0)


def test_a_key_that_cannot_be_let_go_of_is_said_and_fails_nothing():
    stuck = SharedApp(held=UnsupportedOperationError("the agent does not know how"))
    with pytest.warns(UserWarning, match=r"still be held down after test_a\.py::test_x: the agent"):
        _after("test_a.py::test_x", stuck)


def test_the_test_in_which_an_application_went_is_noted_and_no_later_one():
    lost, running = SharedApp(gone=True), SharedApp()
    for nodeid in ("test_a.py::test_x", "test_a.py::test_y"):
        _after(nodeid, lost, running)
    assert lost.transport.lost_during == "test_a.py::test_x"
    assert running.transport.lost_during == ""


def test_a_run_without_an_application_has_nothing_to_do_between_tests():
    pytest_plugin.pytest_runtest_teardown(
        SimpleNamespace(config=SimpleNamespace(stash={}), nodeid="test_a.py::test_x"))


#: Four tests that share one application, which answers every command and crashes at one.
SHARING = """
import json
import socket
import threading

import pytest

from liberaqt.errors import ConnectionLostError
from liberaqt.keyboard import Keyboard
from liberaqt.protocol import PROTOCOL_VERSION


@pytest.fixture(scope="session")
def shared(liberaqt):
    server = socket.create_server(("127.0.0.1", 0))

    def serve():
        connection, _ = server.accept()

        def say(**message):
            connection.sendall(json.dumps(message).encode() + b"\\n")

        say(type="hello", protocol=PROTOCOL_VERSION, agent="test", qt="6.7.0", pid=1)
        for line in connection.makefile():
            message = json.loads(line)
            if message.get("cmd") == "crash":
                return connection.shutdown(socket.SHUT_RDWR)
            if message.get("cmd", "").startswith("input."):
                print("ASKED", message["cmd"], message["params"])
            if "cmd" in message:
                say(id=message["id"], ok=True, result={})

    threading.Thread(target=serve, daemon=True).start()
    return liberaqt.connect(server.getsockname()[1], token="tok", timeout=5)


def test_holds_a_key(shared):
    Keyboard(shared._session).down("Shift")
    raise ValueError("before the key is let go of")


def test_after_it(shared):
    print("NEXT")


def test_crashes_it(shared):
    with pytest.raises(ConnectionLostError):
        shared._session.call("crash")


def test_after_that(shared):
    shared.windows
"""


def test_tests_that_share_an_application_know_what_happened_before_them(pytester):
    """The whole of it, in a real run: a key let go of, and a crash named where it is noticed."""
    pytester.makepyfile(test_a=SHARING)
    result = _run(pytester, "-W", "ignore")
    result.assert_outcomes(passed=2, failed=2)
    result.stdout.fnmatch_lines([
        "*ASKED input.press *Shift*",
        "*ASKED input.release {'all': True}*",
        "*NEXT*",
        "*the application is gone: it has crashed, or something ended it, during "
        "test_a.py::test_crashes_it*",
    ])


# ------------------------------------------------------------------ what the trace contains


def test_the_auth_token_never_reaches_the_trace():
    """liberaqt-trace/ is uploaded by CI; the token is a credential for an RCE surface."""
    transport = Transport(token="s3cret-per-launch-token")
    transport._record({"type": "auth", "token": "s3cret-per-launch-token", "protocol": 1}, True)
    recorded = transport.history[-1]["msg"]
    assert recorded["token"] == "<redacted>"
    assert "s3cret" not in repr(transport.history)


def test_redaction_does_not_touch_what_is_sent():
    """The history gets a copy; the auth message itself must still carry the real token."""
    message = {"type": "auth", "token": "s3cret"}
    Transport(token="s3cret")._record(message, True)
    assert message["token"] == "s3cret"


# ------------------------------------------------------------------ headless, both ways


REPORTS_HEADLESS = (
    "def test_x(liberaqt_config):\n    print('HEADLESS', liberaqt_config['headless'])\n"
)


def test_the_command_line_can_turn_headless_off(pytester):
    """`headless = true` hard-failed every test on Windows, and nothing could switch it off."""
    pytester.makefile(".toml", liberaqt="[liberaqt]\nheadless = true\n")
    pytester.makepyfile(REPORTS_HEADLESS)
    _run(pytester, "--no-liberaqt-headless").stdout.fnmatch_lines(["*HEADLESS False*"])


def test_the_command_line_can_turn_headless_on(pytester):
    pytester.makepyfile(REPORTS_HEADLESS)
    _run(pytester, "--liberaqt-headless").stdout.fnmatch_lines(["*HEADLESS True*"])


def test_every_known_key_is_present_without_a_config_file(pytester):
    """liberaqt_config["input_mode"] raised KeyError whenever there was no liberaqt.toml."""
    pytester.makepyfile(
        "from liberaqt.pytest_plugin import CONFIG_KEYS\n"
        "def test_x(liberaqt_config):\n"
        "    assert CONFIG_KEYS <= set(liberaqt_config), set(liberaqt_config)\n"
        "    assert liberaqt_config['input_mode'] is None\n"
    )
    _run(pytester).assert_outcomes(passed=1)


# ------------------------------------------------------------------ what the history keeps


def test_the_session_prologue_survives_a_long_retry_loop():
    """A default-timeout retry loop is exactly 200 messages; "the last 200" kept nothing else."""
    transport = Transport()
    transport._record({"type": "auth", "protocol": 1}, True)
    transport._record({"id": 1, "cmd": "window.list"}, True)
    for i in range(5000):
        transport._record({"id": 100 + i, "cmd": "object.find"}, True)

    kept = [e["msg"] for e in transport.history]
    assert len(kept) == transport.history_limit
    # The handshake is what makes the rest of a trace readable.
    assert kept[0] == {"type": "auth", "protocol": 1}
    assert kept[1]["cmd"] == "window.list"
    assert kept[-1]["id"] == 100 + 4999, "and the end is still the end"


def test_a_screenshot_is_not_stored_a_second_time():
    """The PNG was already on disk beside the trace, and was 126 KB of base64 inside it too."""
    transport = Transport()
    transport._record({"id": 7, "result": {"png": "A" * 200_000}}, False)
    stored = transport.history[-1]["msg"]["result"]["png"]
    assert stored == "<200000 chars elided>"


def test_a_huge_model_is_bounded():
    """A 34,517-row to_records() is short strings, which the length limit alone never touches."""
    transport = Transport()
    transport._record({"id": 8, "result": {"rows": [{"0": "x"}] * 34_517}}, False)
    rows = transport.history[-1]["msg"]["result"]["rows"]
    assert len(rows) < 100
    assert rows[-1] == "<34467 more items elided>"


def test_elision_never_touches_what_was_received():
    transport = Transport()
    message = {"id": 9, "result": {"png": "A" * 10_000}}
    transport._record(message, False)
    assert len(message["result"]["png"]) == 10_000


def test_a_limit_below_the_head_still_bounds_the_history():
    """With the head larger than the limit, the trim started past the end and never happened."""
    transport = Transport()
    transport.history_limit = 10
    for i in range(500):
        transport._record({"id": i}, True)
    assert len(transport.history) == 10


# ------------------------------------------------------------------ settling after launch


class _SettlingApp:
    def __init__(self, busy=False):
        self.busy = busy
        self.settles = []

    def wait_for_idle(self, timeout=None):
        self.settles.append(timeout)
        if self.busy:
            from liberaqt import IdleTimeoutError
            raise IdleTimeoutError("[timeout] UI did not become idle")


class _Launcher:
    def __init__(self, app):
        self.app = app

    def launch(self, exe, **kwargs):
        return self.app


@pytest.mark.parametrize("busy", [False, True])
def test_a_launched_application_settles_before_the_first_test_uses_it(busy):
    """Libero's agent answers within seconds, then its GUI thread is busy for more than ten.

    The fixtures returned at once, so a test's first command timed out with "the GUI thread is
    probably blocked". They now wait for idle first -- and a still-busy application is handed
    over anyway, since the test may be about exactly that.
    """
    from liberaqt.pytest_plugin import STARTUP_SETTLE, _launch

    app = _SettlingApp(busy=busy)
    assert _launch(_Launcher(app), {"executable": "libero.exe"}, None) is app
    assert app.settles == [STARTUP_SETTLE] and STARTUP_SETTLE >= 30


# ------------------------------------------------------------------ the --liberaqt-exe value


def test_a_separate_exe_value_is_warned_about(pytester):
    """`--liberaqt-exe PATH` roots the whole run in PATH's folder.

    pytest chooses its rootdir before it loads entry-point plugins, so the option is unknown
    then and its value is taken for a test path. Measured on Libero: the run was rooted in
    Libero's install folder, the trace written into it, and the project's ini passed over.
    """
    app = pytester.mkdir("vendor") / "app.exe"
    app.write_text("")
    pytester.makepyfile(test_none="def test_nothing():\n    pass\n")
    result = pytester.runpytest_subprocess("--liberaqt-exe", str(app), "-p", "no:cacheprovider")
    result.stdout.fnmatch_lines(["*--liberaqt-exe=*"])
    assert "vendor" in "\n".join(result.stdout.lines)


def test_the_joined_form_is_not_warned_about(pytester):
    app = pytester.mkdir("vendor") / "app.exe"
    app.write_text("")
    pytester.makepyfile(test_none="def test_nothing():\n    pass\n")
    result = pytester.runpytest_subprocess(f"--liberaqt-exe={app}", "-p", "no:cacheprovider")
    assert not any("--liberaqt-exe=" in line for line in result.stdout.lines), result.stdout.lines


# ------------------------------------------------------------------ what a failure prints

FAILS = '''
import pytest

from liberaqt import expect
from liberaqt.errors import ObjectNotFoundError
from liberaqt.transport import Transport
from liberaqt.waits import TimeoutPolicy
from liberaqt.window import Window


class Session:
    timeouts = TimeoutPolicy(0.1)
    slowmo = 0.0

    def call(self, cmd, params=None, timeout=None, selector=None):
        __tracebackhide__ = True        # as in the package, where the real one is
        raise ObjectNotFoundError(selector)


@pytest.fixture
def win():
    return Window(Session(), "w1")


def save(win):
    win.locator("QPushButton#save").click()


def test_action(win):
    save(win)


def test_assertion(win):
    expect(win.locator("QLabel#status")).to_have_text("Saved")


def test_defect(win):
    win.locator("QLabel").click(position=object())
'''


@pytest.fixture
def failures(pytester):
    pytester.makepyfile(test_fails=FAILS)

    def run(name, *args):
        return _run(pytester, "-q", f"test_fails.py::{name}", *args)
    return run


@pytest.mark.parametrize(("name", "line"), [
    ("test_action", '>       win.locator("QPushButton#save").click()'),
    ("test_assertion", '>       expect(win.locator("QLabel#status")).to_have_text("Saved")'),
])
def test_a_failure_shows_the_test_and_not_the_client(failures, name, line):
    """A click on a missing button printed a hundred lines of locator.py and waits.py first."""
    result = failures(name)
    printed = "\n".join(result.outlines)
    assert line in result.outlines
    assert "no object matched selector" in printed
    assert "locator.py" not in printed and "waits.py" not in printed and "expect.py" not in printed
    # Where an editor puts the failure.
    assert re.search(r"^test_fails\.py:\d+: \w+Error$", printed, re.M)
    assert "locator.py" in "\n".join(failures(name, "--full-trace").outlines)


def test_an_error_that_may_be_a_defect_here_shows_where_it_was_raised(failures):
    printed = "\n".join(failures("test_defect").outlines)
    assert "TypeError" in printed and "locator.py:" in printed
