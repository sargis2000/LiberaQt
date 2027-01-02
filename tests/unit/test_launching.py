# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""Starting a program, saying why it did not start, and ending all of it afterwards.

The programs here are real processes that publish a port as an agent does, so no Qt is needed.
Most of these were found by starting Qt Assistant on Linux the ways a program is started there: by
its name, through a link, and through a script that sets things up first.
"""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from liberaqt import LiberaQt, agent_registry, cli, launcher
from liberaqt.errors import ConnectionLostError, LaunchError, LiberaQtError
from liberaqt.protocol import PROTOCOL_VERSION, Cmd

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX processes and permissions")
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")

PUBLISH = """
import os, pathlib, time
pathlib.Path(os.environ["LIBERAQT_PORT_DIR"], f"{os.getpid()}.port").write_text("4711")
time.sleep(60)
"""

#: An application with an agent in it: it answers every command, and what it does when it is asked
#: to quit is put in place of QUIT.
ANSWERS = """
import json, os, pathlib, socket, sys, time
server = socket.create_server(("127.0.0.1", 0))
port = pathlib.Path(os.environ["LIBERAQT_PORT_DIR"], f"{os.getpid()}.port")
port.write_text(str(server.getsockname()[1]))
connection, _ = server.accept()

def say(**message):
    connection.sendall(json.dumps(message).encode() + b"\\n")

say(type="hello", protocol=PROTOCOL, agent="test", qt="6.7.0", platform="test", pid=os.getpid())
for line in connection.makefile():
    message = json.loads(line)
    if message.get("cmd") == "session.quit":
        QUIT
    elif "cmd" in message:
        say(id=message["id"], ok=True, result={})
time.sleep(60)
""".replace("PROTOCOL", str(PROTOCOL_VERSION))


@pytest.mark.parametrize("written", [None, "just a string\n"])
def test_a_bad_object_map_is_reported_before_anything_is_started(monkeypatch, tmp_path, written):
    """It was read once the application ran, which then was left running with nobody to end it."""
    monkeypatch.setattr(launcher, "launch", lambda *a, **kw: pytest.fail("it was started"))
    path = tmp_path / "objects.yaml"
    if written:
        pytest.importorskip("yaml")
        path.write_text(written, encoding="utf-8")
    with LiberaQt() as lq, pytest.raises(LiberaQtError, match="object map"):
        lq.launch("app.exe", object_map=str(path))


def test_a_qt_version_that_is_a_number_is_refused_by_name():
    """``qt = 6.7`` in a liberaqt.toml ended in "'float' object has no attribute 'split'"."""
    with pytest.raises(TypeError, match="as text, such as '6.10'"):
        launcher.launch(sys.executable, qt=6.7)


@pytest.mark.parametrize("args, message", [
    ("-quiet", r"one entry for each argument: \['-quiet'\]"),
    (Path("a.txt"), r"one entry for each argument: \['a.txt'\]"),
    (["--port", 8080], "is a text, not 8080"),
    ([None], "is a text, not None"),
])
def test_arguments_are_a_list_of_texts(monkeypatch, args, message):
    """``args="-quiet"`` started the application with six arguments of one letter each."""
    monkeypatch.setattr(launcher, "_find_program", lambda *a: pytest.fail("it goes on"))
    with pytest.raises(TypeError, match=message):
        launcher.launch(sys.executable, args)


@pytest.fixture
def asked(tmp_path, monkeypatch):
    """An agent that fits every program. Gives the paths it was asked to fit."""
    build = agent_registry.AgentBuild(qt="6.7", platform_tag="linux-x86_64", compiler="gcc",
                                      root=tmp_path / "agent")
    paths = []

    def resolve(executable, qt=None, env=None):
        paths.append(executable)
        return build

    monkeypatch.setattr(agent_registry, "resolve", resolve)
    monkeypatch.setattr(agent_registry, "qt_library_dir", lambda exe, env=None: None)
    monkeypatch.setattr(agent_registry, "load_problems", lambda *a: [])
    return paths


def _program(tmp_path, code=PUBLISH):
    path = tmp_path / "program.py"
    path.write_text(code, encoding="utf-8")
    return path


def _application(tmp_path, *when_asked_to_quit):
    """A program for :data:`ANSWERS`, with these lines for what it does when asked to quit."""
    return _program(tmp_path, ANSWERS.replace("QUIT", "\n        ".join(when_asked_to_quit)))


def _says(tmp_path, *lines):
    """A program that prints these lines and ends, as an application that cannot start does."""
    text = "\n".join(lines)
    return _program(tmp_path, f"print({text!r})\nraise SystemExit(1)\n")


def _script(tmp_path, program, background=False):
    """A script that starts the real application, as a vendor's launcher does.

    It waits for the application to end, or leaves it in the background and ends itself.
    """
    start = f'"{sys.executable}" "{program}"'
    if sys.platform == "win32":
        path = tmp_path / "start.bat"
        path.write_text(f'@start "" /b {start}\n' if background else f"@{start}\n",
                        encoding="utf-8")
    else:
        path = tmp_path / "start.sh"
        path.write_text(f"#!/bin/sh\n{start} &\n" if background else
                        f"#!/bin/sh\n{start}\necho over\n", encoding="utf-8")
        path.chmod(0o755)
    return path


#: Starts, says so in a file, and never reports a port.
SILENT = """
import os, pathlib, sys, time
pathlib.Path(sys.argv[0]).with_suffix(".pid").write_text(str(os.getpid()))
time.sleep(60)
"""


def _refusal(*args, **kwargs):
    with pytest.raises(LaunchError) as excinfo:
        launcher.launch(*args, **{"timeout": 20.0, **kwargs})
    return str(excinfo.value)


def _wait_until_gone(pid, timeout=5.0):
    deadline = time.monotonic() + timeout
    while launcher.pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    return not launcher.pid_alive(pid)


# ------------------------------------------------------------------ finding the program


@pytest.mark.parametrize("through", ["the environment", "env="])
def test_a_program_is_found_by_its_name_on_path(asked, tmp_path, monkeypatch, through):
    """``launch("assistant")`` was documented, and refused as "no agent for Qt unknown".

    The agent was looked up for a file called ``assistant`` in the working directory.
    """
    folder, name = Path(sys.executable).parent, Path(sys.executable).name
    monkeypatch.chdir(tmp_path)
    if through == "env=":
        monkeypatch.setenv("PATH", str(tmp_path))
        env = {"PATH": str(folder)}
    else:
        monkeypatch.setenv("PATH", str(folder), prepend=os.pathsep)
        env = None
    process = launcher.launch(name, args=[str(_program(tmp_path))], env=env, timeout=20.0)
    process.terminate()
    assert [Path(p) for p in asked] == [folder / name]


@pytest.mark.parametrize("command", [["doctor"], ["agents", "install"]], ids=" ".join)
def test_the_commands_take_a_name_on_path_too(command, tmp_path, monkeypatch, capsys):
    """``launch("designer")`` worked while ``liberaqt doctor designer`` said: file not found."""
    folder, name = Path(sys.executable).parent, Path(sys.executable).name
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LIBERAQT_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("PATH", str(folder), prepend=os.pathsep)
    asked = []

    def inspect(exe, env=None):
        asked.append(Path(exe))
        return agent_registry.BinaryReport(path=Path(exe), linkage="none", reason="has no Qt in it")

    monkeypatch.setattr(agent_registry, "inspect_binary", inspect)
    assert cli.main([*command, name]) != 0
    assert asked and set(asked) == {folder / name}
    assert "has no Qt in it" in capsys.readouterr().out


def test_paths_need_not_be_made_texts_of(asked, tmp_path, monkeypatch):
    process = launcher.launch(Path(sys.executable), [_program(tmp_path)], cwd=tmp_path,
                              timeout=20.0)
    process.terminate()
    assert [Path(p) for p in asked] == [Path(sys.executable)]
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent), prepend=os.pathsep)
    monkeypatch.chdir(tmp_path)
    launcher.launch(Path(Path(sys.executable).name), [_program(tmp_path)], timeout=20.0).terminate()


def test_a_program_that_is_nowhere_is_refused(asked):
    assert "executable not found: no-such-program" in _refusal("no-such-program")


def test_a_folder_is_not_a_program(asked, tmp_path):
    assert "is a folder" in _refusal(str(tmp_path))


@posix_only
def test_a_file_that_may_not_be_executed_is_refused_with_the_cure(asked, tmp_path):
    """A download and a CI artifact both lose the permission. It was a bare PermissionError."""
    program = tmp_path / "app"
    program.write_bytes(b"\x7fELF")
    message = _refusal(str(program))
    assert "is not executable" in message and f'chmod +x "{program}"' in message


@posix_only
def test_a_file_the_system_cannot_run_is_a_launch_error(asked, tmp_path):
    program = tmp_path / "app"
    program.write_bytes(b"\x7fELF, but not really")
    program.chmod(0o755)
    assert "could not be started" in _refusal(str(program))


# ------------------------------------------------------------------ why it did not start


def test_what_the_application_said_before_it_ended_is_in_the_error(asked, tmp_path):
    """Its own last words name the cause. They were only in ``exc.data``, which nothing prints."""
    program = _program(tmp_path, "print('no licence server at port 1702')\nraise SystemExit(3)\n")
    message = _refusal(sys.executable, args=[str(program)])
    assert "the application exited with code 3 before the agent connected" in message
    assert "no licence server at port 1702" in message


@posix_only
def test_an_application_that_was_killed_names_the_signal(asked, tmp_path):
    program = _program(tmp_path, "import os, signal\nos.kill(os.getpid(), signal.SIGABRT)\n")
    assert "was ended by SIGABRT" in _refusal(sys.executable, args=[str(program)])


def test_a_machine_without_a_display_gets_the_way_around_it(asked, tmp_path):
    """The usual first failure on a Linux server, in the words Qt 6.7 prints there."""
    program = _says(tmp_path, "qt.qpa.xcb: could not connect to display ",
                    'qt.qpa.plugin: Could not load the Qt platform plugin "xcb" in "" even though '
                    "it was found.")
    message = _refusal(sys.executable, args=[str(program)])
    assert "--liberaqt-headless" in message and "xvfb-run" in message


@pytest.mark.parametrize("plugin, advice, wrong", [
    ("offscreen", "under a virtual display instead: xvfb-run", "--liberaqt-headless"),
    ("wayland", "Set QT_QPA_PLATFORM to one that it has", "xvfb-run")])
def test_a_platform_plugin_the_application_does_not_ship_is_named(asked, tmp_path, plugin, advice,
                                                                  wrong):
    """A deployed application often has the xcb one only, and headless=True needs another.

    It was told that Qt had found no display, and to launch with headless=True.
    """
    program = _says(tmp_path, "qt.qpa.plugin: Could not find the Qt platform plugin "
                              f'"{plugin}" in ""',
                    "This application failed to start because no Qt platform plugin could be "
                    "initialized. Reinstalling the application may fix this problem.",
                    "Available platform plugins are: xcb.")
    message = _refusal(sys.executable, args=[str(program)])
    assert f"does not ship Qt's {plugin} platform plugin" in message and advice in message
    assert wrong not in message


def test_a_platform_plugin_that_lacks_a_library_is_named(asked, tmp_path):
    """Qt 6.5 and later want libxcb-cursor0 for X11, which a fresh Ubuntu does not have."""
    program = _says(tmp_path, 'qt.qpa.plugin: Could not load the Qt platform plugin "xcb" in "" '
                              "even though it was found.")
    message = _refusal(sys.executable, args=[str(program)])
    assert "a library that Qt's xcb platform plugin needs is missing" in message
    assert "QT_DEBUG_PLUGINS" in message and "--liberaqt-headless" not in message


#: Reports a port that nobody will ever greet on, and ends as Qt 5 ends a Qt Quick application.
REPORTS_AND_ENDS = """
import os, pathlib, socket, sys, time
server = socket.create_server(("127.0.0.1", 0))
folder = pathlib.Path(os.environ["LIBERAQT_PORT_DIR"])
folder.joinpath(f"{os.getpid()}.port").write_text(str(server.getsockname()[1]))
client, _ = server.accept()
print("Failed to create OpenGL context for format QSurfaceFormat(version 2.0)", flush=True)
time.sleep(0.2)
os._exit(134)
"""


def test_an_application_that_ends_before_the_greeting_says_why(asked, tmp_path):
    """Its agent reports while it is still starting, so it can end between the two.

    That read "the agent at 127.0.0.1:40787 closed the connection before it said hello", with the
    reason nowhere. Qt Quick does it in Qt 5, when it finds no OpenGL for its first window.
    """
    program = _program(tmp_path, REPORTS_AND_ENDS)
    # On Windows, the python.exe of a virtual environment starts the real one and waits for it, as a
    # script does, and what is behind a script has no exit code to tell.
    python = getattr(sys, "_base_executable", None) or sys.executable
    with LiberaQt() as lq, pytest.raises(LaunchError) as excinfo:
        lq.launch(python, args=[str(program)], timeout=20.0)
    message = str(excinfo.value)
    assert "the application exited with code 134 before the agent connected" in message
    assert "Failed to create OpenGL context" in message
    assert "QT_QUICK_BACKEND" in message


def test_a_library_the_agent_lacks_is_named(asked, tmp_path, monkeypatch):
    """Qt drops a plugin it cannot load in silence, so this ended as "did not report a port"."""
    monkeypatch.setattr(agent_registry, "load_problems",
                        lambda *a: ["libQt6Widgets.so.6 was not found"])
    message = _refusal(sys.executable, timeout=0.3,
                       args=[str(_program(tmp_path, "import time\ntime.sleep(60)\n"))])
    assert "could not load into the application" in message
    assert "libQt6Widgets.so.6 was not found" in message


@linux_only
def test_an_application_behind_a_script_is_named(asked, tmp_path, monkeypatch):
    """All that is known of a script is that it starts something, so what it started is looked up.

    Such an application often finds its Qt by itself, and the agent then does not.
    """
    application = os.path.realpath(sys.executable)
    monkeypatch.setattr(agent_registry, "qt_library_dir",
                        lambda exe, env=None: Path("/opt/app/lib") if exe == application else None)
    message = _refusal(str(_script(tmp_path, _program(tmp_path, SILENT))), timeout=1.0)
    assert f"start.sh started {application}, from which no agent" in message
    assert "env={'LD_LIBRARY_PATH': '/opt/app/lib'}" in message


@linux_only
def test_a_library_missing_behind_a_script_is_named_too(asked, tmp_path, monkeypatch):
    application = os.path.realpath(sys.executable)
    monkeypatch.setattr(agent_registry, "qt_library_dir",
                        lambda exe, env=None: Path("/opt/app/lib") if exe == application else None)
    monkeypatch.setattr(agent_registry, "load_problems", lambda build, exe, env: (
        [f"libX.so was not found, for {env['LIBERAQT_PORT']}"] if exe == application else []))
    script = _script(tmp_path, _program(tmp_path, SILENT))
    assert "libX.so was not found, for 0" in _refusal(str(script), timeout=1.0)


def test_a_script_that_failed_is_not_waited_for(asked, tmp_path):
    windows = sys.platform == "win32"
    script = tmp_path / ("start.bat" if windows else "start.sh")
    script.write_text("@exit /b 3\n" if windows else "#!/bin/sh\nexit 3\n", encoding="utf-8")
    script.chmod(0o755)
    started = time.monotonic()
    assert "exited with code 3 before the agent connected" in _refusal(str(script), timeout=30.0)
    assert time.monotonic() - started < 10.0


@pytest.mark.parametrize("looks, left", [(1, True), (3, True), (None, False)],
                         ids=["at-once", "at-the-third-look", "never"])
def test_a_program_that_is_just_being_started_counts_as_left_running(monkeypatch, looks, left):
    """Linux shows no environment for a process while it starts its program: measured, 1 ms.

    A look at that moment found nothing that a script had left in the background, and the launch
    failed as "exited with code 0 before the agent connected" while the application was starting.
    """
    seen = []

    def look(token):
        seen.append(token)
        return {4711: {}} if looks and len(seen) >= looks else {}

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(launcher, "_started_with", look)
    ended = SimpleNamespace(returncode=0)
    started = time.monotonic()
    assert launcher._hands_over(ended, Path("start.sh"), "token") is left
    assert time.monotonic() - started < 2.0, "a script that left nothing is said to be over soon"


# ------------------------------------------------------------------ what it is started with


def _started_with(monkeypatch, tmp_path, variable, given, qt="6.7", **options):
    """What an application finds in one variable, with this environment and an agent for ``qt``."""
    for name in ("DISPLAY", "WAYLAND_DISPLAY", "XDG_SESSION_TYPE", "QT_QPA_PLATFORM",
                 "QT_QUICK_BACKEND"):
        monkeypatch.delenv(name, raising=False)
    build = agent_registry.AgentBuild(qt=qt, platform_tag="linux-x86_64", compiler="gcc",
                                      root=tmp_path / "agent")
    monkeypatch.setattr(agent_registry, "resolve", lambda executable, qt=None, env=None: build)
    say = f"import os\nprint(os.environ.get('{variable}'), flush=True)\n"
    program = _program(tmp_path, say + PUBLISH)
    process = launcher.launch(sys.executable, args=[str(program)], env=given, timeout=20.0,
                              **options)
    process.terminate()
    return process.log_lines[0]


@pytest.mark.skipif(sys.platform.startswith("linux"), reason="it works on Linux")
def test_headless_is_refused_elsewhere_before_anything_else(tmp_path, monkeypatch):
    """The refusal came after the search for an agent, and left an empty folder behind."""
    monkeypatch.setattr(launcher.tempfile, "mkdtemp", lambda **_: pytest.fail("made a folder"))
    with pytest.raises(LaunchError, match="headless mode is only supported on Linux"):
        launcher.launch(sys.executable, headless=True)


@linux_only
@pytest.mark.parametrize("given, platform", [
    ({"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}, "xcb;wayland"),
    ({"XDG_SESSION_TYPE": "wayland", "DISPLAY": ":0"}, "xcb;wayland"),
    ({"WAYLAND_DISPLAY": "wayland-0"}, "None"),
    ({"DISPLAY": ":0"}, "None"),
    ({"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0", "QT_QPA_PLATFORM": "wayland"}, "wayland"),
], ids=["both", "session-type", "wayland-only", "x11-only", "asked-for"])
def test_on_a_wayland_desktop_the_application_is_started_on_x11(asked, tmp_path, monkeypatch,
                                                                given, platform):
    """Qt 6 takes Wayland there, where a window does not know its place or that it is minimized.

    It also means that `xvfb-run` works on such a desktop, whose applications otherwise ignore the
    virtual display.
    """
    assert _started_with(monkeypatch, tmp_path, "QT_QPA_PLATFORM", given) == platform


@linux_only
def test_headless_beats_the_desktop(asked, tmp_path, monkeypatch):
    desktop = {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}
    assert _started_with(monkeypatch, tmp_path, "QT_QPA_PLATFORM", desktop,
                         headless=True) == "offscreen"


@pytest.mark.parametrize("given, scaling", [({}, "0"), ({"QT_ENABLE_HIGHDPI_SCALING": "1"}, "1")],
                         ids=["by-itself", "on-request"])
def test_qt_scales_to_the_screen_only_on_request(asked, tmp_path, monkeypatch, given, scaling):
    """A suite may count on finding the application the same whatever the screen is set to."""
    monkeypatch.delenv("QT_ENABLE_HIGHDPI_SCALING", raising=False)
    assert _started_with(monkeypatch, tmp_path, "QT_ENABLE_HIGHDPI_SCALING", given) == scaling


@linux_only
@pytest.mark.parametrize("qt, given, software", [
    ("5.15", {"QT_QPA_PLATFORM": "offscreen"}, True),
    ("5.15", {"QT_QPA_PLATFORM": "offscreen", "DISPLAY": ":7"}, False),
    ("5.15", {"DISPLAY": ":7"}, False),
    ("6.7", {"QT_QPA_PLATFORM": "offscreen"}, False),
], ids=["no-display", "a-display", "not-offscreen", "qt6"])
def test_qt_quick_draws_without_opengl_where_qt_5_has_none(asked, tmp_path, monkeypatch, qt, given,
                                                           software):
    """Qt 5's offscreen platform has OpenGL from an X display only.

    Qt Quick ends the application without it. Qt 6 draws in software by itself then.
    """
    found = _started_with(monkeypatch, tmp_path, "QT_QUICK_BACKEND", given, qt=qt)
    assert found == ("software" if software else "None")


# ------------------------------------------------------------------ ending it


@pytest.mark.parametrize("background", [False, True], ids=["waited-for", "in-the-background"])
@pytest.mark.parametrize("how", ["terminate", "kill"])
def test_ending_a_script_ends_the_application_it_started(asked, tmp_path, how, background):
    """Only the script was ended, and the application stayed behind with nobody to close it.

    A script that leaves it in the background ends at once, which was taken for the application
    itself: "exited with code 0 before the agent connected", with the application running.
    """
    process = launcher.launch(str(_script(tmp_path, _program(tmp_path), background)), timeout=20.0)
    assert process.agent_pid != process.popen.pid
    if background:
        process.popen.wait(timeout=5.0)
    assert process.is_running
    getattr(process, how)()
    assert _wait_until_gone(process.agent_pid)
    assert process.popen.poll() is not None
    assert not process.is_running


@pytest.mark.parametrize("background", [False, True], ids=["waited-for", "in-the-background"])
def test_a_launch_that_fails_leaves_nothing_running(asked, tmp_path, background):
    """Each failed launch through a script left one more application behind."""
    if background and not sys.platform.startswith("linux"):
        pytest.skip("only Linux says what a script that has ended started")
    program = _program(tmp_path, SILENT)
    message = _refusal(str(_script(tmp_path, program, background)), timeout=2.0)
    assert "did not report a port within 2s" in message
    assert ("start.sh exited with code 0" in message) is background
    assert _wait_until_gone(int(program.with_suffix(".pid").read_text()))


GOES = 'say(id=message["id"], ok=True, result={"quitting": True})'
STAYS = 'say(id=message["id"], ok=True, result={"quitting": False})'
OLDER = 'say(id=message["id"], ok=True, result={})'       # an agent that does not say which


@pytest.mark.parametrize("answer", [GOES, OLDER], ids=["says-so", "an-older-agent"])
def test_an_application_that_quits_is_given_the_time_for_it(asked, tmp_path, answer):
    """It was ended the moment it had agreed to quit, in the middle of saving its settings.

    Measured with Linguist on Linux: it never once saved them, and left the lock of the file
    behind each time. Qt cannot tell whose an empty lock is, so the next application to save
    something there was frozen for up to half a minute.
    """
    saved = tmp_path / "saved"
    program = _application(tmp_path, answer, "time.sleep(0.7)",
                           f"pathlib.Path({str(saved)!r}).touch()", "sys.exit(3)")
    with LiberaQt() as lq:
        app = lq.launch(sys.executable, args=[str(program)], timeout=20.0)
        assert app.close() == 3, "its own exit code"
    assert saved.exists()


@pytest.mark.parametrize("reply, wait, least, most", [
    ([STAYS], 30.0, 0.0, 5.0),
    ([GOES], 1.0, 1.0, 5.0),
    (["pass"], 1.0, 1.0, 5.0),
], ids=["it-refuses", "it-only-says-so", "it-does-not-answer"])
def test_an_application_that_does_not_quit_is_ended(asked, tmp_path, reply, wait, least, most):
    """At once when it refuses, and otherwise when its time is over.

    With something unsaved, a Qt 6 application asks before it quits. close() waited 11 s for an
    answer then, whatever it was given.
    """
    with LiberaQt() as lq:
        app = lq.launch(sys.executable, args=[str(_application(tmp_path, *reply))], timeout=20.0)
        begun = time.monotonic()
        assert app.close(timeout=wait) != 0
        assert least <= time.monotonic() - begun < most
        assert not app.is_running


@pytest.mark.parametrize("news", [["say(type='event', event='app.about_to_quit', data={})"], []],
                         ids=["it-quit", "it-crashed"])
def test_an_application_that_ends_by_itself_is_given_the_time_for_it(asked, tmp_path, news):
    """After Ctrl+Q, close() found no connection and ended Assistant in the middle of quitting.

    The exit code is the application's own as well when it crashed, and not the one for ending it.
    """
    saved = tmp_path / "saved"
    program = _application(tmp_path, *news, "connection.shutdown(socket.SHUT_RDWR)",
                           "time.sleep(0.7)", f"pathlib.Path({str(saved)!r}).touch()",
                           "sys.exit(3)")
    with LiberaQt() as lq:
        app = lq.launch(sys.executable, args=[str(program)], timeout=20.0)
        with pytest.raises(ConnectionLostError):
            app._session.call(Cmd.QUIT)
        assert app.close() == 3
    assert saved.exists()


def test_closing_ends_an_application_nobody_is_connected_to(asked, tmp_path):
    """It cannot be asked, so there is nothing to wait for."""
    with LiberaQt() as lq:
        app = lq.launch(sys.executable, args=[str(_application(tmp_path, GOES))], timeout=20.0)
        app._session.transport.close()
        begun = time.monotonic()
        app.close(timeout=30.0)
        assert time.monotonic() - begun < 5.0
        assert not app.is_running


def test_an_application_that_was_only_connected_to_is_left_running(asked, tmp_path):
    """connect() says so, and close() asked it to quit all the same."""
    left = tmp_path / "asked"
    program = _application(tmp_path, f"pathlib.Path({str(left)!r}).touch()", GOES, "sys.exit(0)")
    process = launcher.launch(sys.executable, args=[str(program)], timeout=20.0)
    try:
        with LiberaQt() as lq:
            assert lq.connect(process.port, token=process.token).close() == 0
        time.sleep(0.5)
        assert process.is_running and not left.exists()
    finally:
        process.terminate()


def test_a_child_that_was_attached_to_is_asked_to_quit(asked, tmp_path):
    """The application it belongs to was started here, so nothing else would end it."""
    program = _application(tmp_path, GOES, "sys.exit(0)")
    folder = tmp_path / "parent"
    folder.mkdir()
    parent = _application(folder, GOES, "sys.exit(0)")
    start = f"import subprocess, sys\nsubprocess.Popen([sys.executable, {str(program)!r}])\n"
    parent.write_text(start + parent.read_text(encoding="utf-8"), encoding="utf-8")
    with LiberaQt() as lq:
        app = lq.launch(sys.executable, args=[str(parent)], timeout=20.0)
        child = app.attach_child(timeout=20.0)
        pid = app.child_agents[0].pid
        child.close()
        assert _wait_until_gone(pid)


def test_a_later_process_with_the_same_id_is_left_alone(asked, tmp_path, monkeypatch):
    """The application may be long gone when its script is ended, and its id someone else's."""
    process = launcher.launch(str(_script(tmp_path, _program(tmp_path))), timeout=20.0)
    started = launcher.started_at(process.agent_pid)
    with monkeypatch.context() as later:
        later.setattr(launcher, "started_at", lambda pid: started + 1)
        process.terminate()
    try:
        assert launcher.pid_alive(process.agent_pid)
    finally:
        os.kill(process.agent_pid, signal.SIGTERM)


@posix_only
def test_a_process_that_ended_uncollected_is_not_running(asked):
    """It keeps its id until its parent asks for its exit code, and so was still "running"."""
    ended = subprocess.Popen([sys.executable, "-c", "pass"])
    try:
        assert _wait_until_gone(ended.pid)
    finally:
        ended.wait()
