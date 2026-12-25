"""The application-level library against Libero: handshake, events, modes, timeouts, the window.

What ``test_libero_widgets.py`` does to one widget, this does to the application around it, on
Libero SoC 2026.1 (Qt 5.15, MSVC, 32-bit): what the agent reports about itself, the events it
pushes, the two input modes, the timeout scope, screenshots, the main window's own state, its
menus and docks, tooltips, a dropped connection picked up again -- and, last, ending Libero.

Measured behaviour the assertions rest on:

* **Libero writes nothing to stdout or stderr**, so ``app.logs`` is an empty list.
* **With no project open, File > Open... is disabled.** A menu walk refuses it before clicking.
* **Most docks are hidden without a project.** Message and Log show; View > Windows toggles the
  rest, and every toggle is put back so the layout Libero saves on exit is unchanged.
* **A toolbar button's tooltip is a ``QTipLabel`` window**, and a second, hidden toolbar holds a
  duplicate of every button, so a tooltip selector needs ``:visible``.

Read-only. The module's last two tests drop the connection and then kill Libero, so they must
stay last: pytest runs a module's tests in file order.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from libero_ui import LiberoApp, root_cause  # noqa: E402

from liberaqt import (  # noqa: E402
    LiberaQt,
    LiberaQtError,
    LiberaQtTimeoutError,
    NotActionableError,
    expect,
)
from liberaqt.protocol import Cmd  # noqa: E402
from liberaqt.waits import wait_until  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _asked_for_by_path(request):
    """Refuse to launch Libero unless the live-suite gate let this file through."""
    consented = getattr(request.config, "_liberaqt_live_consent", frozenset())
    if Path(request.node.path).resolve() not in consented:
        pytest.skip("Libero runs only when asked for by path: pytest tests/e2e/libero")


@pytest.fixture(scope="module")
def libero():
    with LiberaQt(default_timeout=20.0) as lq:
        yield LiberoApp.launch(lq)


def _cancelled_wizard(libero):
    libero.main.menu("Project > New Project").trigger()
    return libero.app.wait_for_window(title="New project", timeout=30.0)


def _cancel(dlg):
    dlg.locator("QPushButton[text='Cancel']:visible").click()
    wait_until(lambda: not dlg.exists, timeout=15.0, description="the wizard to close")


# ------------------------------------------------------------------ what the agent reports


def test_the_handshake_describes_this_build(libero):
    app = libero.app
    assert app.qt_version.startswith("5.15")
    assert app.info["pid"] == app.pid and app.info["app"] == "libero"
    assert app.agent_version
    assert app.token, "a launched application carries the token its agent requires"
    capabilities = app.capabilities
    assert capabilities["abi_key"] == "liberaqt_5_15_32_msvc"
    assert {"has_not", "focused"} <= set(capabilities["selectors"])
    for command in (Cmd.FIND, Cmd.LINKS, Cmd.DESKTOP_CAPTURE_URLS, Cmd.MENU_ENTRIES):
        assert app.supports(command), command
    assert not app.supports(Cmd.QUICK_FIND_BY_ID), "an unregistered command must say so"


def test_logs_are_a_list_even_when_the_application_writes_nothing(libero):
    assert libero.app.logs == [] or all(isinstance(line, str) for line in libero.app.logs)
    assert libero.app.is_running


# ------------------------------------------------------------------ events


def test_window_events_name_the_window(libero):
    opened, closed = [], []
    libero.app.on("window.opened", opened.append)
    libero.app.on("window.closed", closed.append)
    dlg = _cancelled_wizard(libero)
    handle = dlg.resolve()
    try:
        wait_until(lambda: any(e.get("handle") == handle for e in opened), timeout=10.0,
                   description=f"window.opened for the wizard {handle}; got {opened}")
        assert next(e for e in opened if e.get("handle") == handle)["title"] == "New project"
    finally:
        _cancel(dlg)
    wait_until(lambda: any(e.get("handle") == handle for e in closed), timeout=10.0,
               description=f"window.closed for the wizard {handle}; got {closed}")


# ------------------------------------------------------------------ finding windows


def test_windows_lists_and_a_wrong_title_names_the_right_ones(libero):
    titles = [w.title for w in libero.app.windows]
    assert any(t.startswith("Libero") for t in titles), titles
    with pytest.raises(LiberaQtTimeoutError) as excinfo:
        libero.app.window(title="Libero SoC", timeout=0.5)
    assert "'Libero'" in str(root_cause(excinfo.value)), "the refusal should list real titles"


# ------------------------------------------------------------------ input modes and timeouts


def test_the_session_input_mode_switches_and_switches_back(libero):
    dlg = _cancelled_wizard(libero)
    try:
        libero.app.set_input_mode("synthetic")
        name = dlg.obj("wizard.project_name")
        name.click()
        name.type("lqt_synthetic")
        expect(name).to_have_text("lqt_synthetic")
        libero.app.set_input_mode("native")
        name.type("<Ctrl+A>lqt_native")
        expect(name).to_have_text("lqt_native")
    finally:
        libero.app.set_input_mode("native")
        _cancel(dlg)


def test_the_timeout_scope_bounds_a_wait(libero):
    missing = libero.main.locator("QPushButton#noSuchButtonAnywhere")
    started = time.monotonic()
    with libero.lq.timeout(0.5), pytest.raises(LiberaQtTimeoutError):
        missing.click()
    assert time.monotonic() - started < 3.0, "the scoped timeout was not honoured"

    libero.lq.set_default_timeout(1.0)
    try:
        started = time.monotonic()
        with pytest.raises(LiberaQtTimeoutError):
            missing.resolve()
        assert time.monotonic() - started < 4.0
    finally:
        libero.lq.set_default_timeout(20.0)


# ------------------------------------------------------------------ the main window


def test_the_main_window_reports_itself(libero):
    win = libero.main
    win.activate()
    expect(win).to_be_active()
    expect(win).to_have_title("Libero")
    assert win.is_active
    x, y, w, h = win.geometry
    assert w > 800 and h > 600


def test_screenshots_of_the_window_and_the_application(libero):
    win = libero.main
    win.activate()
    assert win.screenshot().startswith(b"\x89PNG")
    assert libero.app.screenshot().startswith(b"\x89PNG")
    win.locator("QToolBar:visible").first.highlight(duration=0.2)


def test_a_disabled_menu_entry_is_refused_before_any_click(libero):
    entry = libero.main.menu("File > Open...")
    assert entry.is_enabled is False
    with pytest.raises(LiberaQtError) as excinfo:
        entry.trigger()
    cause = root_cause(excinfo.value)
    assert isinstance(cause, NotActionableError) and "disabled" in str(cause), cause


def test_view_windows_toggles_a_dock_and_puts_it_back(libero):
    win = libero.main
    dock = win.locator("QDockWidget[objectName='HDL Templates']")
    before = dock["visible"]
    win.menu("View > Windows > HDL Templates").trigger()
    try:
        wait_until(lambda: dock["visible"] != before, timeout=10.0,
                   description="the dock to toggle")
    finally:
        win.menu("View > Windows > HDL Templates").trigger()
    wait_until(lambda: dock["visible"] == before, timeout=10.0, description="the dock to return")


def test_a_toolbar_tooltip_appears_on_hover(libero):
    button = libero.main.locator("QToolBar QToolButton[toolTip='New Project']:visible")
    assert libero.main.locator("QToolBar QToolButton[toolTip='New Project']").count == 2
    button.hover()

    def tooltip():
        return next((w for w in libero.app.windows
                     if w.class_name == "QTipLabel" and w.text == "New Project"), None)
    wait_until(lambda: tooltip() is not None, timeout=10.0, description="the tooltip")
    libero.main.mouse.move(5, 5)


def test_a_toolbar_context_menu_lists_the_toolbars(libero):
    entries = libero.main.locator("QToolBar:visible").first.context_menu_entries()
    assert "Project Toolbar" in entries, entries


# ------------------------------------------------------------------ the connection, then the end


def test_a_dropped_connection_can_be_picked_up_again(libero):
    """The agent takes one client at a time and lets the next one in once the first is gone."""
    app = libero.app
    port, token = app._session.transport.port, app.token
    app._session.transport.close()
    again = None
    deadline = time.monotonic() + 15.0
    while again is None:
        try:
            again = libero.lq.connect(port, token=token)
        except (LiberaQtError, OSError):
            if time.monotonic() > deadline:
                raise
            time.sleep(0.5)
    assert any(w.title.startswith("Libero") for w in again.windows)
    libero.launched, libero.app = app, again      # kill() needs the process, which `app` owns


def test_kill_ends_libero(libero):
    """Last on purpose. kill() ends the process even with its connection gone, and says so."""
    launched = getattr(libero, "launched", libero.app)
    assert isinstance(launched.kill(), int)
    wait_until(lambda: not launched.is_running, timeout=15.0, description="Libero to exit")
