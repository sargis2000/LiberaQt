# LiberaQT 0.1.x API

The public calls, taken from the signatures of the installed package. What stands after a `*` is
given by its name, as in `loc.click(button="right")`; by its position alone it raises `TypeError`.
`timeout=None` means "use the session default" (5 s unless `default_timeout`, `liberaqt.toml` or
`--liberaqt-timeout` changes it), and `timeout=0` means exactly one attempt. `mode=` is `"native"`
(the default) or `"synthetic"`. To check any signature against the installed version, run
`python -c "import liberaqt; help(liberaqt.Locator)"`.

## Entry points

```python
from liberaqt import liberaqt, LiberaQt, expect, LiberaQtError, LiberaQtTimeoutError

with liberaqt(default_timeout=15.0) as lq:        # or LiberaQt(default_timeout=..., slowmo=..., trace=..., input_mode=...)
    app = lq.launch(exe, ["--arg"], cwd=None, env=None, qt=None,
                    object_map=None, timeout=30.0, headless=False)
    app = lq.connect(port, token="", object_map=None, timeout=10.0)   # attach to an agent that is already running
    with lq.timeout(60):                                 # raise the default for a block
        ...
    lq.set_default_timeout(10.0)
```

Under pytest, use the plugin's `liberaqt` fixture (a session-scoped `LiberaQt`) rather than
constructing one yourself.

On Linux `exe` can be what you would type in a terminal: a name on `PATH`, a link, a script or an
AppImage. The last two do not say which Qt is behind them, so pass `qt="5.15"`. On a Wayland desktop
the application is started on X11, unless `QT_QPA_PLATFORM` says otherwise.

Qt does not scale the application to the screen: on one set to 125% or 150% it can be smaller than
when its users start it. `env={"QT_ENABLE_HIGHDPI_SCALING": "1"}` shows it as they see it.

## Application

| Call | Notes |
|---|---|
| `app.window(title=None, *, index=None, timeout=None)` | an existing window, waited for until the timeout. `title` must match exactly; several with that title are refused, unless `index=` chooses one, counted from the oldest. Without a title, the window that opened first |
| `app.wait_for_window(title, *, timeout=None)` | a window that is about to appear, by its exact title |
| `app.windows` | **property**, a list. `app.windows()` raises `TypeError`. `dlg in app.windows` says whether a window is still open |
| `app.wait_for_idle(*, timeout=None, quiet_ms=None)` | event queue drained. Does not wait for worker threads |
| `app.set_input_mode("native" \| "synthetic")` | session default for input |
| `app.capabilities`, `app.supports("cmd.name")` | what the loaded agent actually implements |
| `app.qt_version`, `app.agent_version`, `app.pid`, `app.is_running`, `app.info` | `app.info["platform"]` is Qt's platform plugin: `windows`, `xcb`, `offscreen` |
| `app.logs` | the application's stdout/stderr lines (not its child processes') |
| `app.screenshot(path=None)` | PNG of the *active* window only. Raises `UnsupportedOperationError` when the application is in the background, so prefer `win.screenshot()` |
| `app.on("window.opened", callback)` | events: `"window.opened"` and `"window.closed"` when a top-level window is shown or hidden, with its `handle` (the one `app.windows` uses) and `title`; `"app.about_to_quit"`. Any other name is refused |
| `app.child_agents`, `app.wait_for_child_agent(*, pid=None, timeout=30.0)` | agents in child processes that are still running |
| `app.attach_child(endpoint=None, *, pid=None, object_map=None, timeout=30.0)` | returns an `Application` for that child. `timeout` is for one to appear and to answer, which it does once it has started up |
| `app.close(*, timeout=5.0)` | asks the application to quit, gives it that long, and returns its exit code. One that asks something first, or does not quit, is ended. One from `lq.connect()` is left running |
| `app.kill()` | ends it without asking. Returns the exit code |
| `with app.expect_opened(*, kind=None, timeout=10.0, passthrough=False) as opened:` | what the block's actions opened: `opened.value.kind` is `"url"` (handed to a browser or viewer; `.url` is an `OpenedUrl`), `"process"` (a Qt program started as a child; `.child` for `app.attach_child`) or `"window"` (`.window`). Nothing opens in a browser unless `passthrough=True` |
| `with app.capture_urls(*, schemes=("http", "https", "file"), passthrough=False) as capture:` | records every URL or document handed to the desktop: `capture.wait(timeout=10.0)` returns the next one, `capture.urls` all of them, `capture.routes` what is intercepted |

## Window

A `Window` is also a `Locator`, so every call in the next section works on it as well. A window
does not know which `Application` it belongs to: there is no `win.app`, so keep a reference to
`app` if you need it later.

| Call | Notes |
|---|---|
| `win.locator(selector)` | search inside the window |
| `win.obj("section.name")` | a locator from the object map |
| `win.menu("File > Export > PDF...").trigger(*, mode=None)` | exact path, **no retry**. A path that goes on past an ordinary entry is refused before anything is chosen. Several entries of one name are refused too: `"notes.txt [2]"` is the one at place 2 of `entries()`, counted from 0 |
| `win.menu("Edit > Paste").is_enabled`, `.is_checked` | how that entry stands: its menu is opened, read and closed again, because many applications work it out only then. `expect(win.menu(...))` retries it |
| `win.menu("View").entries(*, mode=None)` | the captions in that menu: opened with clicks, read, closed unchosen. `win.menu("")` is the menu bar. A path ending at an entry, not a submenu, raises `UnsupportedOperationError` before any click |
| `win.title`, `win.kind` | `kind` is `"widget"` or `"quick"` |
| `win.is_active`, `win.activate()`, `win.move(x, y)`, `win.resize(w, h)` | |
| `win.close(*, timeout=None)` | what the window's close button does, so the application may ask something first. Refused while a modal dialog keeps the user from it: close that one first |
| `win.tree(*, depth=-1, visual_only=True)` | the raw object tree as a dict. Large |
| `win.inspect(*, depth=-1, include_internal=False)` | a selector for every object in the window, each checked by the agent: what `liberaqt inspect` prints, for a window a script has opened. `print()` it for the table and a summary. A list of suggestions with `.selector`, `.unique`, `.status`, `.hidden` and `.text`. Leaves out Qt's internal parts (`include_internal=True` keeps them) and any window inside this one, which the summary names |
| `win.screenshot(path=None)` | PNG of this window, whatever is in front, a Qt Quick window included. Raises `StaleObjectError` once the window has closed |
| `win.mouse.click(x, y, *, button="left", modifiers=None, count=1, mode=None)` | window coordinates, in the pixels of `geometry`: a screenshot of an application that Qt scales has more. A point outside the window is refused, and so is a window behind a modal dialog. Last resort |
| `win.mouse.move(x, y) / down() / up() / drag(from_xy, to_xy) / wheel(x, y, *, dx=0, dy=0)` | `down()` and `up()` act where the pointer last moved, and the button stays down in between, so move-down-move-up drags. Move at least twice in between: the lists and tables of Qt 5 pick a row up on the second move. `wheel` counts notches; positive `dy` scrolls down |
| `win.keyboard.type(text, *, delay=0.0, chords=True) / press(key, *, count=1) / down(key) / up(key)` | keys go to whatever has focus in this window, a Qt Quick window's focused item included. `down("Shift")` holds it for every `press` and click until `up("Shift")`; the pytest plugin releases what a test left down. An unknown key name raises, and so do keys for a window behind a modal dialog, and typing once the window has closed: `StaleObjectError` |

## Locator

Locators are lazy: nothing is sent to the agent until you act on one or read from it. `if loc:`
raises `TypeError`, since a locator is there whether or not its object is: write `if loc.exists:`.

**Narrowing and navigation**

| Call | Notes |
|---|---|
| `loc.locator(selector)` | search further down. Scoped to one object after `.first`, `.last` or `.nth()` |
| `loc.first`, `loc.last`, `loc.nth(i)` | properties / method. Choosing one match turns strictness off |
| `loc.all()` | resolves now: one locator per match |
| `loc.count` | property. Asks the engine |
| `loc.filter(*, has=None, has_text=None, has_not=None)` | keeps the objects with such a match beneath them, or with none for `has_not=`. On a located object -- an `.all()` element, a row -- it raises `TypeError`: filter before resolving |
| `loc.child(selector)` | a direct child |
| `loc.parent()`, `loc.ancestor(selector)` | move up the tree. Resolve immediately |
| `loc.resolve(*, timeout=None)` | the handle string. Compare handles, not class names -- but not for rows and cells, where one row asked for in two ways has two handles |

**Actions** (each one resolves, checks actionability, acts and then waits for idle)

| Call | Notes |
|---|---|
| `loc.click(*, button="left", modifiers=None, position=None, count=1, timeout=None, mode=None)` | `modifiers="Ctrl+Shift"`, or a list. `position=(x, y)` is counted from the top left corner of the object, row or cell, and one outside it is refused. A misspelt button or modifier is refused as well. Raises `UnsupportedOperationError` at a Qt Quick item |
| `loc.double_click()`, `loc.right_click()`, `loc.hover()` | two `click()` calls are two clicks, however quickly they follow |
| `loc.type(text, *, delay=0.0, chords=True)` | key events, and accepts chords inline: `"abc<Ctrl+A>xyz"`. After a `<Tab>` the text goes on in the next field, as a person's typing does. `chords=False` types a text with a `<b>` in it as it stands. `delay` is the time between two characters. When the window closes before the text is at its end, the rest is typed nowhere, and `StaleObjectError` says how much was typed |
| `loc.press(key, *, count=1)` | `"Return"`, `"Ctrl+A"`, `"Escape"`, `"PageDown"`, or several in turn: `"Ctrl+K, Ctrl+C"`. A letter's key enters the letter: `"d"` a d, `"Shift+D"` a D |
| `loc.fill(text)` | writes a field's text directly, without key events: no `textEdited`, no completer. Refused is what a user could not have entered: anything in a read-only or disabled field, a text that is too long or that the validator rejects, and a text for something that is no field |
| `loc.clear()` | `fill("")` |
| `loc.check()`, `loc.uncheck()`, `loc.set_checked(checked=True)` | a check box, a radio button, a group box's title, a row's tick box. Clicks only if needed, past the dash of a box with three states, and raises when that changes nothing. Something that cannot be ticked, such as an ordinary button, raises `UnsupportedOperationError` |
| `loc.select_option(text=None, *, index=None)` | combo box: clicks it open, then clicks the entry. Refused are a disabled entry and several of one name, for which `index=` is; the same goes for the next two |
| `loc.select_tab(text=None, *, index=None)` | call on the `QTabBar` (or the tab widget) |
| `loc.select_item(text=None, *, row=None, column=None)` | item view row. Also refused where the view lets nothing be selected; `view.row(...).click()` is what a user can do there |
| `loc.spin(steps)` | clicks a spin box's arrows. Refused at the limit, where a click does nothing, and where there are no arrows: `loc.press("Up")` steps those |
| `loc.wheel(*, dx=0, dy=0)` | a positive `dy` scrolls down |
| `loc.click_header(column)` | on a table or a tree: clicks the caption of a column, which sorts in many views |
| `loc.drag_to(target, *, steps=10)` | drag and drop included. A target that is hidden, covered, scrolled away or behind a modal dialog is refused. From one row to another of one view, both have to fit in it at once |
| `loc.context_menu("Delete", *, position=None)` | right-click, then choose the entry. `position=(x, y)` right-clicks that point instead of the centre, for a self-painted canvas |
| `loc.context_menu_entries(path="", *, position=None)` | right-click, read the menu (or the submenu `path` names), close it unchosen |
| `loc.options()`, `loc.tabs()` | a combo box's entries, a tab bar's or tab widget's captions, in index order. Read, not clicked |
| `loc.links()`, `loc.click_link(text=None, *, href=None)` | the hyperlinks in a `QTextBrowser` or `QTextEdit` (`Link(text, href, visible)`), and following one with a real click, scrolled into view first. Several of one text that lead to different places are refused, and the message has their targets for `href=`. Not for a `QLabel` |
| `loc.scroll_into_view()` | only scrolls a `QScrollArea` ancestor; does nothing silently if there is none |
| `loc.highlight(*, duration=1.0)` | draws a box around the object, to check you have the right one. Widgets only, and only one in sight: if it is hidden, behind another tab or scrolled away, this raises and says why |

**Reading state** (properties, except where shown)

`loc.text`, `loc.value` (a slider or spin box; `None` for a text field), `loc.is_visible`,
`loc.is_enabled`, `loc.is_checked`, `loc.is_partially_checked` (the dash of a third state, which is
neither checked nor unchecked), `loc.exists`, `loc.geometry` (`(x, y, w, h)` relative to the
parent), `loc.class_name`, `loc.object_name`, `loc["placeholderText"]` (any Qt property; one that
the object does not have raises, and names close ones), `loc.properties(*, declared_only=False)`,
`loc.methods(*, declared_only=False, callable_only=False)`, `loc.screenshot(path=None)`,
`loc.accessible(*, depth=-1)`. `loc.inspect(*, depth=-1, include_internal=False)` is `win.inspect()`
for one part of a window: each selector is for a locator chained off `loc`.

- **`text` is what the user reads.** A field's is exactly what is in it, and `""` when nothing is; its
  hint is `loc["placeholderText"]`. A caption is without the `&` of its shortcut, a rich text without
  its markup.
- **`is_visible` is whether it shows**, as in `:visible` and `to_be_visible()`: `False` behind another
  tab, in a dock behind another one, in a pane that is pushed shut and without any size. Scrolled out
  of view or covered still counts as shown. `loc["visible"]` is Qt's own property, and can be true for
  what is behind another dock.

**Item views**

| Call | Notes |
|---|---|
| `view.row(has_text=None, *, index=None)` | the rows that contain a text, or the one at a position |
| `view.item(text)` | a tree or list item by its exact text, at any depth |
| `view.cell(row, column)` | `column` is a 0-based int or a header text |
| `view.row(has_text="Widget A").cell("Price")` | a cell of that very row: the column alone |
| `view.headers()` | the columns' names in order. Without a caption it is the number as text, and a second column with the same caption is `"Name [2]"` |
| `view.to_records(*, max_rows=None)` | rows as dicts with those names as keys. Pass `max_rows` for a large model |

Rows, items and cells are locators like any other:

- **Lazy.** The row is looked up when it is used, and an action waits for it. None of these calls takes
  a `timeout=`: say it where the row is used, `row.click(timeout=30)` or
  `expect(row, timeout=30).to_exist()`.
- **Strict.** When several rows match, an action raises `AmbiguousSelectorError` and lists them. Choose
  with `.first`, `.last` or `.nth(i)`, or take `item()` for the exact text. `.all()`, `.count` and
  `.exists` are for however many there are.

Looking a row up and reading it changes nothing in the view. An action on it scrolls to it, and
opens the branch it is in. Until then a row in a closed branch reads `is_visible` as `False`.

A search for a text goes through what the view has open first, then into closed branches, and gives
up after loading a hundred of them, which the error says. In a file tree, search for the folder
first and in that for the file: `tree.item("src").item("main.cpp")`.

Chained off a row (from `row()`, `item()` or `cell()`), `row()`, `item()`, `to_records()` and
`cell(row, column)` work beneath that row: its children are the rows they count, search and read.
`tree.item("Arithmetic").to_records()` is that row's children, and
`tree.row(index=2).cell(0, "Name")` addresses a child by position where names repeat.
`row.locator(...)` finds the widgets shown in a row, and `row.parent()` is its view.

A row that you keep goes on meaning what you asked for: from `row(has_text=...)` or `item()`, the
row that reads that, wherever sorting or filtering has moved it; from an index, whatever is there
when you use it. Once the view has no such row, `.exists` is False, `expect(row).to_be_hidden()`
passes, and an action waits for it and then fails with `ObjectNotFoundError`. `.geometry`,
`.screenshot()` and `.highlight()` of a row cover every column that shows; a cell is one of them.

A row has no properties, methods or signals of its own, so `row["name"]` and `row.invoke()` are
refused: its view has them. Keys go to the view's current row, and a key for any other row is
refused: `row.click()` first, then `row.press("Delete")`.

**Meta-object** (for widgets that draw their own contents)

| Call | Notes |
|---|---|
| `loc.methods()` | slots and `Q_INVOKABLE`s |
| `loc.invoke("method", *args, queued=False)` | call one |
| `loc.wait_for_signal("signalName", *, timeout=None)` | only one that is emitted from now on. What a `click()` did is over when it returns, so never wait for that: assert on its result |
| `loc.call_native(module, symbol, argument, *, signature=...)` | resolves an exported C symbol. A wrong signature crashes the application |

## Assertions

```python
expect(loc).to_exist()
expect(loc).to_be_visible()
expect(loc).to_be_hidden()
expect(loc).to_be_enabled()
expect(loc).to_be_disabled()
expect(loc).to_be_checked(checked=True)
expect(loc).to_be_partially_checked()            # the dash, which passes neither of the two above
expect(loc).to_have_text("exact")
expect(loc).to_contain_text("part")
expect(loc).to_match_text(r"regex")
expect(loc).to_have_value(42)                    # sliders and spin boxes, not text fields
expect(loc).to_have_property("name", value)
expect(loc).to_have_count(0)                     # the reliable way to say "is gone"
expect(win).to_have_title("...")                 # a window takes all of these, and two of its own
expect(win).to_be_active()
expect(dlg).to_be_hidden()                       # waits for a dialog to close
expect(win.menu("Edit > Paste")).to_be_enabled() # or _disabled, _checked, _visible, to_exist
expect(loc).not_.to_have_text("Loading")         # negation keeps retrying
expect(loc, timeout=60).to_have_text("Done")     # or timeout= on the assertion itself
```

Nothing can be read from an object that is not there, so it fails `not_.to_have_text(...)` as well
as `to_have_text(...)`. For something that should be gone, assert `to_have_count(0)`,
`not_.to_exist()` or `to_be_hidden()`.

`to_have_text()` compares what a field holds exactly, white space included. In any other text a run of
white space counts as one space, and none counts at the ends. `to_match_text()` looks for the
expression anywhere in the text, so anchor it with `^` and `$`.

## Waiting outside the application

```python
from liberaqt.waits import wait_until
wait_until(lambda: out_file.exists(), timeout=120, description="export written")   # timeout is required
```

## Reading what was opened

```python
opened = capture.wait()          # an OpenedUrl: .url, .scheme, .via, .local_file, .path
page = opened.fetch()            # or liberaqt.fetch(url): standard library, no browser
page.ok, page.status, page.final_url, page.title, page.text, page.content_type
```

A fetch runs no JavaScript, so assert `page.title` rather than only `page.ok` (some hosts answer
`200` for a missing page), and treat a `403` from a CDN as unverifiable rather than as a result.
`FetchError` means there was nothing to read at all: no file, no host, no answer in time.

## Errors

| Exception (`from liberaqt import ...`) | Retried | Meaning |
|---|---|---|
| `ObjectNotFoundError` | yes | nothing matched |
| `AmbiguousSelectorError` | yes | a strict locator matched several objects |
| `NotActionableError` | yes | found, but hidden, disabled, covered, scrolled away, behind a modal dialog or without geometry |
| `StaleObjectError` | yes | the one object that a locator stood for is gone: a dialog that closed, an element of `.all()`. Not retried when a text was being typed, which is then not begun again |
| `UnsupportedOperationError` | no | the loaded agent does not implement the command, or the object has no such property, method or signal |
| `InvalidArgumentError` | no | a value that means nothing, such as a misspelt button, key, modifier or event. It is a `ValueError` as well |
| `InvalidSelectorError` | no | the selector does not parse, or the regular expression in it does not |
| `LiberaQtTimeoutError` | | what a retried error turns into. The real error is on `__cause__`. It is Python's `TimeoutError` as well. Also raised when the application did not answer an action in time: it may have been done, so it is not sent again |
| `IdleTimeoutError` | no | a `LiberaQtTimeoutError`, but the action **was performed**: the application stayed busy afterwards. An action's `timeout=` does not bound that wait; `with lq.timeout(3):` does |
| `LaunchError`, `AgentMismatchError` | no | the environment; see the `troubleshoot` skill |
| `ConnectionLostError` | no | the application crashed, or had already quit. The action that makes it quit does not raise this |

All of them derive from `LiberaQtError`.
