# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""What an application opens outside itself, and what turns out to be there.

A Help menu, an "online documentation" button or a link in an About box hands a URL or a
document to the desktop, which shows it in a browser or viewer the application knows nothing
about -- so no agent inside a Qt application could ever see the page. What it can see is the
hand-off. While a capture runs, the agent stands in for it and records each URL, and the page
itself is then read from Python with :meth:`OpenedUrl.fetch`, the same way on every platform and
with no browser at all.

The agent intercepts two routes, because real applications use both:

* ``QDesktopServices::openUrl``, through Qt's own ``setUrlHandler`` hook, on every platform.
* On Windows, the shell directly -- ``ShellExecuteA``/``W`` and ``ShellExecuteExA``/``W`` --
  which is how Libero's Help menu opens its pages, from a part of Libero that is not Qt.

Not seen: a browser started as a program (``QProcess``, ``CreateProcess``, ``system("xdg-open
...")`` on Linux), a shell function looked up with ``GetProcAddress``, and a module loaded after
the capture started. :meth:`~liberaqt.application.Application.expect_opened` also watches for the
other two things documentation can open as -- a new window inside the application, or a Qt
application started as a child process -- so a help entry is accounted for whichever it does.
"""

from __future__ import annotations

import mimetypes
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import cached_property
from html.parser import HTMLParser
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .errors import FetchError, LiberaQtError
from .protocol import Cmd
from .waits import retry

if TYPE_CHECKING:
    from .application import Application
    from .launcher import AgentEndpoint
    from .session import Session
    from .window import Window

#: What a capture intercepts unless told otherwise: the web, and local documents.
DEFAULT_SCHEMES = ("http", "https", "file")

#: Browser-compatible in form, so servers that refuse unknown clients outright still answer,
#: and honest about what is asking.
USER_AGENT = "Mozilla/5.0 (compatible; liberaqt documentation check)"

#: What :meth:`~liberaqt.application.Application.expect_opened` can report.
KINDS = ("url", "process", "window")


# ------------------------------------------------------------------ what was opened


@dataclass(frozen=True)
class OpenedUrl:
    """One URL or document the application handed to the desktop.

    Attributes:
        url: The URL, percent-encoded, exactly as it would reach a browser. A local document is
            a ``file:`` URL.
        scheme: Its scheme: ``"https"``, ``"file"``, ...
        via: The route it was handed over by: ``"QDesktopServices"``, or on Windows the shell
            function the application called, such as ``"ShellExecuteA"``.
        passed_through: Whether the desktop was also asked to open it.
        opened_by_desktop: With passthrough, whether the desktop reported success; ``None``
            without.
        local_file: The document's path, for a ``file:`` URL, in this platform's form.
        sequence: 1 for the first URL a capture recorded, 2 for the next, and so on.
        elapsed_ms: Milliseconds after the capture started.
    """

    url: str
    scheme: str
    via: str
    passed_through: bool = False
    opened_by_desktop: bool | None = None
    local_file: str | None = None
    sequence: int = 0
    elapsed_ms: int = 0

    @classmethod
    def from_agent(cls, entry: dict) -> OpenedUrl:
        """Build one from an entry of ``desktop.opened_urls``.

        Args:
            entry: The agent's description of one URL.

        Returns:
            The URL it describes.
        """
        return cls(
            url=entry.get("url", ""), scheme=entry.get("scheme", ""), via=entry.get("via", ""),
            passed_through=bool(entry.get("passed_through", False)),
            opened_by_desktop=entry.get("opened_by_desktop"),
            local_file=entry.get("local_file"), sequence=int(entry.get("sequence", 0)),
            elapsed_ms=int(entry.get("elapsed_ms", 0)),
        )

    @property
    def path(self) -> Path | None:
        """The local document, or ``None`` for anything that is not a ``file:`` URL."""
        return Path(self.local_file) if self.local_file else None

    def fetch(self, timeout: float = 20.0) -> Page:
        """Read what the desktop would have shown: the web page, or the local document.

        Args:
            timeout: Seconds to wait for a web server.

        Returns:
            The :class:`Page`. A server that answers with an error status still returns one,
            whose :attr:`~Page.status` says so.

        Raises:
            FetchError: There is nothing to read at all: no such file, no route to the host,
                or no answer in time.
        """
        if self.local_file:
            return _read_file(self.url, Path(self.local_file))
        return fetch(self.url, timeout=timeout)


@dataclass(frozen=True)
class Opened:
    """What an action opened, as :meth:`~liberaqt.application.Application.expect_opened` saw it.

    Exactly one of :attr:`url`, :attr:`child` and :attr:`window` is set, matching :attr:`kind`.

    Attributes:
        kind: ``"url"`` for a URL or document handed to the desktop, ``"process"`` for a Qt
            application started as a child process, ``"window"`` for a new window inside the
            application itself.
        url: What was handed to the desktop.
        child: The child's agent; drive it with
            :meth:`~liberaqt.application.Application.attach_child`.
        window: The new window.
    """

    kind: str
    url: OpenedUrl | None = None
    child: AgentEndpoint | None = None
    window: Window | None = None


# ------------------------------------------------------------------ reading a page


class _HtmlReader(HTMLParser):
    """The title and the text a reader would see, without scripts, styles or the head."""

    _HIDDEN = frozenset({"script", "style", "noscript", "template", "head", "svg"})
    _BLOCKS = frozenset({"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
                         "section", "article", "header", "footer", "table", "ul", "ol", "dt",
                         "dd", "pre", "blockquote", "nav", "main", "aside"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []
        self._hidden = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._in_title = True
        elif tag == "body":
            self._hidden = 0           # a head left unclosed ends here, as a browser decides
        elif tag in self._HIDDEN:
            self._hidden += 1
        elif tag in self._BLOCKS:
            self.text_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag in self._HIDDEN and self._hidden:
            self._hidden -= 1
        elif tag in self._BLOCKS:
            self.text_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        elif not self._hidden:
            self.text_parts.append(data)


_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?([A-Za-z0-9_.:-]+)""", re.I)


@dataclass(frozen=True)
class Page:
    """A web page or local document, as read from where the application pointed.

    Attributes:
        url: What was asked for.
        final_url: Where it ended up after redirects; the same as :attr:`url` for a local file.
        status: The HTTP status, or ``None`` for a local file.
        content_type: The media type, e.g. ``"text/html"`` or ``"application/pdf"``.
        body: The raw bytes.
    """

    url: str
    final_url: str
    status: int | None
    content_type: str
    body: bytes = field(repr=False)

    @property
    def ok(self) -> bool:
        """True for a local file, and for any status below 400."""
        return self.status is None or self.status < 400

    @property
    def is_html(self) -> bool:
        """Whether this is an HTML page, which :attr:`title` and :attr:`text` can read."""
        return "html" in self.content_type.lower()

    @cached_property
    def html(self) -> str:
        """The body as text, in the charset the server or the page itself declares."""
        declared = re.search(r"charset=([\w.:-]+)", self.content_type, re.I)
        meta = _CHARSET.search(self.body[:4096])
        for charset in (declared.group(1) if declared else None,
                        meta.group(1).decode("ascii", "ignore") if meta else None, "utf-8"):
            if not charset:
                continue
            try:
                return self.body.decode(charset, errors="replace")
            except LookupError:
                continue
        return self.body.decode("utf-8", errors="replace")

    @cached_property
    def _read(self) -> _HtmlReader:
        reader = _HtmlReader()
        if self.is_html:
            reader.feed(self.html)
            reader.close()
        return reader

    @property
    def title(self) -> str | None:
        """The HTML ``<title>``, whitespace collapsed; ``None`` when there is none."""
        title = " ".join("".join(self._read.title_parts).split())
        return title or None

    @property
    def text(self) -> str:
        """The text a reader would see, one block per line; empty for anything not HTML.

        Script output is not included: a page that builds its content in JavaScript shows less
        here than in a browser, and one that only redirects in JavaScript shows next to nothing.
        """
        lines = (" ".join(line.split()) for line in "".join(self._read.text_parts).splitlines())
        return "\n".join(line for line in lines if line)


def _read_file(url: str, path: Path) -> Page:
    try:
        body = path.read_bytes()
    except OSError as exc:
        raise FetchError(f"{url}: {exc.strerror or exc}",
                         hint="the application points at a document that is not there",
                         data={"url": url, "path": str(path)}) from exc
    kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return Page(url=url, final_url=url, status=None, content_type=kind, body=body)


def fetch(url: str, timeout: float = 20.0) -> Page:
    """Read a URL the way a browser's first request would: redirects followed, nothing run.

    Pure standard library, so it behaves the same on Windows, Linux and macOS.

    Args:
        url: An ``http``, ``https`` or ``file`` URL.
        timeout: Seconds to wait for a web server.

    Returns:
        The :class:`Page`. An error status is a page too: check :attr:`Page.ok`.

    Raises:
        FetchError: Nothing could be read: no such file, no route to the host, no answer in
            time, or a scheme that cannot be fetched.
    """
    parts = urllib.parse.urlsplit(url)
    if parts.scheme == "file":
        local = urllib.request.url2pathname(urllib.parse.unquote(parts.path))
        if parts.netloc and parts.netloc != "localhost":
            local = f"//{parts.netloc}{local}"
        return _read_file(url, Path(local))
    if parts.scheme not in ("http", "https"):
        raise FetchError(f"{url}: a {parts.scheme!r} URL cannot be fetched",
                         data={"url": url})

    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return Page(url=url, final_url=response.geturl(), status=response.status,
                        content_type=response.headers.get("Content-Type", ""),
                        body=response.read())
    except urllib.error.HTTPError as exc:
        body = exc.read() if exc.fp else b""
        return Page(url=url, final_url=exc.geturl() or url, status=exc.code,
                    content_type=exc.headers.get("Content-Type", "") if exc.headers else "",
                    body=body)
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise FetchError(f"{url}: {reason}", data={"url": url}) from exc


# ------------------------------------------------------------------ capturing


class UrlCapture:
    """A running capture of what the application hands to the desktop.

    Obtained from :meth:`~liberaqt.application.Application.capture_urls`, already started. Use
    it as a context manager so the capture is always released: while it runs, the application's
    links go to the capture rather than to a browser, unless ``passthrough`` was asked for.

    Args:
        session: The application's session.
        schemes: The URL schemes to intercept; ``"file"`` also covers documents opened by path.
        passthrough: Also let the desktop open each one, as it would have without a capture.
    """

    def __init__(self, session: Session, schemes: Iterable[str] = DEFAULT_SCHEMES,
                 passthrough: bool = False):
        self._session = session
        self.schemes = tuple(schemes)
        self.passthrough = passthrough
        #: The routes the agent intercepts, e.g. ``("QDesktopServices", "ShellExecuteA")``.
        self.routes: tuple[str, ...] = ()
        self._active = False
        self._seen: list[OpenedUrl] = []
        self._taken = 0

    def start(self) -> UrlCapture:
        """Start capturing, forgetting anything an earlier capture recorded.

        Returns:
            This capture.

        Raises:
            UnsupportedOperationError: The agent predates URL capture.
        """
        out = self._session.call(Cmd.DESKTOP_CAPTURE_URLS,
                                 {"schemes": list(self.schemes), "passthrough": self.passthrough})
        self.routes = tuple(out.get("routes", ()))
        self._active, self._seen, self._taken = True, [], 0
        return self

    def release(self) -> list[OpenedUrl]:
        """Stop capturing, and give the application's links back to the desktop.

        Returns:
            Everything the capture recorded, oldest first.
        """
        if self._active:
            self._active = False
            out = self._session.call(Cmd.DESKTOP_RELEASE_URLS)
            self._seen = [OpenedUrl.from_agent(e) for e in out.get("urls", [])]
        return list(self._seen)

    @property
    def active(self) -> bool:
        """Whether the capture is still running."""
        return self._active

    @property
    def urls(self) -> list[OpenedUrl]:
        """Everything opened so far, oldest first."""
        if self._active:
            out = self._session.call(Cmd.DESKTOP_OPENED_URLS)
            self._seen = [OpenedUrl.from_agent(e) for e in out.get("urls", [])]
        return list(self._seen)

    def wait(self, timeout: float = 10.0) -> OpenedUrl:
        """Wait for the next URL that :meth:`wait` has not returned yet.

        Args:
            timeout: Seconds to wait.

        Returns:
            The URL.

        Raises:
            TimeoutError: Nothing new was opened in time.
        """
        def once() -> OpenedUrl:
            urls = self.urls
            if len(urls) > self._taken:
                return urls[self._taken]
            raise LiberaQtError(f"nothing handed to the desktop through {_routes(self.routes)}")

        found = retry(once, timeout=timeout, description="a URL to be opened")
        self._taken += 1
        return found

    def __enter__(self) -> UrlCapture:
        if not self._active:
            self.start()
        return self

    def __exit__(self, exc_type: Any, *exc: Any) -> None:
        try:
            self.release()
        except LiberaQtError:
            # The application may have gone -- the agent releases a capture when its client
            # disconnects -- and the error that brought us here says more than this one.
            if exc_type is None:
                raise

    def __repr__(self) -> str:
        state = "running" if self._active else "released"
        return f"<UrlCapture {state} {','.join(self.schemes)} via {_routes(self.routes)}>"


def _routes(routes: Iterable[str]) -> str:
    return ", ".join(routes) or "no route"


class ExpectOpened:
    """Waits, at the end of a ``with`` block, for whatever the block made the application open.

    Obtained from :meth:`~liberaqt.application.Application.expect_opened`; see there.

    Args:
        app: The application acting.
        timeout: Seconds to wait after the block for something to open.
        kind: Wait only for this kind -- ``"url"``, ``"process"`` or ``"window"`` -- or for
            whichever comes first when ``None``.
        schemes: The URL schemes to intercept.
        passthrough: Also let the desktop open a captured URL.
    """

    def __init__(self, app: Application, timeout: float = 10.0, kind: str | None = None,
                 schemes: Iterable[str] = DEFAULT_SCHEMES, passthrough: bool = False):
        if kind is not None and kind not in KINDS:
            raise ValueError(f"kind must be one of {', '.join(KINDS)}, not {kind!r}")
        self._app = app
        self.timeout = timeout
        self.kind = kind
        self._capture = UrlCapture(app._session, schemes, passthrough)
        self._windows: set[str] = set()
        self._children: set[int] = set()
        self._value: Opened | None = None

    @property
    def value(self) -> Opened:
        """What was opened. Available once the ``with`` block has finished."""
        if self._value is None:
            raise LiberaQtError("expect_opened().value is set when the with block ends",
                                hint="read it after the block, not inside it")
        return self._value

    @property
    def routes(self) -> tuple[str, ...]:
        """The routes URLs were intercepted on, as the agent reported them."""
        return self._capture.routes

    def __enter__(self) -> ExpectOpened:
        self._windows = {w._handle for w in self._app.windows}
        self._children = {e.pid for e in self._app.child_agents}
        # An agent from before URL capture can still answer for windows and child processes;
        # only a wait for a URL needs it, and that one says so rather than waiting in vain.
        if self._app.supports(Cmd.DESKTOP_CAPTURE_URLS) or self.kind == "url":
            self._capture.start()
        return self

    def __exit__(self, exc_type: Any, *exc: Any) -> None:
        try:
            if exc_type is None:
                self._value = retry(self._look, timeout=self.timeout, poll=0.1,
                                    description="something to open")
        finally:
            try:
                self._capture.release()
            except LiberaQtError:
                if exc_type is None and self._value is None:
                    raise

    def _look(self) -> Opened:
        want = self.kind
        if want in (None, "url") and self._capture.active:
            urls = self._capture.urls
            if urls:
                return Opened("url", url=urls[0])
        if want in (None, "process"):
            children = [e for e in self._app.child_agents if e.pid not in self._children]
            if children:
                return Opened("process", child=children[0])
        if want in (None, "window"):
            windows = [w for w in self._app.windows if w._handle not in self._windows]
            if windows:
                return Opened("window", window=windows[0])
        looked = {
            "url": (f"no URL handed to the desktop through {_routes(self._capture.routes)}"
                    if self._capture.active
                    else "URLs not watched: this agent predates desktop.capture_urls"),
            "process": "no Qt application started as a child process",
            "window": "no new window in the application",
        }
        raise LiberaQtError("; ".join(text for k, text in looked.items()
                                      if want in (None, k)))
