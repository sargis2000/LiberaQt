# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""pytest integration.

Enabled automatically via the ``pytest11`` entry point. Reads defaults from ``liberaqt.toml``
so tests do not hard-code the executable path.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import operator
import os
import re
import sys
import tomllib
import warnings
from collections.abc import Generator, Iterator
from pathlib import Path
from typing import Any

import pytest

from . import Application, LiberaQt, Window
from .errors import LiberaQtError

#: Every key ``liberaqt.toml`` understands under ``[liberaqt]``. Anything else is a typo, and a
#: typo used to be silently ignored -- ``executible = "..."`` turned a whole live suite into
#: skips that read as a pass in CI.
CONFIG_KEYS = frozenset(
    {"executable", "args", "qt", "object_map", "headless", "input_mode", "timeout"}
)

#: Seconds a launched application gets to settle before the first test uses it.
STARTUP_SETTLE = 60.0

#: Default action timeout, when neither the command line nor ``liberaqt.toml`` gives one.
DEFAULT_TIMEOUT = 5.0

#: Where failure diagnostics go, under the rootdir. CI uploads it as an artifact.
TRACE_DIR = "liberaqt-trace"

#: The session's driver, published so the report hook can reach every application it launched.
_DRIVER = pytest.StashKey[LiberaQt]()

#: Says whether an error is one this package raises to be read, and not a defect in it.
_REPORTED = operator.methodcaller("errisinstance", (LiberaQtError, AssertionError))


def _hide_own_frames() -> None:
    """Have pytest show such an error from the test's own lines, without this package's.

    A click on a button that is not there printed the source of six functions of this package,
    some of it twice, before the line of the test and the reason. ``--full-trace`` still shows
    everything, and an error of any other kind, which may be a defect here, always does.
    """
    for name, module in list(sys.modules.items()):
        if name.partition(".")[0] == __package__:
            vars(module)["__tracebackhide__"] = _REPORTED


def pytest_addoption(parser: Any) -> None:
    """Register the ``--liberaqt-*`` command line options.

    Args:
        parser: The pytest argument parser.
    """
    group = parser.getgroup("liberaqt")
    group.addoption("--liberaqt-exe", default=None, help="path to the application under test")
    group.addoption("--liberaqt-qt", default=None, help="force a Qt version, e.g. 6.7")
    # Both spellings, so the command line can override liberaqt.toml in either direction. A plain
    # store_true could only ever turn headless on: `headless = true` in a checked-in config
    # hard-failed every test on Windows, where offscreen is Linux-only, with no way out.
    group.addoption("--liberaqt-headless", action=argparse.BooleanOptionalAction, default=None,
                    help="run with the offscreen QPA platform (Linux only)")
    group.addoption("--liberaqt-slowmo", type=float, default=0.0,
                    help="seconds to sleep before each command, for debugging")
    # No default here: a default makes "the user passed it" indistinguishable from "they did not",
    # and that is exactly how the command line came to lose to liberaqt.toml.
    group.addoption("--liberaqt-timeout", type=float, default=None,
                    help=f"default action timeout in seconds (default {DEFAULT_TIMEOUT})")
    group.addoption("--liberaqt-trace", action="store_true", help="log every protocol message")
    group.addoption("--liberaqt-input-mode", choices=("native", "synthetic"), default=None,
                    help="how input reaches the application; native behaves like a real user")


def _load_config(rootdir: Path) -> dict[str, Any]:
    """Read ``[liberaqt]`` from ``<rootdir>/liberaqt.toml``, warning about anything ignored.

    A config file that exists and is ignored must never be silent. Two ways it used to be: a
    misspelt key, and the section written as ``[tool.liberaqt]`` by someone used to
    pyproject.toml.

    Args:
        rootdir: pytest's rootdir.

    Returns:
        The ``[liberaqt]`` table, or ``{}``.

    Raises:
        pytest.UsageError: The file is not valid TOML, which names it: the parser's own message
            has only a line and a column.
    """
    path = rootdir / "liberaqt.toml"
    if not path.exists():
        return {}
    try:
        with open(path, "rb") as fh:
            document = tomllib.load(fh)
    except ValueError as exc:               # not TOML, or not UTF-8
        raise pytest.UsageError(f"{path} cannot be read: {exc}") from exc

    section = document.get("liberaqt")
    if section is None:
        nested = document.get("tool", {}).get("liberaqt")
        if nested is not None:
            warnings.warn(
                f"liberaqt: {path} has [tool.liberaqt]; this file wants [liberaqt]. Ignored.",
                pytest.PytestConfigWarning, stacklevel=2,
            )
        return {}

    unknown = sorted(set(section) - CONFIG_KEYS)
    if unknown:
        warnings.warn(
            f"liberaqt: {path} has unknown key(s) {', '.join(unknown)}; "
            f"known keys are {', '.join(sorted(CONFIG_KEYS))}",
            pytest.PytestConfigWarning, stacklevel=2,
        )

    # A relative path means relative to the file that names it -- the only reading under which a
    # checked-in config works from any cwd. A bare name with nothing beside the config is left
    # alone, so an executable can still be found on PATH.
    for key in ("executable", "object_map"):
        value = section.get(key)
        if isinstance(value, str) and not Path(value).is_absolute() and (rootdir / value).exists():
            section[key] = str(rootdir / value)
    return dict(section)


@pytest.fixture(scope="session")
def liberaqt_config(pytestconfig: Any) -> dict[str, Any]:
    """Session-scoped configuration, merged from every source.

    Precedence is command line, then ``liberaqt.toml`` in the rootdir, then the ``LIBERAQT_EXE``
    environment variable, so CI can override a checked-in config without editing it.

    Args:
        pytestconfig: The pytest config object.

    Returns:
        The merged settings.
    """
    cfg = _load_config(Path(str(pytestconfig.rootdir)))
    if pytestconfig.getoption("--liberaqt-exe"):
        cfg["executable"] = pytestconfig.getoption("--liberaqt-exe")
    if pytestconfig.getoption("--liberaqt-qt"):
        cfg["qt"] = pytestconfig.getoption("--liberaqt-qt")
    if pytestconfig.getoption("--liberaqt-headless") is not None:
        cfg["headless"] = pytestconfig.getoption("--liberaqt-headless")
    if pytestconfig.getoption("--liberaqt-input-mode"):
        cfg["input_mode"] = pytestconfig.getoption("--liberaqt-input-mode")
    if pytestconfig.getoption("--liberaqt-timeout") is not None:
        cfg["timeout"] = pytestconfig.getoption("--liberaqt-timeout")
    cfg.setdefault("executable", os.environ.get("LIBERAQT_EXE"))
    cfg.setdefault("timeout", DEFAULT_TIMEOUT)
    cfg.setdefault("headless", False)
    # Every known key present, so cfg["input_mode"] means "unset" rather than KeyError depending
    # on whether a liberaqt.toml happens to exist.
    for key in CONFIG_KEYS:
        cfg.setdefault(key, None)
    return cfg


@pytest.fixture(scope="session")
def liberaqt(pytestconfig: Any, liberaqt_config: dict[str, Any]) -> Iterator[LiberaQt]:
    """Session-scoped driver, closed when the run ends.

    Args:
        pytestconfig: The pytest config object.
        liberaqt_config: Merged settings from ``liberaqt_config()``.

    Yields:
        A ``LiberaQt`` shared by every test in the session.
    """
    driver = LiberaQt(
        default_timeout=float(liberaqt_config.get("timeout", DEFAULT_TIMEOUT)),
        slowmo=pytestconfig.getoption("--liberaqt-slowmo"),
        trace=pytestconfig.getoption("--liberaqt-trace"),
        input_mode=liberaqt_config.get("input_mode"),
    )
    pytestconfig.stash[_DRIVER] = driver
    yield driver
    driver.close()


def _no_application(pytestconfig: Any) -> str:
    """Say what was looked at when no application is configured, so a skip is diagnosable."""
    toml = Path(str(pytestconfig.rootdir)) / "liberaqt.toml"
    where = f"no `executable` in {toml}" if toml.exists() else f"no {toml}"
    return f"no application configured: {where}, no --liberaqt-exe, no LIBERAQT_EXE"


def _launch(liberaqt: LiberaQt, liberaqt_config: dict[str, Any],
            pytestconfig: Any) -> Application:
    exe = liberaqt_config.get("executable")
    if not exe:
        pytest.skip(_no_application(pytestconfig))
    application = liberaqt.launch(
        exe,
        args=liberaqt_config.get("args"),
        qt=liberaqt_config.get("qt"),
        object_map=liberaqt_config.get("object_map"),
        headless=bool(liberaqt_config.get("headless")),
    )
    # The agent answers as soon as the application constructs its QGuiApplication, which can be
    # long before the application is ready: Libero then blocks its GUI thread for more than ten
    # seconds, and a test's first command timed out as "the GUI thread is probably blocked".
    # Settle first; an application still busy after that is handed over anyway.
    try:
        application.wait_for_idle(timeout=STARTUP_SETTLE)
    except LiberaQtError:
        pass
    return application


@pytest.fixture
def app(liberaqt: LiberaQt, liberaqt_config: dict[str, Any],
        pytestconfig: Any) -> Iterator[Application]:
    """A fresh AUT process per test. Slower, but tests cannot leak state into each other."""
    application = _launch(liberaqt, liberaqt_config, pytestconfig)
    yield application
    application.close()


@pytest.fixture(scope="session")
def app_session(liberaqt: LiberaQt, liberaqt_config: dict[str, Any],
                pytestconfig: Any) -> Iterator[Application]:
    """One AUT process for the whole session. Faster; use when tests are read-only.

    What one test leaves behind, the next one finds: a dialog that is still open, a changed
    setting. When the application ends, every test after that fails, and the message names the one
    it ended in. Only keys and mouse buttons that a test has held down are let go of after it.
    """
    application = _launch(liberaqt, liberaqt_config, pytestconfig)
    yield application
    application.close()


@pytest.fixture
def win(app: Application) -> Window:
    """The application's first window, for tests that only use one.

    Built on ``app``, so it launches a fresh application per test. Asking for ``win`` alongside
    ``app_session`` therefore starts a *second* one; use ``app_session.window()``.

    Args:
        app: The ``app`` fixture.

    Returns:
        The first ``Window``.
    """
    return app.window()


def pytest_configure(config: Any) -> None:
    """Warn when ``--liberaqt-exe`` was given its value as a separate argument.

    pytest chooses its rootdir before it loads entry-point plugins, so the option is still
    unknown at that point and its value is taken for a test path. ``pytest --liberaqt-exe
    C:/vendor/app.exe`` therefore roots the run in the application's folder: measured on Libero,
    the trace was written into Libero's install directory and the project's ini file was passed
    over. Joined with ``=`` the value is part of the option, and nothing is misread.

    Args:
        config: The pytest config.
    """
    args = [str(a) for a in config.invocation_params.args]
    for flag, value in zip(args, args[1:], strict=False):
        if flag == "--liberaqt-exe":
            config.issue_config_time_warning(pytest.PytestConfigWarning(
                f"liberaqt: write --liberaqt-exe={value} -- given as a separate argument, pytest "
                f"took it for a test path when choosing its rootdir ({config.rootpath}), so "
                f"liberaqt.toml, your ini file and liberaqt-trace/ are all looked for there"),
                stacklevel=2)


def pytest_sessionstart(session: Any) -> None:
    """Clear the previous run's diagnostics, so nothing stale sits under a current name.

    A green run used to leave the last red run's screenshots in place, indistinguishable from
    fresh ones. Only the files this plugin writes are removed, and only by the controlling
    process -- an xdist worker must not wipe another worker's evidence.

    Args:
        session: The pytest session.
    """
    if hasattr(session.config, "workerinput"):
        return
    outdir = Path(str(session.config.rootdir)) / TRACE_DIR
    if not outdir.is_dir():
        return
    for stale in (*outdir.glob("*.png"), *outdir.glob("*.jsonl")):
        try:
            stale.unlink()
        except OSError:
            pass


def _running(driver: LiberaQt | None) -> list[Any]:
    """The applications of the session's driver that nobody has closed yet."""
    return [a for a in getattr(driver, "_apps", []) if not getattr(a, "_closed", False)]


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_teardown(item: Any) -> None:
    """Have the applications that tests share ready for the next one, before any fixture ends.

    A key that a test held down when it failed would be held in the next test, which then types
    with it. And an application that went during this test is only missed by the next one, whose
    message is to say when it went.

    Args:
        item: The test item that has run.
    """
    for application in _running(item.config.stash.get(_DRIVER, None)):
        session = application._session
        try:
            session.release_held()
        except LiberaQtError as exc:
            warnings.warn(f"liberaqt: keys or mouse buttons may still be held down after "
                          f"{item.nodeid}: {exc}", stacklevel=1)
        if session.transport.was_dropped and not session.transport.lost_during:
            session.transport.lost_during = item.nodeid


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_makereport(item: Any, call: Any) -> Generator[None, Any, None]:
    """Save diagnostics the moment a test body fails, while its applications are still running.

    Deliberately here rather than in a fixture's teardown. Teardown is too late for ``app``,
    which closes its application there, and it never ran at all for ``app_session`` -- which is
    how a failure under the session fixture came to leave no trace whatsoever.

    Args:
        item: The test item.
        call: The phase being reported.

    Yields:
        To the next hook implementation.
    """
    if call.excinfo is not None:
        _hide_own_frames()
    outcome = yield
    report = outcome.get_result()
    setattr(item, f"_liberaqt_report_{report.when}", report)
    if report.when == "call" and report.failed:
        _write_diagnostics(item, item.config.stash.get(_DRIVER, None))


def _stem(nodeid: str) -> str:
    """A filename for a test, safe on every filesystem and unique across the whole run.

    The bare test name collided between files, and on Windows a ``:`` in a parametrize id -- a
    drive letter, say -- sent both artifacts into NTFS alternate data streams of a zero-byte
    file, invisible to ``ls``, Explorer and every CI artifact uploader.

    A long id keeps its *end*, where the test's own name is, behind a hash of the whole id. The
    cap used to keep the first 150 characters, so a deep path pushed out the test name itself:
    measured with pytest's rootdir at a drive root, a test was saved as
    ``..._test_a_failure_leaves_its_e``, and a sibling with the same prefix would have written
    over its evidence.

    Args:
        nodeid: The pytest node id.

    Returns:
        A name of at most 150 characters from ``[A-Za-z0-9._-]``.
    """
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", nodeid).strip("_") or "test"
    if len(name) <= 150:
        return name
    digest = hashlib.sha1(nodeid.encode("utf-8")).hexdigest()[:10]
    return f"{digest}_{name[-(150 - len(digest) - 1):].lstrip('_')}"


def _write_diagnostics(item: Any, driver: LiberaQt | None) -> None:
    """Save a screenshot and the last protocol messages for every application still running.

    Every one, not just the one a fixture owns: a test that opened a dialog in a second process,
    or used ``app_session`` and ``win`` together, failed with evidence from the wrong process or
    none at all.

    Args:
        item: The failed test item.
        driver: The session's driver, or ``None`` when no test has asked for it.
    """
    running = _running(driver)
    if not running:
        return
    outdir = Path(str(item.config.rootdir)) / TRACE_DIR
    outdir.mkdir(exist_ok=True)
    stem = _stem(item.nodeid)
    for index, application in enumerate(running):
        name = stem if len(running) == 1 else f"{stem}.pid{application.pid or index}"
        _save_screenshots(item, application, outdir / name)
        try:
            (outdir / f"{name}.jsonl").write_text(
                "\n".join(json.dumps(e) for e in application._session.transport.history),
                encoding="utf-8",
            )
        except Exception as exc:  # noqa: BLE001
            warnings.warn(f"liberaqt: no protocol log for {item.nodeid}: {exc}", stacklevel=1)


def _save_screenshots(item: Any, application: Any, base: Path) -> None:
    """Save one PNG per visible window, each grabbed by its own handle.

    ``app.screenshot()`` grabs the active window, and an application in the background has none:
    measured with Qt Assistant behind Qt Linguist, a failure saved no picture of Assistant at all,
    only a ``nothing to grab`` warning. And with a dialog open, the dialog was all that was saved,
    never the window behind it. A lone window is ``<name>.png``; several are
    ``<name>.window1.png``, ``<name>.window2.png``, in the order ``app.windows`` lists them.

    Args:
        item: The failed test item, named in any warning.
        application: The application to capture.
        base: The trace path without its suffix.
    """
    try:
        windows = application.windows
    except Exception as exc:  # noqa: BLE001 - a diagnostic must never mask the real failure
        warnings.warn(f"liberaqt: no screenshot for {item.nodeid}: {exc}", stacklevel=1)
        return
    if not windows:
        warnings.warn(f"liberaqt: no screenshot for {item.nodeid}: the application has no visible "
                      f"window", stacklevel=1)
        return
    for number, window in enumerate(windows, start=1):
        suffix = "" if len(windows) == 1 else f".window{number}"
        try:
            window.screenshot(f"{base}{suffix}.png")
        except Exception as exc:  # noqa: BLE001
            # The title window.list reported: asking the window again could fail the same way.
            title = getattr(window, "_cached", {}).get("title")
            label = f"window {number} ({title!r})" if title else f"window {number}"
            warnings.warn(f"liberaqt: no screenshot of {label} for {item.nodeid}: {exc}",
                          stacklevel=1)
