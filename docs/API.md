# LiberaQT — Python API design

Design target: a test written against `liberaqt` should read like a description of what a user
does, and a developer who has never seen the tool should be able to guess the method name.

!!! note "This is a design document, not a reference"
    It says what shape the API has, and why. Every call with all it takes is in the
    [Python API reference](reference/api.md), which is generated from the code. What is planned is
    in the [roadmap](ROADMAP.md).

## 1. Hello world

```python
from liberaqt import liberaqt

with liberaqt() as lq:
    app = lq.launch("./build/myapp", args=["--no-splash"])
    win = app.window(title="Login")

    win.locator("QLineEdit#username").fill("sargis")
    win.locator("QLineEdit#password").fill("hunter2")
    win.locator("QPushButton[text='Log in']").click()

    assert win.locator("QLabel#status").text == "Welcome, sargis"
```

## 2. Entry points

```python
lq.launch(executable, args=[], cwd=None, env=None, qt=None,
          object_map=None, timeout=30.0) -> Application
lq.connect(port=..., token=..., timeout=10.0) -> Application   # attach to a running agent
```

`qt=` forces an agent build when auto-detection is ambiguous (e.g. an app that ships two Qt
versions side by side).

## 3. `Application`

| Member | Notes |
| --- | --- |
| `.windows` | list of `Window`, live, the oldest first |
| `.window(title=None, index=None, timeout=...)` | waits for a matching window: the one with the title, or the oldest |
| `.wait_for_window(title, timeout=...)` | the same, under a name that says so |
| `.screenshot(path=None) -> bytes` | the active window; raises without one. `win.screenshot()` works for any window |
| `.logs` | captured qDebug/qWarning stream |
| `.info` | qt version, pid, platform |
| `.close(timeout=5) -> int` | asks it to quit and gives it `timeout` seconds to; ends it when it does not, and at once when it refuses or asks something first. Returns the exit code |
| `.kill() -> int` | ends it without asking |
| `.on(event, callback)` | be told of `"window.opened"`, `"window.closed"` or `"app.about_to_quit"` |

## 4. `Window`

`Window` is a `Locator` root, so everything a locator does works on it.

| Member | Notes |
| --- | --- |
| `.title`, `.geometry`, `.is_active` | properties |
| `.activate()`, `.resize(w, h)`, `.move(x, y)` | |
| `.close()` | as its close button would, so the application may ask something first |
| `.locator(...)`, `.obj("name.from.map")` | element lookup |
| `.screenshot(path=None)` | this window, whatever is in front; `StaleObjectError` once closed |
| `.keyboard`, `.mouse` | window-scoped low-level input |

## 5. `Locator` — lazy, chainable, auto-waiting

Query:

```python
loc.locator(sel)            # descendant
loc.child(sel)              # direct child
loc.filter(has=..., has_text=..., has_not=...)
loc.first / .last / .nth(i)
loc.all() -> list[Locator]  # resolves now
loc.count -> int
```

Actions (each auto-waits for actionability, then waits for idle):

```python
loc.click(button="left", modifiers=None, position=None, count=1)
loc.double_click(); loc.right_click(); loc.hover()
loc.fill(text)              # clear + set + commit  (fast, no per-key events)
loc.type(text, delay=0)     # real key events, for apps with keystroke handlers
loc.press("Ctrl+S")         # or several in turn: "Ctrl+K, Ctrl+C"
loc.clear()
loc.check(); loc.uncheck(); loc.set_checked(bool)     # also a group box, a row's tick box
loc.select_option(text=... | index=...)     # combo boxes
loc.select_item(text=... | row=..., column=...)   # item views
loc.click_header("Price")   # the header of a table's or a tree's column
loc.scroll_into_view(); loc.wheel(dy=...)
loc.drag_to(other_locator)  # drag and drop included
loc.screenshot(path=None)
```

State (read once, as soon as the object is there — use `expect` to wait for what it says):

```python
loc.text; loc.value; loc.is_visible; loc.is_enabled
loc.is_checked; loc.is_partially_checked        # the second for a box with three states
loc.geometry; loc.class_name; loc.object_name
loc["someProperty"]              # read any Q_PROPERTY; a misspelt name raises
loc["someProperty"] = 42         # write any Q_PROPERTY
loc.invoke("myInvokableSlot", 1, "a")
```

Convenience wrappers where the raw property model is too fiddly:

```python
table = win.locator("QTableView#orders")
table.row(has_text="INV-1042")   # that row, wherever sorting or filtering moves it; strict
table.row(has_text="INV-1042").cell("Total").text
table.cell(row=3, column="Total").text
table.to_records()               # whole model as list[dict], for data assertions

tree = win.locator("QTreeView#project")
tree.item("src/main.cpp").click()        # opens its branch and scrolls to it first

win.menu("File > Recent > foo.txt").trigger()
win.menu("Edit > Paste").is_enabled      # opens the menu, reads it, closes it
win.menu("View").entries()
```

## 6. Assertions

```python
from liberaqt import expect

expect(loc).to_be_visible(timeout=5)
expect(loc).to_be_enabled()
expect(loc).to_be_checked()                 # or to_be_partially_checked()
expect(loc).to_have_text("Done")            # exact; white space counts in a field only
expect(loc).to_contain_text("Done")
expect(loc).to_have_property("value", 42)
expect(loc).to_have_count(3)
expect(loc).not_.to_have_text("Loading")    # the object still has to be there
expect(win).to_have_title("Settings")
expect(win.menu("Edit > Paste")).to_be_enabled()
expect(dialog).to_be_hidden()               # closed; a window takes all of these
```

Each retries on a 50 ms poll until timeout, then raises `AssertionError` with the actual value,
the selector, and (on `not_found`) the near-miss list.

## 7. Synchronisation escape hatches

Auto-wait covers most cases. When it does not:

```python
app.wait_for_idle(quiet_ms=200)
loc.wait_for_signal("finished", timeout=3)  # emitted from now on, not by a click before it
lq.set_default_timeout(10)
with lq.timeout(30):
    slow_thing()
```

## 8. pytest integration

```python
# The plugin loads itself through its pytest11 entry point once the package is
# installed. Do NOT add pytest_plugins = ["liberaqt.pytest_plugin"] to a conftest: that
# registers it twice and pytest aborts.

# test_login.py
def test_login(app):                 # fixture launches from liberaqt.toml
    win = app.window(title="Login")
    ...
```

Fixtures: `liberaqt` (session), `app` (function, fresh process), `app_session` (session-scoped for
speed), `win`, `liberaqt_config`. Options: `--liberaqt-exe`, `--liberaqt-qt`, `--liberaqt-headless`,
`--liberaqt-slowmo`, `--liberaqt-trace`, `--liberaqt-timeout`, `--liberaqt-input-mode`. When a test
fails, the plugin writes a picture of every window and the last protocol messages into
`liberaqt-trace/` — the single most useful debugging feature a UI tool can have.

Config file `liberaqt.toml`:

```toml
[liberaqt]
executable = "build/myapp"
args = ["--test-mode"]
qt = "6.7"
object_map = "objects.yaml"
timeout = 5.0
headless = true          # Linux: run under Xvfb / offscreen QPA
```

## 9. CLI

```
liberaqt doctor ./myapp          # its Qt, the agent that matches, whether that can load, display
liberaqt agents list|install|update|remove   # manage installed agent binaries
liberaqt agents kits|build       # Qt kits on this machine, and build an agent from one
liberaqt docs                    # serve this documentation locally
liberaqt inspect ./myapp         # a checked selector for every object; -i for a REPL, --map for an object map
liberaqt run tests/              # thin pytest wrapper with sane defaults
```

## 10. Error taxonomy

```
LiberaQtError
├── LaunchError            (agent never connected; carries AUT stderr)
├── AgentMismatchError     (ABI / Qt version mismatch, with fix command)
├── ConnectionLostError    (the application crashed, or had quit already)
├── ProtocolError          (the agent said something the client does not understand)
├── InvalidArgumentError   (a misspelt button, a count of 0; a ValueError too)
├── SelectorError
│   ├── InvalidSelectorError (does not parse; a ValueError too)
│   ├── ObjectNotFoundError  (+ near-miss candidates)
│   ├── AmbiguousSelectorError (+ all matches with distinguishing props)
│   └── StaleObjectError
├── NotActionableError     (visible=False / enabled=False / obscured-by)
├── LiberaQtTimeoutError   (Python's own TimeoutError too)
│   └── IdleTimeoutError   (the action was performed; the app stayed busy after it)
├── FetchError             (a page or a file that was opened could not be read)
└── UnsupportedOperationError
```

Every message includes the selector, the resolved handle if any, and a one-line "try this" hint.
