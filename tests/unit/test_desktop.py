"""What an application opens outside itself, and reading what is there.

The agent's side -- standing in for ``QDesktopServices`` and, on Windows, the shell -- is pinned
live in ``tests/e2e/libero/test_libero_docs.py``, against both routes. These pin the client: what
it sends, how it reads a page, and how ``expect_opened`` decides what an action opened.
"""

from __future__ import annotations

import http.server
import threading
from pathlib import Path

import pytest

from liberaqt import FetchError, LiberaQtTimeoutError, UnsupportedOperationError, fetch
from liberaqt.desktop import ExpectOpened, Opened, OpenedUrl, Page, UrlCapture
from liberaqt.launcher import AgentEndpoint
from liberaqt.locator import Link, Locator
from liberaqt.selectors import parse
from liberaqt.waits import TimeoutPolicy

PAGE = b"""<!doctype html><html><head><title>  Release
  Notes </title><style>p { color: red }</style><script>var hidden = "script";</script></head>
<body><h1>Libero &amp; friends</h1><p>First   paragraph.</p><p>Second</p>
<noscript>enable scripts</noscript></body></html>"""


# ------------------------------------------------------------------ reading a page


def _page(body: bytes, content_type: str = "text/html") -> Page:
    return Page(url="u", final_url="u", status=200, content_type=content_type, body=body)


def test_a_page_reads_its_title_and_the_text_a_reader_sees():
    page = _page(PAGE)
    assert page.title == "Release Notes"
    assert page.text == "Libero & friends\nFirst paragraph.\nSecond"
    assert "hidden" not in page.text and "color" not in page.text and "enable" not in page.text


def test_a_head_left_open_ends_at_the_body():
    page = _page(b"<html><head><title>T</title><body><p>shown</p></body></html>")
    assert page.text == "shown"


def test_the_declared_charset_is_honoured():
    latin1 = "<title>Libero®</title>".encode("latin-1")
    assert _page(latin1, "text/html; charset=iso-8859-1").title == "Libero®"
    meta = b'<meta charset="iso-8859-1"><title>Libero\xae</title>'
    assert _page(meta).title == "Libero®"


def test_something_that_is_not_html_has_no_title_and_no_text():
    page = _page(b"%PDF-1.7 ...", "application/pdf")
    assert page.title is None and page.text == "" and not page.is_html


def test_an_error_status_is_not_ok_but_a_local_file_always_is():
    assert not Page("u", "u", 404, "text/html", b"").ok
    assert Page("u", "u", None, "text/html", b"").ok


# ------------------------------------------------------------------ fetching


def test_a_local_document_is_read_from_its_file_url(tmp_path):
    doc = tmp_path / "help index.html"
    doc.write_bytes(PAGE)
    page = fetch(doc.as_uri())
    assert page.status is None and page.title == "Release Notes"
    assert page.content_type == "text/html"


def test_an_opened_url_reads_the_path_the_agent_gave(tmp_path):
    doc = tmp_path / "index.html"
    doc.write_bytes(PAGE)
    opened = OpenedUrl.from_agent({"url": doc.as_uri() + "#topic", "scheme": "file",
                                   "via": "ShellExecuteA", "local_file": str(doc)})
    assert opened.path == doc
    assert opened.fetch().title == "Release Notes"


def test_a_missing_document_is_a_fetch_error(tmp_path):
    with pytest.raises(FetchError) as excinfo:
        fetch((tmp_path / "gone.html").as_uri())
    assert "gone.html" in str(excinfo.value)
    assert excinfo.value.retryable is False


def test_a_scheme_that_cannot_be_fetched_is_refused():
    with pytest.raises(FetchError, match="mailto"):
        fetch("mailto:support@example.com")


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - the name http.server calls
        if self.path == "/old":
            self.send_response(302)
            self.send_header("Location", "/page")
            self.end_headers()
            return
        found = self.path == "/page"
        self.send_response(200 if found else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(PAGE if found else b"<title>404</title>")
        type(self).agents.append(self.headers.get("User-Agent"))

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    _Handler.agents = []
    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def test_a_web_page_follows_redirects_and_says_who_is_asking(server):
    page = fetch(f"{server}/old")
    assert page.status == 200 and page.final_url == f"{server}/page"
    assert page.title == "Release Notes"
    assert "liberaqt" in _Handler.agents[-1]


def test_an_error_status_is_a_page_not_an_exception(server):
    page = fetch(f"{server}/missing")
    assert page.status == 404 and not page.ok and page.title == "404"


def test_no_answer_at_all_is_a_fetch_error(server):
    dead = server.rsplit(":", 1)[0] + ":9"     # the discard port: nothing listens there
    with pytest.raises(FetchError):
        fetch(dead + "/x", timeout=2.0)


# ------------------------------------------------------------------ capturing


class FakeSession:
    """Answers the desktop commands from a script; records what it was sent."""

    def __init__(self, supported: bool = True):
        self.timeouts = TimeoutPolicy(0.3)
        self.slowmo = 0.0
        self.calls: list = []
        self.opened: list[dict] = []
        self.supported = supported
        self.capturing = False

    def supports(self, cmd):
        return self.supported or not cmd.startswith("desktop.")

    def call(self, cmd, params=None, timeout=None, selector=None):
        self.calls.append((cmd, params or {}))
        if cmd.startswith("desktop.") and not self.supported:
            raise UnsupportedOperationError(f"unknown command {cmd}")
        if cmd == "desktop.capture_urls":
            self.capturing, self.opened = True, []
            return {"routes": ["QDesktopServices", "ShellExecuteA"],
                    "schemes": params["schemes"], "passthrough": params["passthrough"]}
        if cmd == "desktop.opened_urls":
            return {"urls": list(self.opened), "capturing": []}
        if cmd == "desktop.release_urls":
            self.capturing = False
            return {"released": ["http"], "urls": list(self.opened)}
        raise AssertionError(f"unexpected {cmd}")


def _entry(n: int, url: str = "https://example.com/doc") -> dict:
    return {"url": f"{url}{n}", "scheme": "https", "via": "QDesktopServices",
            "passed_through": False, "sequence": n, "elapsed_ms": 10 * n}


def test_a_capture_sends_its_schemes_and_reports_the_routes():
    session = FakeSession()
    capture = UrlCapture(session, ("https",), passthrough=True).start()
    assert session.calls[0] == ("desktop.capture_urls",
                                {"schemes": ["https"], "passthrough": True})
    assert capture.routes == ("QDesktopServices", "ShellExecuteA") and capture.active


def test_wait_returns_each_url_once_in_order():
    session = FakeSession()
    capture = UrlCapture(session).start()
    session.opened = [_entry(1), _entry(2)]
    assert capture.wait(timeout=0).sequence == 1
    assert capture.wait(timeout=0).sequence == 2
    with pytest.raises(LiberaQtTimeoutError):
        capture.wait(timeout=0)


def test_release_keeps_what_was_recorded_and_stops_asking():
    session = FakeSession()
    with UrlCapture(session) as capture:
        session.opened = [_entry(1)]
    assert not session.capturing
    calls = len(session.calls)
    assert [u.sequence for u in capture.urls] == [1]
    assert len(session.calls) == calls, "a released capture must not ask the agent again"


def test_a_capture_is_released_when_the_block_fails():
    session = FakeSession()
    with pytest.raises(RuntimeError), UrlCapture(session):
        raise RuntimeError("the test failed")
    assert session.calls[-1][0] == "desktop.release_urls"


# ------------------------------------------------------------------ expect_opened


class FakeApp:
    def __init__(self, session):
        self._session = session
        self.window_handles = ["w1"]
        self.children: list[AgentEndpoint] = []

    @property
    def windows(self):
        return [type("W", (), {"_handle": h, "title": h})() for h in self.window_handles]

    @property
    def child_agents(self):
        return list(self.children)

    def supports(self, cmd):
        return self._session.supports(cmd)


def test_a_url_handed_to_the_desktop_is_what_opened():
    app = FakeApp(FakeSession())
    with ExpectOpened(app, timeout=0) as opened:
        app._session.opened = [_entry(1)]
    assert opened.value.kind == "url" and opened.value.url.sequence == 1
    assert app._session.calls[-1][0] == "desktop.release_urls"


def test_a_new_child_process_is_what_opened():
    app = FakeApp(FakeSession())
    app.children = [AgentEndpoint(pid=10, port=1)]
    with ExpectOpened(app, timeout=0) as opened:
        app.children.append(AgentEndpoint(pid=11, port=2))
    assert opened.value == Opened("process", child=AgentEndpoint(pid=11, port=2))


def test_a_new_window_is_what_opened_and_old_ones_are_not():
    app = FakeApp(FakeSession())
    with ExpectOpened(app, timeout=0) as opened:
        app.window_handles.append("w2")
    assert opened.value.kind == "window" and opened.value.window._handle == "w2"


def test_kind_narrows_what_counts():
    app = FakeApp(FakeSession())
    with ExpectOpened(app, timeout=0, kind="window") as opened:
        app._session.opened = [_entry(1)]
        app.window_handles.append("w2")
    assert opened.value.kind == "window"


def test_nothing_opening_names_everything_that_was_watched():
    app = FakeApp(FakeSession())
    with pytest.raises(LiberaQtTimeoutError) as excinfo, ExpectOpened(app, timeout=0):
        pass
    cause = str(excinfo.value.__cause__)
    assert "QDesktopServices, ShellExecuteA" in cause
    assert "child process" in cause and "new window" in cause
    assert app._session.calls[-1][0] == "desktop.release_urls"


def test_an_agent_without_url_capture_still_sees_windows():
    """An older agent has no desktop.* commands; windows and processes need none."""
    app = FakeApp(FakeSession(supported=False))
    with ExpectOpened(app, timeout=0) as opened:
        app.window_handles.append("w2")
    assert opened.value.kind == "window"
    assert not any(cmd.startswith("desktop.") for cmd, _ in app._session.calls)


def test_waiting_for_a_url_on_such_an_agent_says_so():
    app = FakeApp(FakeSession(supported=False))
    with pytest.raises(UnsupportedOperationError), ExpectOpened(app, timeout=0, kind="url"):
        pass


def test_value_is_only_there_after_the_block():
    app = FakeApp(FakeSession())
    expected = ExpectOpened(app, timeout=0)
    with pytest.raises(Exception, match="when the with block ends"):
        _ = expected.value


@pytest.mark.parametrize("schemes, sent", [
    ("https", ["https"]), (["http", "file"], ["http", "file"])])
def test_one_scheme_may_be_given_as_a_text(schemes, sent):
    """``schemes="https"`` was h, t, t, p and s, and no link has one of those: none was caught."""
    session = FakeSession()
    UrlCapture(session, schemes).start()
    assert next(p for cmd, p in session.calls if cmd == "desktop.capture_urls")["schemes"] == sent


def test_an_unknown_kind_is_refused():
    with pytest.raises(ValueError, match="url, process, window"):
        ExpectOpened(FakeApp(FakeSession()), kind="tab")


# ------------------------------------------------------------------ links in rich text

LINKS = [
    {"href": "https://a.example/", "text": "Release Notes", "x": 40, "y": 12, "visible": True},
    {"href": "https://b.example/", "text": "Tutorials", "x": 40, "y": 900, "visible": False},
]


class LinkSession:
    def __init__(self, *links):
        self.timeouts = TimeoutPolicy(0.3)
        self.slowmo = 0.0
        self.calls: list = []
        self.links = list(links) or LINKS

    def call(self, cmd, params=None, timeout=None, selector=None):
        self.calls.append((cmd, dict(params or {})))
        if cmd == "object.find":
            return {"handles": ["o7"]}
        if cmd == "widget.links":
            if (params or {}).get("reveal") == 1:
                return {"links": [LINKS[0], {**LINKS[1], "y": 120, "visible": True}]}
            return {"links": self.links}
        return {}

    def wait_for_idle(self, **kw):
        pass


def test_links_lists_text_target_and_visibility():
    loc = Locator(LinkSession(), parse("QTextBrowser"), "win")
    assert loc.links() == [Link("Release Notes", "https://a.example/", True),
                           Link("Tutorials", "https://b.example/", False)]


def test_click_link_clicks_the_middle_of_the_links_text():
    session = LinkSession()
    Locator(session, parse("QTextBrowser"), "win").click_link("Release Notes")
    click = [p for cmd, p in session.calls if cmd == "input.click"]
    assert click and click[-1]["pos"] == [40, 12]


def test_a_link_out_of_view_is_scrolled_to_first():
    session = LinkSession()
    Locator(session, parse("QTextBrowser"), "win").click_link(href="https://b.example/")
    assert ("widget.links", {"handle": "o7", "reveal": 1}) in session.calls
    click = [p for cmd, p in session.calls if cmd == "input.click"]
    assert click[-1]["pos"] == [40, 120], "clicked where the link was before scrolling"


def test_a_missing_link_lists_the_ones_there_are():
    with pytest.raises(LiberaQtTimeoutError) as excinfo:
        Locator(LinkSession(), parse("QTextBrowser"), "win").click_link("Nope", timeout=0)
    assert "'Release Notes', 'Tutorials'" in str(excinfo.value.__cause__)


def test_click_link_wants_exactly_one_of_text_and_href():
    loc = Locator(LinkSession(), parse("QTextBrowser"), "win")
    with pytest.raises(ValueError):
        loc.click_link()
    with pytest.raises(ValueError):
        loc.click_link("Tutorials", href="https://b.example/")


def test_links_that_read_the_same_are_one_only_if_they_lead_to_one_place():
    """The first was followed, wherever it led: a page has many a "here" and "more"."""
    first = {**LINKS[0], "text": "more"}
    elsewhere, again = {**first, "href": "https://b.example/", "x": 80}, {**first, "x": 120}
    session = LinkSession(first, elsewhere, again)
    browser = Locator(session, parse("QTextBrowser"), "win")
    with pytest.raises(LiberaQtTimeoutError, match="Give the href") as excinfo:
        browser.click_link("more", timeout=0)
    assert ("3 links read 'more', and lead to different places: 'https://a.example/', "
            "'https://b.example/'") in str(excinfo.value)
    browser.click_link(href="https://b.example/")

    session.links = [first, again]
    browser.click_link("more")
    assert [p["pos"] for cmd, p in session.calls if cmd == "input.click"] == [[80, 12], [40, 12]]


def test_the_package_exports_the_desktop_types():
    import liberaqt

    for name in ("OpenedUrl", "Opened", "Page", "UrlCapture", "fetch", "FetchError"):
        assert hasattr(liberaqt, name), name
    assert Path(liberaqt.__file__).name == "__init__.py"
