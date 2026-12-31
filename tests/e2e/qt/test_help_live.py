"""Help that opens another Qt application, and captures that let go when they should.

``tests/e2e/libero/test_libero_docs.py`` covers documentation that opens in a browser, through
both routes the agent intercepts, and in a window inside the application. What it cannot cover
is the fourth way: help that starts a separate Qt program. Qt Linguist does exactly that --
``Help > Manual`` launches Qt Assistant -- and Assistant inherits the injection environment, so
it loads an agent of its own and can be driven too.

The capture's release is pinned here as well, on an application cheap to start: a capture that
outlived its test would leave the application's links going nowhere, silently.
"""

from __future__ import annotations

import pytest

from liberaqt import LiberaQt
from liberaqt.errors import TimeoutError
from liberaqt.protocol import Cmd
from liberaqt.transport import Transport
from liberaqt.waits import wait_until


@pytest.fixture(scope="module")
def lq():
    with LiberaQt(default_timeout=15.0) as driver:
        yield driver


@pytest.fixture(scope="module")
def linguist(lq, qt_tool):
    app = lq.launch(str(qt_tool("linguist")), timeout=90.0)
    app.wait_for_idle(timeout=30.0)
    if not app.supports(Cmd.DESKTOP_CAPTURE_URLS):
        pytest.skip("this agent predates desktop.capture_urls; rebuild it")
    return app


def _main(app):
    return next(w for w in app.windows if w.title.startswith("Qt Linguist"))


def test_the_manual_opens_qt_assistant_as_a_child_process(linguist):
    with linguist.expect_opened(timeout=30.0) as opened:
        _main(linguist).menu("Help > Manual").trigger()
    target = opened.value
    assert target.kind == "process", f"the manual opened a {target.kind}: {target}"

    assistant = linguist.attach_child(target.child, timeout=60.0)   # its first start can take 30
    try:
        assistant.wait_for_window(title="Qt Assistant", timeout=30.0)
    finally:
        assistant.close()


def test_about_qt_opens_a_window_in_the_application(linguist):
    with linguist.expect_opened(timeout=15.0) as opened:
        _main(linguist).menu("Help > About Qt").trigger()
    target = opened.value
    assert target.kind == "window", f"About Qt opened a {target.kind}: {target}"
    try:
        # Titled after the application -- Linguist passes its own name to QMessageBox::aboutQt --
        # so it is recognised by what it says, not by its title.
        texts = [label.text for label in target.window.locator("QLabel").all()]
        assert any("About Qt" in text for text in texts), texts
    finally:
        target.window.close()


def test_window_events_name_the_window_by_its_handle(linguist):
    """window.opened / window.closed carry the handle window.list uses, and both are sent.

    "window.opened" used to be a focus-change hook: it fired when focus came back to the main
    window, and named the QWindow behind a widget, a handle nothing else hands out.
    "window.closed" was never sent.
    """
    opened, closed = [], []
    linguist.on("window.opened", opened.append)
    linguist.on("window.closed", closed.append)
    before = {w._handle for w in linguist.windows}
    _main(linguist).menu("Help > About Qt").trigger()
    wait_until(lambda: any(w._handle not in before for w in linguist.windows), timeout=10.0,
               description="About Qt to open")
    about = next(w for w in linguist.windows if w._handle not in before)
    wait_until(lambda: any(e["handle"] == about._handle for e in opened), timeout=10.0,
               description=f"window.opened naming {about._handle}; got {opened}")
    about.close()
    wait_until(lambda: any(e["handle"] == about._handle for e in closed), timeout=10.0,
               description=f"window.closed naming {about._handle}; got {closed}")
    main = _main(linguist)._handle
    assert not any(e["handle"] == main for e in opened), "focus returning is not an opening"


def test_a_capture_is_released_when_the_block_ends(linguist):
    with linguist.capture_urls() as capture:
        assert "QDesktopServices" in capture.routes
        held = linguist._session.call(Cmd.DESKTOP_OPENED_URLS)["capturing"]
        assert sorted(held) == ["file", "http", "https"]
    after = linguist._session.call(Cmd.DESKTOP_OPENED_URLS)["capturing"]
    assert after == [], f"still capturing {after} after the block"


def test_a_capture_is_released_when_its_client_goes_away(lq, linguist):
    """A test that dies mid-capture must not leave the application's links going nowhere."""
    port = linguist._session.transport.port
    linguist.capture_urls()                      # deliberately never released
    linguist._session.transport.close()

    # At once: an agent takes one client, and may not have noticed yet that this one has gone.
    again = lq.connect(port, token=linguist.token)
    held = again._session.call(Cmd.DESKTOP_OPENED_URLS)["capturing"]
    assert held == [], f"the capture outlived its client: still capturing {held}"


def test_an_answer_that_comes_late_is_not_given_to_the_next_client(lq, qt_tool):
    """Every client numbers its requests from 1, so it took the last one's answer for its own."""
    app = lq.launch(str(qt_tool("linguist")), timeout=90.0)
    port, window = app._session.transport.port, _main(app)._handle
    app._session.transport.close()

    first, second = Transport(port=port, token=app.token), Transport(port=port, token=app.token)
    wait = {"handle": window, "signal": "windowTitleChanged"}       # nothing changes it
    first.connect()
    first._send({"id": 1, "cmd": Cmd.WAIT_SIGNAL, "params": {**wait, "timeout_ms": 1000}})
    first.close()
    second.connect()
    try:
        with pytest.raises(TimeoutError, match="within 2500 ms"):
            second.call(Cmd.WAIT_SIGNAL, {**wait, "timeout_ms": 2500})
        assert next(second._ids) == 2, "control: it was this client's first request"
    finally:
        second.close()
        app.close()
