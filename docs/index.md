# LiberaQT

Modern UI automation for **Qt desktop applications**, scoped narrowly on purpose: Python as
the only test language, Qt 5.15 and 6.5 to 6.13, Windows and Linux, QWidget and QML.

```python
from liberaqt import liberaqt, expect

with liberaqt() as lq:
    app = lq.launch(r"C:\Qt\6.7.3\mingw_64\bin\assistant.exe")
    win = app.window(title="Qt Assistant")

    win.menu("Edit > Find in Text...").trigger()
    win.locator("QCheckBox[text='Case Sensitive']").check()

    expect(win.locator("CentralWidget")).to_be_visible()
```

No sleeps, no coordinates, no screen scraping. Every action waits for the object to exist, become
visible and become enabled, then waits for the application to settle afterwards.

!!! tip "The tutorial's examples are tested"
    `tests/e2e/qt/test_docs_examples.py` runs the code in [Your first test](getting-started/first-test.md)
    against a real Qt Assistant, so a selector that stops existing fails a test rather than wasting
    your afternoon.

## How it is different from a screen-level tool

LiberaQT does not look at pixels. A small C++ agent is loaded **into** the application under test
through Qt's own generic-plugin mechanism, and exposes the live `QObject` tree over a loopback
JSON socket:

```
pytest / script (Python) ──JSON over TCP──► liberaqt agent (C++ Qt plugin) ──► QObject tree
```

That has three consequences worth understanding before you write a test:

- **Selectors address real objects.** `QPushButton[text='Apply']` matches an actual widget, so a
  test survives the window being moved, resized, or restyled.
- **Input goes through Qt's own input path.** Clicks are delivered via `QWindowSystemInterface`,
  the same seam a platform plugin pushes real input through, so hit-testing, hover, the implicit
  grab between press and release, popup dismissal and modal blocking all behave as they do for a
  human. Widgets even see `spontaneous()` events.
- **The application must be able to load a plugin.** A statically-linked Qt application cannot be
  instrumented this way at all. [`liberaqt doctor`](guide/cli.md#doctor) tells you in one command.

## What is proven, and what is not

This project is honest about its state, because a test framework that overstates itself wastes
your afternoon rather than its own.

| Area | State |
|------|-------|
| Widget discovery, selectors, actions, item views, menus | Working, exercised against real applications |
| Auto-waiting and retrying assertions | Working, except that waiting for idle does not include animations |
| Out-of-process children, including a different CPU architecture | Working — see [Child processes](guide/child-processes.md) |
| Linux: X11, Wayland desktops, no display at all, the Qt of a distribution | Working — [Linux](guide/linux.md) says what has been tried and what has not |
| QML **discovery** — locators reach Quick items, read properties | Working, Qt Quick Controls included |
| QML **keys and screenshots** — typing at a `QQuickItem`, grabbing a Quick window or item | Working |
| QML **mouse** — clicking, hovering, dragging at a `QQuickItem` | Not implemented; raises `UnsupportedOperationError` — see [Troubleshooting](troubleshooting.md#qml-discovery-keys-and-screenshots-work-the-mouse-does-not) |
| A Qt Quick scene inside a `QQuickWidget` | Not reached; the `QQuickWidget` itself can be found and screenshotted — see [Troubleshooting](troubleshooting.md#qml-discovery-keys-and-screenshots-work-the-mouse-does-not) |
| `quick.evaluate` and the other `quick.*` commands | Not implemented |
| The recorder (`liberaqt record`) | Not wired up; fails immediately |

Ask the agent rather than trusting this table, which is a snapshot:

```python
app.capabilities["commands"]        # every command this agent registered
app.supports("quick.evaluate")      # False on a current build
```

## Where to go next

<div class="grid cards" markdown>

- :material-download: **[Install](getting-started/install.md)**

    Get the client and an agent matching your application's Qt build.

- :material-rocket-launch: **[Your first test](getting-started/first-test.md)**

    Drive a real application end to end, in about ten minutes.

- :material-lightbulb: **[How it works](getting-started/concepts.md)**

    Injection, the object tree, auto-waiting — the mental model.

- :material-help-circle: **[Troubleshooting](troubleshooting.md)**

    Silent failures and what they actually mean.

</div>
