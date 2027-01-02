"""Starting applications the way their owners have them, and ending them as they expect.

A kit holds every Qt library, starts by its full path and has one agent made for it. An
application under test has none of that: it is shipped with the libraries it uses itself, often
started by a script, and driven on machines where several agents are installed. Each of these once
ended in "did not report a port", in a process left behind, or in settings half written.

Qt Linguist is the application here. It uses neither Qt Quick nor QtNetwork, it starts quickly,
and unlike Assistant it keeps no database that a copy of it could disturb.
"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from liberaqt import ConnectionLostError, agent_registry
from liberaqt.launcher import pid_alive
from liberaqt.protocol import Cmd
from liberaqt.waits import wait_until

WINDOWS = sys.platform == "win32"
#: Where a shipped application must not find a Qt that this machine happens to have.
NO_OTHER_QT = ({"PATH": os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")}
               if WINDOWS else {"LD_LIBRARY_PATH": ""})


def _libraries_of(file: Path, kit: Path) -> set[Path]:
    """The libraries of a Qt kit that one of its files uses, directly or through another."""
    if not WINDOWS:
        out = subprocess.run(["ldd", str(file)], capture_output=True, text=True, timeout=30,
                             env={**os.environ, "LD_LIBRARY_PATH": str(kit / "lib")}).stdout
        used = [Path(path) for path in re.findall(r"=> (/\S+)", out)]
        return {path for path in used if path.parent == kit / "lib"}
    found: set[Path] = set()
    queue = [file]
    while queue:
        for name in agent_registry._pe_imported_dlls(queue.pop().read_bytes()):
            library = kit / "bin" / name
            if library.is_file() and library not in found:
                found.add(library)
                queue.append(library)
    return found


def _platform_plugins(kit: Path) -> list[Path]:
    """The plugins an application is shipped with, to have windows in this session."""
    plugins = kit / "plugins"
    if WINDOWS:
        return [plugins / "platforms" / "qwindows.dll"]
    names = ["platforms/libqxcb.so", "platforms/libqoffscreen.so"]
    if os.environ.get("WAYLAND_DISPLAY"):           # there may be no X server beside it
        names += ["platforms/libqwayland-generic.so", "platforms/libqwayland.so",
                  "wayland-shell-integration/libxdg-shell.so"]
    return [plugins / name for name in names if (plugins / name).is_file()]


@pytest.fixture
def ship(qt_tool, tmp_path):
    """Copy a Qt tool with the libraries it uses itself, and no others.

    That is what ``windeployqt`` and its Linux relatives make. Returns a callable that takes
    names, copies the first of them that this kit has and that does not use the library
    ``without``, and returns the path of the copy.
    """
    linguist = qt_tool("linguist")
    kit = linguist.parent.parent
    if not list((kit / ("bin" if WINDOWS else "lib")).glob("*Qt*Core.*")):
        pytest.skip(f"{linguist} is not in a Qt kit of its own, so it cannot be copied out of one")

    def make(*names: str, without: str | None = None) -> Path:
        for tool in (linguist.with_stem(name) for name in names):
            files = [tool, *_platform_plugins(kit)]
            if not tool.is_file():
                continue
            used = {library for file in files for library in _libraries_of(file, kit)}
            if without is None or not [library for library in used if without in library.name]:
                break
        else:
            pytest.skip(f"this Qt kit has no {' and no '.join(names)}"
                        + (f" without {without}" if without else ""))
        for file in {*files, *used}:
            place = file.relative_to(kit)
            if WINDOWS and place.parts[0] == "plugins":
                place = Path("bin", *place.parts[1:])       # beside the program, as shipped there
            (tmp_path / place).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(file, tmp_path / place)
        return tmp_path / tool.relative_to(kit)

    return make


def _about_qt(app) -> str:
    """What the About Qt window says: a menu clicked open, a window waited for and closed."""
    main = next(w for w in app.windows if w.title.startswith("Qt Linguist"))
    with app.expect_opened(timeout=15.0) as opened:
        main.menu("Help > About Qt").trigger()
    window = opened.value.window
    try:
        return " ".join(label.text for label in window.locator("QLabel").all())
    finally:
        window.close()


# ------------------------------------------------------------------ what the application brings


def test_an_application_is_driven_with_no_library_but_its_own(ship, driver):
    """The agent needs what a widgets application has loaded itself, and nothing besides.

    One that needed QtNetwork and Qt Quick was dropped in silence. Where Linux had a QtNetwork of
    another Qt version to offer, it was worse: Qt ended the application, for mixing the two.
    """
    copy = ship("linguist")
    if list(copy.parent.parent.rglob("*Qt6Quick*")):
        pytest.skip("this Qt's Linguist uses Qt Quick itself, as it does since Qt 6.10")
    assert not list(copy.parent.parent.rglob("*Qt?Network*")), "control: it uses QtNetwork"

    app = driver.launch(str(copy), timeout=60.0, env=NO_OTHER_QT)
    try:
        agent = agent_registry.resolve(str(copy))
        assert app.capabilities["abi_key"] == agent.abi_key + agent_registry.WIDGETS_KEY_SUFFIX
        assert app.capabilities["quick"] is False
        assert "About Qt" in _about_qt(app)
    finally:
        app.close()


def test_a_library_the_agent_misses_is_named(ship):
    """QtWidgets is the one that a program without widgets lacks. Qt says nothing about it.

    A launch that fails explains itself by this. None of Qt's own programs has a window and no
    QtWidgets, so the files are asked, and nothing is started.
    """
    copy = ship("qsb", "balsam", "dumpdoc", "qmltestrunner", without="Widgets")
    agent = agent_registry.resolve(str(copy))
    if not WINDOWS and re.search(r"libQt\dWidgets", subprocess.run(
            ["ldconfig", "-p"], capture_output=True, text=True, check=False).stdout):
        pytest.skip("this system has a QtWidgets of its own to offer")
    missing = agent_registry.load_problems(agent, str(copy), {**os.environ, **NO_OTHER_QT})
    assert len(missing) == 1, missing
    assert re.fullmatch(r"Qt[56]Widgets\.dll is neither beside the application nor on PATH"
                        r"|libQt[56]Widgets\.so\.[56] was not found", missing[0]), missing


def test_an_application_finds_its_qt_where_its_environment_says(qt_tool, driver, tmp_path):
    """One that was just built has no Qt beside it: its Qt is named by a variable.

    That worked by hand and in Qt Creator. LiberaQT said that there is "no agent for Qt 6.?",
    whether the variable was its own or given to ``launch()``.
    """
    linguist = qt_tool("linguist")
    libraries = linguist.parent.parent / ("bin" if WINDOWS else "lib")
    if not list(libraries.glob("*Qt*Core.*")):
        pytest.skip(f"{linguist} is not in a Qt kit of its own, so no variable names its Qt")
    alone = shutil.copy(linguist, tmp_path)
    variable, usual = next(iter(NO_OTHER_QT.items()))
    where = os.pathsep.join(filter(None, [str(libraries), usual]))
    app = driver.launch(alone, env={variable: where}, timeout=90.0)
    assert app.windows
    assert app.close() == 0


# ------------------------------------------------------------------ several agents, one process


def test_one_agent_works_in_a_process_however_many_could(qt_tool, driver):
    """Two of them answered behind one port file, and the older one ended the application.

    Every installed agent is asked for, because a child process may need another one, and Qt takes
    a plugin built against an older minor version of itself. A build's own two plugins both load
    into an application from a kit, so there is always a second one here to stay out of the way.
    """
    linguist = str(qt_tool("linguist"))
    app = driver.launch(linguist, timeout=60.0, env={
        "QT_FORCE_STDERR_LOGGING": "1", "QT_LOGGING_RULES": "liberaqt.agent.debug=true"})
    try:
        assert app.capabilities["abi_key"] == agent_registry.resolve(linguist).abi_key
        wait_until(lambda: any("stays dormant" in line for line in app.logs), timeout=5.0,
                   description=f"the other plugin to stand back; it said {app.logs}")
        assert sum("agent armed" in line for line in app.logs) == 1, app.logs
    finally:
        app.close()


# ------------------------------------------------------------------ started by a script


@pytest.mark.parametrize("waits, end", [(True, "close"), (True, "kill"), (False, "close")],
                         ids=["close", "kill", "close-in-the-background"])
def test_an_application_a_script_started_is_ended_with_it(waits, end, qt_tool, driver, tmp_path):
    """Ending the script alone left the application running, with nobody to close it.

    A script that leaves the application in the background has ended by itself long before, and
    was taken for the application: "exited with code 0 before the agent connected".
    """
    linguist = qt_tool("linguist")
    script = tmp_path / ("start.bat" if WINDOWS else "start.sh")
    if WINDOWS:
        text = f'@"{linguist}" %*\n' if waits else f'@start "" "{linguist}" %*\n'
    else:
        text = f'#!/bin/sh\n"{linguist}" "$@"{"" if waits else " &"}\n'
    script.write_text(text, encoding="utf-8")
    script.chmod(0o755)

    app = driver.launch(str(script), timeout=60.0,
                        qt=agent_registry.detect_qt_version(str(linguist)))
    pid = app.pid
    assert pid != app._process.pid and pid_alive(pid), "control: that is the script, not Linguist"
    assert "About Qt" in _about_qt(app)
    getattr(app, end)()
    wait_until(lambda: not pid_alive(pid), timeout=10.0,
               description=f"Linguist, process {pid}, to be gone")


# ------------------------------------------------------------------ started by something else


def test_an_application_that_something_else_started_can_be_connected_to(qt_tool, driver):
    """By hand, with the variables that docs/INJECTION.md lists, and a port and a token chosen here.

    A wrong token was refused, and nobody was told: connect() returned an application, and the
    first use of that said that it had crashed.
    """
    linguist = str(qt_tool("linguist"))
    agent = agent_registry.resolve(linguist)
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        port = unused.getsockname()[1]
    env = {**os.environ, "QT_PLUGIN_PATH": str(agent.plugin_dir), "LIBERAQT_TOKEN": "mine",
           "QT_QPA_GENERIC_PLUGINS": f"{agent.abi_key},{agent.abi_key}_widgets,liberaqt",
           "LIBERAQT_PORT": str(port)}
    if not WINDOWS:
        env["LD_LIBRARY_PATH"] = str(agent_registry.qt_library_dir(linguist) or "")
    process = subprocess.Popen([linguist], env=env)
    try:
        app = driver.connect(port, token="mine", timeout=60.0)
        assert "About Qt" in _about_qt(app)
        app.close()
        with pytest.raises(ConnectionLostError, match="refused the connection") as refused:
            driver.connect(port, token="somebody else's", timeout=20.0)
        assert "LIBERAQT_TOKEN" in str(refused.value)
        assert driver.connect(port, token="mine", timeout=20.0).windows
        assert process.poll() is None, "it is nobody's to end but its owner's"
    finally:
        process.terminate()
        process.wait(10.0)


# ------------------------------------------------------------------ closed, and asked to


@pytest.mark.parametrize("name", ["linguist", "designer"])
def test_closing_lets_an_application_quit_by_itself(name, qt_tool, driver, tmp_path):
    """It was ended the moment it had agreed to quit, while it was saving its settings.

    On Linux that left the lock of its settings file behind, now and then an empty one, which Qt
    respects for 30 s. The next Designer to save something stood still that long.
    """
    app = driver.launch(str(qt_tool(name)), timeout=90.0,
                        env={} if WINDOWS else {"XDG_CONFIG_HOME": str(tmp_path)})
    app.wait_for_idle(timeout=30.0)
    assert app.close(timeout=30.0) == 0, "it did not end by itself, or not well"
    if not WINDOWS:                     # where the settings are a file, and not the registry
        files = sorted(file.name for file in (tmp_path / "QtProject").iterdir())
        assert f"{name.capitalize()}.conf" in files, f"it saved nothing: {files}"
        assert not [file for file in files if ".lock" in file], files


@pytest.mark.skipif(WINDOWS, reason="Assistant cannot be told there to keep its data elsewhere")
def test_closing_does_what_an_application_does_as_its_window_closes(qt_tool, driver, tmp_path):
    """Assistant writes down its layout then, and with Qt 5 none of its windows was ever closed."""
    env = {name: str(tmp_path) for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME")}
    sizes = []
    for _ in range(2):
        app = driver.launch(str(qt_tool("assistant")), timeout=90.0, env=env)
        app.wait_for_idle(timeout=30.0)
        window = app.window(title="Qt Assistant")
        sizes.append(window.geometry[2:])
        window.resize(777, 555)
        app.wait_for_idle()
        assert app.close(timeout=30.0) == 0
    assert sizes[0] != sizes[1] == (777, 555), sizes


@pytest.mark.parametrize("quit_it", [
    lambda main: main.menu("File > Exit").trigger(),
    lambda main: main.keyboard.press("Ctrl+Q"),
    lambda main: main.close(),
], ids=["menu", "keys", "window"])
def test_quitting_an_application_through_itself_is_no_error(quit_it, qt_tool, driver):
    """Each did what it was to do, and raised ConnectionLostError as if Linguist had crashed."""
    app = driver.launch(str(qt_tool("linguist")), timeout=60.0)
    app.wait_for_idle(timeout=30.0)
    quit_it(next(w for w in app.windows if w.title.startswith("Qt Linguist")))
    wait_until(lambda: not app.is_running, timeout=15.0, description="Linguist to quit")
    assert app.close() == 0


@pytest.fixture
def changed_form(qt_tool, driver):
    """Designer with a new form that has been changed and not saved."""
    app = driver.launch(str(qt_tool("designer")), timeout=90.0)
    form = app.wait_for_window(title="New Form", timeout=60.0)
    form.locator("QPushButton[text='Create']").click()
    main = next(w for w in app.windows if w.title.endswith("Designer"))
    name = main.locator("QDockWidget[windowTitle='Object Inspector'] QTreeView").first.cell(0, 0)
    name.double_click()
    main.keyboard.type("Renamed<Return>")
    wait_until(lambda: name.text == "Renamed", timeout=10.0, description="the form to be renamed")
    return app


def test_closing_does_not_wait_for_a_question_to_be_answered(changed_form):
    """Since Qt 6 an application asks whether to save before it quits, and nobody answers.

    close() waited 11 s for that, with a timeout of 5.
    """
    begun = time.monotonic()
    changed_form.close(timeout=30.0)
    assert time.monotonic() - begun < 10.0
    assert not changed_form.is_running


@pytest.mark.parametrize("how", ["quit", "close"])
def test_a_question_asked_on_quitting_can_be_answered(how, changed_form):
    """The agent stood still while the question was up, so nothing in it could be clicked."""
    if how == "close":
        next(w for w in changed_form.windows if w.title.endswith("Designer")).close()
    else:       # Qt 5 quit without a question, and what had not been saved was gone
        assert not changed_form._session.call(Cmd.QUIT, {"force": False})["quitting"]
    question = next(w for w in changed_form.windows if w.class_name == "QMessageBox")
    # GNOME has its own words for this button.
    question.locator("QPushButton[text~='Discard|Close without Saving']").click()
    wait_until(lambda: not changed_form.is_running, timeout=15.0, description="Designer to quit")
    assert changed_form.close() == 0


# ------------------------------------------------------------------ on a machine with other work


@pytest.fixture
def quiet(qt_tool, driver):
    """Linguist with nothing to do."""
    app = driver.launch(str(qt_tool("linguist")), timeout=60.0)
    app.wait_for_idle(timeout=30.0)
    yield app
    app.close()


@pytest.mark.skipif(WINDOWS, reason="only Linux shares a processor out like this")
def test_a_busy_machine_does_not_make_an_application_busy(quiet):
    """Four programs share its processor, as when a build runs on the same machine.

    The wait for idle kept the application running all the time, so it got its turn like any busy
    program, and every turn came too late for it: "UI did not become idle within 10000 ms" after
    any action at all. In a container limited to a quarter of a processor it did the same.

    It takes 0.06 s now. The 20 s are for a virtual machine whose host is fully loaded as well: it
    cannot tell how long it was kept waiting itself, and needed 2 to 3 s, once more than 5.
    """
    core = {min(os.sched_getaffinity(0))}
    os.sched_setaffinity(quiet.pid, core)
    others = [subprocess.Popen(["sh", "-c", "while :; do :; done"]) for _ in range(4)]
    try:
        for other in others:
            os.sched_setaffinity(other.pid, core)
        for _ in range(5):
            quiet.wait_for_idle(timeout=20.0)
    finally:
        for other in others:
            other.kill()
            other.wait()


@pytest.mark.skipif(WINDOWS, reason="holds the application up with a signal")
def test_an_application_that_stands_still_is_not_idle(quiet):
    """Control: waiting for a processor is the only standstill that does not count."""
    begun = time.monotonic()
    threading.Timer(0.2, os.kill, (quiet.pid, signal.SIGSTOP)).start()
    threading.Timer(0.7, os.kill, (quiet.pid, signal.SIGCONT)).start()
    quiet.wait_for_idle(quiet_ms=1000)
    assert time.monotonic() - begun > 1.6, "the second it is to be quiet for did not start over"


def _tell_windows_of(pid: int, message: int) -> None:
    """Send the windows an application shows a message, as Windows itself would."""
    user32 = ctypes.windll.user32

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def tell(window, _):
        owner = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(ctypes.c_void_p(window), ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(ctypes.c_void_p(window)):
            user32.PostMessageW(ctypes.c_void_p(window), message, 0, 0)
        return True

    user32.EnumWindows(tell, None)


@pytest.mark.skipif(not WINDOWS, reason="takes the focus with a message of Windows")
def test_a_menu_that_another_program_closes_is_opened_again(quiet):
    """Qt closes every menu when another program comes to the front, on Linux as well.

    A user whose menu vanished clicks it open again. LiberaQT waited for it to come back: "a menu
    did not appear after being clicked", now and then, on a desktop where anything else went on.
    With Qt 5.15 the moment chosen here is always too early for it. A newer Qt opens the menu so
    fast that the click on the entry is mostly on its way by then.
    """
    main = next(w for w in quiet.windows if w.title.startswith("Qt Linguist"))
    menu = main.locator("QMenu#menuHelp")
    entries = main.menu("Help").entries()
    gets_focus, loses_focus = 0x0007, 0x0008

    def another_program():
        menu.wait_for_signal("aboutToShow", timeout=5.0)
        _tell_windows_of(quiet.pid, loses_focus)

    for _ in range(5):
        _tell_windows_of(quiet.pid, gets_focus)
        quiet.wait_for_idle()
        thread = threading.Thread(target=another_program)
        thread.start()
        time.sleep(0.05)            # until the agent watches for the signal
        assert main.menu("Help").entries() == entries
        thread.join()
