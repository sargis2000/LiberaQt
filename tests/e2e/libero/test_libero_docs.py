"""Libero's documentation: every way in opens what it says, and what it opens is there.

Libero shows documentation in four ways, and this covers each, as measured on Libero SoC 2026.1
(Qt 5.15, MSVC, 32-bit) with no project open:

=========================================  ==========================  ======================
Where                                      How it opens                Seen by
=========================================  ==========================  ======================
Help menu: six documentation entries       Windows shell, from non-Qt  ``ShellExecuteA``
Start Page: five links to the web          ``QDesktopServices``        ``QDesktopServices``
Start Page: three local pages              in the Start Page itself    its content view
Help > About Libero                        a window in Libero          ``kind == "window"``
=========================================  ==========================  ======================

The Help menu:

* **Not through Qt.** Every documentation entry on the Help menu calls ``ShellExecuteA`` from
  ``base.dll``, Libero's non-Qt core; ``QDesktopServices`` never sees one. So the capture has to
  intercept the Windows shell too, and does: each URL reports ``via == "ShellExecuteA"``.
* **Each entry says where it goes.** Its ``QAction`` carries a status tip ``Open <target>``, and
  the tests hold Libero to it: what reached the shell must be exactly that target.
* **Two are local**, under ``Designer/doc``, and are read from disk; four are on the web.
* **Release Notes and Known Issues are the same publication.** Both are keyword lookups that
  ``onlinedocs.microchip.com`` redirects, on the server, to one WebHelp page, differing only in
  ``contextId``. The topic a ``contextId`` names is chosen by the page's JavaScript, which a
  fetch does not run, and the map it uses is not published (its URL answers a "Content not found"
  page). So what is verified is the publication and the context, not the topic.
* **onlinedocs answers 200 for a page that does not exist**, with "Content not found" in a page
  titled "404". A status check alone would pass a broken link; the title is asserted instead.
* **Microchip SoC still points at www.microsemi.com**, the domain of the company Microchip
  acquired. It redirects to Microchip's own FPGA page, which is what is checked.
* **www.microchip.com's CDN can answer an automated client "Access Denied" (HTTP 403).** Seen
  once while probing, then not again; the library's fetch, which says plainly what it is, has
  been answered since. A 403 is reported as unverifiable and skipped -- never passed, and never
  worked around.

The Start Page:

* **Its links are rich text in a ``QTextBrowser``**, with no widget of their own, so they are
  followed with ``Locator.click_link``, which aims a real click at the link's text.
* **The web links go through Qt.** ``Aqstpage::StartPage`` handles ``anchorClicked`` itself
  (``openExternalLinks`` is off) and calls ``QDesktopServices::openUrl`` -- the route that works
  the same way on Linux.
* **The local links stay inside.** "Welcome to Libero SoC", "Libero SoC Quickstart" and "Libero
  SoC Interface Description" load ``Designer/data/startpage/*.html`` into the Start Page's own
  unnamed content view; nothing reaches the desktop, and ``source`` stays empty, so the view's
  text is what is checked.

Read-only, and nothing opens in a browser: the capture swallows every URL, and the page is read
from Python. The online checks need the network, and skip when there is none.
"""

from __future__ import annotations

import functools
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from libero_ui import LiberoApp  # noqa: E402

from liberaqt import FetchError, LiberaQt, OpenedUrl, fetch  # noqa: E402
from liberaqt.waits import wait_until  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _asked_for_by_path(request):
    """Refuse to launch Libero unless the live-suite gate let this file through."""
    consented = getattr(request.config, "_liberaqt_live_consent", frozenset())
    if Path(request.node.path).resolve() not in consented:
        pytest.skip("Libero runs only when asked for by path: pytest tests/e2e/libero")


#: Every documentation entry on the Help menu, and the title its page must have.
DOCS = {
    "Help Topics": "Libero SoC Design Suite Help Documentation",
    "Reference Manuals": "Welcome to Libero SoC Design Suite Help Documentation",
    "Release Notes": "Libero SoC Design Suite Release Notes",
    "Known Issues": "Libero SoC Design Suite Release Notes",
    "Microchip Technical Support": "Support for FPGAs and PLDs | Microchip Technology",
    "Microchip SoC": "FPGAs and PLDs | Microchip Technology",
}

LOCAL = ("Help Topics", "Reference Manuals")

#: The context each onlinedocs entry must arrive at; it selects the topic inside the publication.
CONTEXTS = {"Release Notes": "LIBERO_RN", "Known Issues": "LiberoKI"}

#: Marketing pages, on www.microchip.com, where a page that answers names what it is in its title.
WEB = ("Microchip Technical Support", "Microchip SoC")


@pytest.fixture(scope="module")
def libero():
    with LiberaQt(default_timeout=20.0) as lq:
        yield LiberoApp.launch(lq)


@pytest.fixture(scope="module")
def opened(libero) -> dict[str, OpenedUrl]:
    """Trigger every documentation entry once, each in its own capture, and keep what opened.

    A failure is stored rather than raised, so it fails the tests for that entry alone.
    """
    win = libero.main
    found: dict = {}
    for entry in DOCS:
        try:
            with libero.app.expect_opened(timeout=15.0) as expected:
                win.menu(f"Help > {entry}").trigger()
            found[entry] = expected.value
        except Exception as exc:  # noqa: BLE001 - reported by the test for this entry
            found[entry] = exc
    return found


def _opened(opened, entry):
    value = opened[entry]
    if isinstance(value, Exception):
        raise value
    return value


def _promised(libero, entry: str) -> str:
    """The target Libero's own status tip names for an entry: ``Open <target>``."""
    tip = libero.main.locator(f"QAction[text='{entry}']").first["statusTip"]
    assert tip.startswith("Open "), f"{entry!r} has the status tip {tip!r}"
    return tip[len("Open "):]


@functools.cache
def _online() -> bool:
    """Whether the documentation host answers at all, which tells offline from a dead link."""
    try:
        return fetch("https://onlinedocs.microchip.com/", timeout=15.0).status is not None
    except FetchError:
        return False


# ------------------------------------------------------------------ the menu


def test_the_help_menu_offers_every_documentation_entry(libero):
    entries = libero.main.menu("Help").entries()
    missing = [entry for entry in DOCS if entry not in entries]
    assert not missing, f"the Help menu has no {missing}; it has {entries}"


# ------------------------------------------------------------------ what opens


@pytest.mark.parametrize("entry", list(DOCS))
def test_the_entry_hands_its_target_to_the_desktop(libero, opened, entry):
    """Each entry opens something outside Libero -- not a window, not a child Qt program."""
    target = _opened(opened, entry)
    assert target.kind == "url", f"{entry!r} opened a {target.kind}, not a URL: {target}"
    url = target.url
    assert url.via == "ShellExecuteA", f"{entry!r} now opens through {url.via}"
    assert not url.passed_through, "the capture let a browser open"


@pytest.mark.parametrize("entry", list(DOCS))
def test_the_entry_opens_what_its_status_tip_promises(libero, opened, entry):
    url = _opened(opened, entry).url
    promised = _promised(libero, entry)
    if url.local_file:
        assert Path(url.local_file).resolve() == Path(promised).resolve(), (
            f"{entry!r} promises {promised} and opened {url.local_file}")
    else:
        assert url.url == promised, f"{entry!r} promises {promised} and opened {url.url}"


# ------------------------------------------------------------------ what is there


@pytest.mark.parametrize("entry", LOCAL)
def test_the_local_document_is_there(libero, opened, entry):
    url = _opened(opened, entry).url
    assert url.scheme == "file" and url.path is not None
    page = url.fetch()
    assert page.title == DOCS[entry]
    assert len(page.text) > 500, f"{url.path} has almost no text: {page.text[:200]!r}"


@pytest.mark.parametrize("entry", list(CONTEXTS))
def test_the_online_document_is_there(libero, opened, entry):
    url = _opened(opened, entry).url
    if not _online():
        pytest.skip("onlinedocs.microchip.com is unreachable from here; offline?")
    page = url.fetch()
    assert page.ok, f"{url.url} answered {page.status}"
    assert page.title == DOCS[entry], (
        f"{entry!r} arrived at {page.final_url}, titled {page.title!r}")
    assert f"contextId={CONTEXTS[entry]}" in page.final_url


@pytest.mark.parametrize("entry", WEB)
def test_the_web_page_is_there(libero, opened, entry):
    """A page that does not answer is a broken link; one that refuses automated clients is skipped.

    A 403 is the server declining to be read by a program, which says nothing about whether the
    link is right, so it is reported as unverifiable rather than passed or failed.
    """
    url = _opened(opened, entry).url
    if not _online():
        pytest.skip("Microchip's hosts are unreachable from here; offline?")
    page = url.fetch(timeout=30.0)     # FetchError -- no answer while the network is up -- fails
    if page.status == 403:
        pytest.skip(f"{url.url} answered 403 to an automated client; check it in a browser")
    assert page.ok, f"{url.url} answered {page.status}"
    assert page.title == DOCS[entry], (
        f"{entry!r} arrived at {page.final_url}, titled {page.title!r}")
    assert page.final_url.startswith("https://www.microchip.com/"), page.final_url


# ------------------------------------------------------------------ one capture, every entry


def test_one_capture_records_every_entry_in_order(libero):
    """capture_urls() across several actions: one URL each, in the order they were opened."""
    win = libero.main
    with libero.app.capture_urls() as capture:
        assert "ShellExecuteA" in capture.routes, capture.routes
        got = []
        for entry in DOCS:
            win.menu(f"Help > {entry}").trigger()
            got.append(capture.wait(timeout=15.0))
    assert [u.sequence for u in got] == list(range(1, len(DOCS) + 1))
    assert len({u.url for u in got}) == len(DOCS), "two entries opened the same URL"
    assert capture.urls == got, "release returned something other than what was waited for"


# ------------------------------------------------------------------ the Start Page

#: Its links to the web, and the title of the page each one reaches.
START_WEB = {
    "Libero SoC Release Notes on the Web": "Libero SoC Design Suite Release Notes",
    "Libero Tutorials": "Microchip Technology, Inc. - YouTube",
    "Product Tutorials": "Programmable Logic, FPGAs and SoC",
    "Training Webcasts": "Microchip Technology Inc. - FPGAs and SoCs",
    "Microchip SoC Website": "FPGAs and PLDs | Microchip Technology",
}

#: Its local pages, and the first line the content view shows once one is loaded.
START_LOCAL = {
    "Libero SoC Quickstart": "Libero SoC Quickstart",
    "Libero SoC Interface Description": "Libero SoC Interface Description",
    "Welcome to Libero SoC": "Libero® SoC Design Suite v2026.1 Welcome Page",
}


@pytest.fixture(scope="module")
def start_links(libero):
    return libero.main.locator("Aqstpage::StartPage QTextBrowser#infoBrowser")


def _content_view(libero):
    """The Start Page's unnamed QTextBrowser, where its local pages are shown."""
    views = [view for view in libero.main.locator("Aqstpage::StartPage QTextBrowser").all()
             if not view["objectName"]]
    assert len(views) == 1, f"expected one unnamed content view, found {len(views)}"
    return views[0]


def _first_line(view) -> str:
    return next((line.strip() for line in (view["plainText"] or "").splitlines() if line.strip()),
                "")


def test_the_start_page_offers_every_documentation_link(start_links):
    texts = [link.text for link in start_links.links()]
    missing = [t for t in [*START_WEB, *START_LOCAL] if t not in texts]
    assert not missing, f"the Start Page has no {missing}; it has {texts}"


@pytest.mark.parametrize("text", list(START_WEB))
def test_a_start_page_web_link_opens_through_qt(libero, start_links, text):
    href = next(link.href for link in start_links.links() if link.text == text)
    with libero.app.expect_opened(timeout=15.0) as opened:
        start_links.click_link(text)
    target = opened.value
    assert target.kind == "url", f"{text!r} opened a {target.kind}: {target}"
    assert target.url.via == "QDesktopServices", f"{text!r} now opens through {target.url.via}"
    assert target.url.url == href, f"{text!r} links to {href} and opened {target.url.url}"

    if not _online():
        pytest.skip("Microchip's hosts are unreachable from here; offline?")
    page = target.url.fetch(timeout=30.0)
    if page.status == 403:
        pytest.skip(f"{href} answered 403 to an automated client; check it in a browser")
    assert page.ok, f"{href} answered {page.status}"
    assert page.title == START_WEB[text], f"{text!r} reached {page.final_url}, {page.title!r}"


@pytest.mark.parametrize("text", list(START_LOCAL))
def test_a_start_page_local_link_shows_its_page_in_place(libero, start_links, text):
    view = _content_view(libero)
    with libero.app.capture_urls() as capture:
        start_links.click_link(text)
        wait_until(lambda: _first_line(view) == START_LOCAL[text], timeout=10.0,
                   description=f"the Start Page to show {text!r}")
    assert capture.urls == [], f"{text!r} also handed something to the desktop: {capture.urls}"
    shown = view["plainText"]
    assert "�" not in shown, f"{text!r} shows undecodable characters: {shown[:200]!r}"
    assert len(shown) > 300, f"{text!r} shows almost nothing: {shown!r}"


# ------------------------------------------------------------------ About


def test_about_opens_a_window_inside_libero(libero):
    with libero.app.expect_opened(timeout=15.0) as opened:
        libero.main.menu("Help > About Libero").trigger()
    target = opened.value
    assert target.kind == "window", f"About opened a {target.kind}: {target}"
    try:
        assert target.window.title == "About Libero"
    finally:
        target.window.close()
