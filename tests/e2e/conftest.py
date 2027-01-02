"""Shared launches for the live-application suite.

These tests drive Qt's own shipped programs rather than a purpose-built sample, for the reason
`docs/CONTRIBUTING.md` gives: a toy application agrees with whatever the driver happens to do, a
real one does not. Assistant is the main target -- it is small, starts fast, and happens to
contain one of nearly everything the action surface claims to handle.

The applications are session-scoped because launching one costs seconds and the tests below are
read-mostly. Anything that leaves state behind puts it back.

Point the suite at a Qt installation with ``--liberaqt-qt-bin``, ``LIBERAQT_QT_BIN`` or
``QTDIR``; with none of those it looks beside ``qmake`` on ``PATH``, then in the usual Windows
install location. Every fixture skips rather than fails when its application is absent.
"""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from liberaqt import Application, LiberaQt, Window, agent_build, agent_registry
from liberaqt.errors import NotActionableError

EXE = ".exe" if sys.platform == "win32" else ""
AGENT_SOURCES = Path(__file__).resolve().parents[2] / "agent"


def stale_agents(agent_dir: Path = AGENT_SOURCES) -> list[str]:
    """Installed agents whose manifest names other ``agent/`` sources than this checkout's.

    An installed agent is a binary in the cache, so a checkout never updates it, and its
    ``git describe`` revision cannot tell two dirty builds apart: a run could test old agent code
    while everyone believed it tested the new. Builds that predate the stamp say nothing.
    """
    try:
        here = agent_build.source_hash(agent_dir)
    except OSError:
        return []
    return [f"{build} ({build.revision})" for build in agent_registry.effective()
            if build.manifest.get("source_hash") not in (None, "", here)]


def pytest_collection_finish(session: pytest.Session) -> None:
    """Say so, before anything runs, when live tests will drive agents built from other sources."""
    if not any(item.get_closest_marker("live") for item in session.items):
        return
    stale = stale_agents()
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if stale and reporter is not None:
        reporter.write_line(
            "liberaqt: these installed agents were built from other agent/ sources than this "
            f"checkout, so a result here says nothing about agent/: {', '.join(stale)}. "
            "Rebuild each with `liberaqt agents build --tag <tag>`.", yellow=True, bold=True)


def _candidates(configured: str | None) -> list[Path]:
    """Where to look for Qt's applications, best first.

    An explicit choice is *exclusive*. Falling back past it would mean pinning the suite to Qt
    6.5, silently getting 6.7 because the path was wrong, and believing 6.5 had been tested --
    the failure mode the pin exists to prevent. ``QTDIR`` is not treated as explicit: plenty of
    things set it incidentally.

    Args:
        configured: The ``--liberaqt-qt-bin`` value, if given.

    Returns:
        Directories to try. Exactly one entry when a choice was made explicitly.
    """
    explicit = configured or os.environ.get("LIBERAQT_QT_BIN")
    if explicit:
        return [Path(explicit)]

    out: list[Path] = []
    qtdir = os.environ.get("QTDIR")
    if qtdir:
        out += [Path(qtdir) / "bin", Path(qtdir)]
    qmake = shutil.which("qmake") or shutil.which("qmake6")
    if qmake:
        out.append(Path(qmake).parent)
    # Last resort: a default-location Qt on this machine, newest first.
    out += [Path(p) for p in sorted(glob.glob("C:/Qt/6.*/mingw_64/bin"), reverse=True)]
    out += [Path("/usr/lib/qt6/bin"), Path("/usr/lib/qt5/bin")]
    return out


@pytest.fixture(scope="session")
def qt_tool(pytestconfig: pytest.Config):
    """Locate one of Qt's shipped applications, or skip.

    Every Qt-based suite goes through this so they all drive the *same* installation. Without it
    each one globbed for itself and silently took the newest Qt on the machine, which means
    installing a second version changed nothing and the older one was never exercised.

    ``--liberaqt-qt-bin`` (or ``LIBERAQT_QT_BIN``, or ``QTDIR``) picks the installation, which is
    how you point the suite at a particular Qt version::

        pytest tests/e2e/qt --liberaqt-qt-bin "C:/Qt/6.5.3/mingw_64/bin"

    Returns:
        A callable taking an application name -- ``"assistant"``, ``"qmleasing"`` -- and
        returning its path.
    """
    configured = pytestconfig.getoption("--liberaqt-qt-bin")

    def find(name: str) -> Path:
        for directory in _candidates(configured):
            candidate = directory / f"{name}{EXE}"
            if candidate.is_file():
                return candidate
        pytest.skip(f"{name} is not in any Qt installation found; "
                    f"pass --liberaqt-qt-bin or set QTDIR")
        raise AssertionError("unreachable")

    return find


@pytest.fixture(scope="session")
def qt_example(qt_tool):
    """Locate a file among the examples of the Qt installation ``qt_tool`` drives, or skip.

    An example belongs to one Qt version and is run by that version's own ``qml``, so it is found
    through the same installation's ``qmake -query QT_INSTALL_EXAMPLES`` rather than by globbing:
    a 6.7 example opened by 6.5 tests neither. The online installer puts the examples outside the
    kit (``C:/Qt/Examples/Qt-6.7.3``), and a distribution may not ship them at all.

    Returns:
        A callable taking a path relative to the examples directory --
        ``"quick/layouts/layouts.qml"`` -- and returning it.
    """

    def find(relative: str) -> Path:
        qmake = qt_tool("qmake")
        try:
            query = subprocess.run([str(qmake), "-query", "QT_INSTALL_EXAMPLES"],
                                   capture_output=True, text=True, timeout=30, check=True)
        except (OSError, subprocess.SubprocessError) as exc:
            pytest.skip(f"could not ask {qmake} where the examples are: {exc}")
        examples = Path(query.stdout.strip())
        candidate = examples / relative
        if not candidate.is_file():
            pytest.skip(f"Qt's example {relative} is not installed under {examples}")
        return candidate

    return find


@pytest.fixture(scope="session")
def qt_bin(pytestconfig: pytest.Config) -> Path:
    """Directory holding Qt's shipped applications."""
    for directory in _candidates(pytestconfig.getoption("--liberaqt-qt-bin")):
        if (directory / f"assistant{EXE}").is_file():
            return directory
    pytest.skip("no Qt bin directory found; pass --liberaqt-qt-bin or set QTDIR")


@pytest.fixture(scope="session")
def driver() -> LiberaQt:
    """One driver for the whole session, closing every application it launched."""
    with LiberaQt(default_timeout=10.0) as instance:
        yield instance


@pytest.fixture(scope="session")
def assistant(driver: LiberaQt, qt_bin: Path):
    """Qt Assistant, settled and ready."""
    app = driver.launch(str(qt_bin / f"assistant{EXE}"), timeout=90.0)
    app.wait_for_window(title="Qt Assistant", timeout=60.0)
    app.wait_for_idle(timeout=30.0)
    return app


@pytest.fixture(scope="session")
def win(assistant):
    """Assistant's main window."""
    return assistant.window(title="Qt Assistant")


@pytest.fixture
def widget_box(driver, qt_tool):
    """Designer's widget box: a tree longer than its dock, each category a widget inside it."""
    app = driver.launch(str(qt_tool("designer")), timeout=90.0)
    app.wait_for_window(title="New Form", timeout=60.0).close()    # modal: no click passes it
    app.wait_for_idle(timeout=30.0)
    main = next(w for w in app.windows if w.title.endswith("Designer"))
    yield main.locator("qdesigner_internal::WidgetBoxTreeWidget")
    app.kill()      # close() would have it keep which categories are open for its next start


@contextmanager
def _designing(name: str, driver: LiberaQt, qt_tool, tmp_path_factory,
               scale: str | None = None) -> Iterator[Application]:
    """Designer with a copy of a form from ``qt/`` open in it.

    Closed rather than killed. A Designer that has had a form open for three minutes keeps a copy
    of it, and until it quits by itself, every other one that starts asks whether to load that:
    the later tests' own, and whoever uses this machine.
    """
    form = tmp_path_factory.mktemp("form") / name
    shutil.copy(Path(__file__).parent / "qt" / name, form)
    app = driver.launch(str(qt_tool("designer")), args=[str(form)], timeout=90.0,
                        env={"QT_SCALE_FACTOR": scale} if scale else None)
    app.wait_for_idle(timeout=30.0)
    try:
        yield app
    finally:
        app.close()
        form.unlink()   # Designer drops a file that has gone from its list of recent ones


@contextmanager
def _previewed(designer: Application, title: str) -> Iterator[Window]:
    """The form that is open in Designer, in a new window of its own."""
    main = next(w for w in designer.windows if "Designer" in w.title)
    preview = main.menu("Form > Preview...")
    try:
        preview.trigger()
    except NotActionableError as error:
        if "scrolled out of its menu" not in str(error):
            raise
        preview.trigger(mode="synthetic")   # the screen is too low: 800 pixels are 400 at 200%
    window = designer.wait_for_window(title=f"{title} - [Preview]", timeout=20.0)
    yield window
    window.close()


@pytest.fixture(scope="module")
def form_designer(request, driver, qt_tool, tmp_path_factory):
    """Designer with ``qt/form.ui`` open in it, for one module.

    A module may ask Qt to scale it, by an indirect parameter: ``"1.25"`` for 125%.
    """
    scale = getattr(request, "param", None)
    with _designing("form.ui", driver, qt_tool, tmp_path_factory, scale) as app:
        if scale and app.info.get("platform") == "wayland" and app.qt_version.startswith("5."):
            pytest.skip("Qt 5 on Wayland makes the windows of a scaled application too small")
        yield app


@pytest.fixture
def form(form_designer):
    """A new preview of ``qt/form.ui``, for what no program of Qt's has in a window.

    A box with three states, a row that is switched off, two lists to drag between, more tabs than
    their bar has room for, a combo box with nothing chosen. Designer shows the form itself, so they
    are Qt's own widgets, made by Qt's own loader.
    """
    with _previewed(form_designer, "One of each") as window:
        yield window


@pytest.fixture(scope="module")
def fields_designer(driver, qt_tool, tmp_path_factory):
    """Designer with ``qt/fields.ui`` open in it, for one module."""
    with _designing("fields.ui", driver, qt_tool, tmp_path_factory) as app:
        yield app


@pytest.fixture
def fields(fields_designer):
    """A new preview of ``qt/fields.ui``: fields of every kind, and two of one name.

    Fields that take only some texts, a password, a menu, a list, a combo box and a row of tabs
    with two entries of one name, and a pane that can be pushed shut.
    """
    with _previewed(fields_designer, "Fields") as window:
        yield window
