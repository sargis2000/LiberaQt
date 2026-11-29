# Documentation and links

A Help menu, an "online documentation" button or a link on a start page usually opens something
the application does not own: a page in the browser, a PDF in a viewer, another program. No
agent can see into those. What it can see is the hand-off, and that is enough to test the two
things that matter: **the application opened what it should**, and **what it opened is there**.

## The four ways documentation opens

| How it opens | Example | How a test sees it |
|---|---|---|
| Handed to the desktop: a browser or viewer | Libero's *Help > Release Notes* | `expect_opened()` gives `kind == "url"`; `.url.fetch()` reads the page |
| Another Qt program, started as a child | Qt Linguist's *Help > Manual* starts Qt Assistant | `kind == "process"`; `app.attach_child()` drives it |
| A window inside the application | *Help > About* | `kind == "window"` |
| A page shown in place, in the application's own view | Libero's Start Page | the view's text, with `expect` or a property |

You do not have to know in advance which one an entry uses:

```python
with app.expect_opened() as opened:
    win.menu("Help > Help Topics").trigger()

target = opened.value
if target.kind == "url":
    page = target.url.fetch()
    assert page.title == "Libero SoC Design Suite Help Documentation"
elif target.kind == "process":
    viewer = app.attach_child(target.child)
    viewer.wait_for_window(title="Qt Assistant")
elif target.kind == "window":
    target.window.close()
```

`expect_opened()` runs the block's actions, then waits (10 s by default) for the first of the
three to appear. Pass `kind="url"` and the like to accept only one. When nothing opens, the
`TimeoutError`'s cause names every place it watched.

## Nothing actually opens

While the block runs, a URL handed to the desktop is **captured instead of opened**: the
application is told it succeeded, and no browser tab appears -- which is what a test on a build
machine wants, and what lets one test open fifty links. Pass `passthrough=True` to have each one
opened as well, exactly as it would have been.

To collect several, keep one capture open across them:

```python
with app.capture_urls() as capture:
    for entry in ("Release Notes", "Known Issues"):
        win.menu(f"Help > {entry}").trigger()
        opened = capture.wait()
        assert opened.fetch().ok, opened.url
```

Each `OpenedUrl` carries the `url` exactly as a browser would get it, its `local_file` for a
document on disk, and `via` -- the route it was handed over by.

## Reading the page

`OpenedUrl.fetch()` -- or `liberaqt.fetch(url)` for any URL -- reads what the desktop would have
shown, with Python's standard library, the same way on Windows, Linux and macOS:

```python
page = opened.fetch()
page.ok            # a local file, or any status below 400
page.status        # the HTTP status; None for a local file
page.final_url     # after redirects
page.title         # the HTML <title>
page.text          # the text a reader sees, one block per line
```

A server that answers with an error is still a `Page` -- check `page.ok`. Only when there is
nothing to read at all (no such file, no route to the host, no answer in time) does it raise
`FetchError`.

!!! warning "A fetch is the browser's first request, not the rendered page"
    No JavaScript runs. A page that builds its content in script shows less than in a browser,
    and a help system that picks its topic in script (an Oxygen WebHelp `contextId`, say)
    cannot be resolved to that topic. Two consequences for assertions:

    * **Assert the title, not just the status.** Some documentation hosts answer `200` with a
      "Content not found" page for a link that is broken.
    * **A `403` from a CDN's bot protection is not a verdict.** It says the server declines to
      be read by a program, not that the link is wrong. Skip it as unverifiable rather than
      passing or failing it -- and check it in a browser.

## Following a link in rich text

A link in a `QTextBrowser` or `QTextEdit` has no widget of its own, so it cannot be a locator.
List them, and follow one by its text or its target; it is scrolled into view if need be and
clicked like any user would:

```python
start = win.locator("QTextBrowser#infoBrowser")
[link.text for link in start.links()]
with app.expect_opened() as opened:
    start.click_link("Libero SoC Release Notes on the Web")
assert opened.value.url.via == "QDesktopServices"
```

Links in a `QLabel` are not reachable this way.

## What is seen, and on which platform

| Route | Where | Seen |
|---|---|---|
| `QDesktopServices::openUrl` | every platform | yes |
| `ShellExecute` / `ShellExecuteEx` (`A` and `W`) | Windows | yes, for an *open* of a URL or a document |
| A browser started as a program: `QProcess`, `CreateProcess`, `system("xdg-open ...")` | any | **no** |
| A shell function looked up with `GetProcAddress`, or in a module loaded after the capture started | Windows | **no** |

The capture needs an agent built with it: `app.supports("desktop.capture_urls")` says so. With an
older agent, `expect_opened()` still reports windows and child processes, and asking for
`kind="url"` raises `UnsupportedOperationError`.

!!! note "A capture never outlives the test"
    Without passthrough, a running capture sends the application's links nowhere. It is released
    when the `with` block ends, and the agent releases it on its own when the test's connection
    goes away, so a test that dies mid-capture leaves the application working.
