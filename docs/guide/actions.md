# Actions

Every action resolves its locator, checks the object is actionable, performs the action, and waits
for the UI to settle. You never add a sleep.

## Mouse

```python
loc.click()
loc.click(button="right")
loc.click(modifiers=["ctrl", "shift"])
loc.double_click()
loc.hover()
loc.wheel(dy=-3)                    # notches; positive scrolls down, positive dx right
loc.drag_to(other)
```

Two calls of `click()` are two clicks, however quickly they follow each other. Ask for a double
click by its name.

For a gesture no locator call describes, `win.mouse` works in the window's coordinates, and
its button stays down between calls, as a real one does:

```python
win.mouse.move(x1, y)
win.mouse.down()                    # where the pointer is
win.mouse.move(x2, y)               # a move with the button down: a drag
win.mouse.up()
```

`down()` and `up()` act where the pointer last moved to, and every move between them reports
the button held -- which is what lets a field select the text the pointer crosses.

## Keyboard

```python
loc.type("hello")                   # types character by character
loc.fill("hello")                   # writes the property; does NOT type (see below)
loc.press("Return")
loc.press("Ctrl+A")
```

Both `Locator.type` and `Keyboard.type` accept **embedded key chords** through one shared
splitter, so the same string means the same thing whichever you hand it to:

```python
loc.type("abc<Ctrl+A>xyz")          # types abc, selects all, types xyz
```

`press` names a key, and enters what the key would: `press("d")` a `d`, `press("Shift+D")` a `D`,
`press("Space")` a space. `press("D")` is the same key as `press("d")`. Shift with a digit or a
sign enters nothing, because each keyboard layout has another character there; `type("%")` enters
the character itself.

A modifier can also be held across calls, and every key and click until it is released
carries it:

```python
win.keyboard.down("Shift")
win.keyboard.press("Left", count=3)    # selects three characters
win.keyboard.up("Shift")
```

A key name Qt does not know -- `press("Ener")` -- raises rather than pressing nothing. If a
test dies with a key or button still down, the agent lets go when the test's connection
closes.

Ordinary text containing `<` types literally — only sequences that look like key chords are
treated as keys.

## Widget conveniences

```python
loc.check()                         # check box, radio button, group title, a row's tick box
loc.uncheck()
loc.select_option(text="Large")     # combo box
loc.select_tab(text="Index")        # tab bar
loc.select_item(text="Inbox")       # item view row
loc.spin(3)                         # spin box, +3 steps
win.menu("File > Export > PDF...").trigger()
```

!!! info "These are clicks, not state writes"
    `select_tab` clicks the tab's rectangle; `select_option` clicks the combo open and clicks the
    entry in its popup; `menu().trigger()` walks the path by clicking each menu open. They
    therefore **fail where a user would fail** — a tab scrolled out of reach, an entry in an
    overlong menu.

    Qt closes every open menu and combo box list when another program comes to the front. If that
    happens in the middle of a menu path, it is clicked open again from the start, up to three
    times.

`check()` and `uncheck()` click only when the state is not there yet, and then see that it followed.
They fail when the click changed nothing -- a radio button goes off only when another in its group
goes on -- and when there is no such state at all.

To find out what there is to choose from, list it:

```python
loc.options()                           # a combo box's entries, in index order
loc.tabs()                              # a tab bar's (or tab widget's) captions
win.menu("View").entries()              # opens the menu, reads it, closes it again
win.menu("").entries()                  # the menu bar's own menus
row.context_menu_entries()              # right-clicks, reads the menu, closes it unchosen
```

Listing a menu opens it with real clicks, so entries a menu builds as it opens are there, and it
never activates anything: a path that ends at an ordinary entry rather than a submenu is refused
before the click.

A link in a `QTextBrowser` or `QTextEdit` has no widget of its own, so it is listed and followed
through the view that holds it -- scrolled into view first if need be, then clicked at the middle
of its text:

```python
view.links()                            # [Link(text, href, visible), ...] in reading order
view.click_link("Release Notes")        # or click_link(href="https://...")
```

Where the link then goes -- a browser, another program, a page in place -- is what
[Documentation and links](documentation.md) is about.

## Closing and quitting

```python
win.close()                             # as its close button would
win.menu("File > Quit").trigger()       # as a user quits
app.close()                             # as a test ends: returns the exit code
```

An application with unsaved changes asks about them first. What it asks is a window of its own,
to be answered like any other:

```python
win.close()
app.wait_for_window(title="Save changes?").locator("QPushButton[text='Discard']").click()
```

The button that says `Discard` on Windows, on KDE and on a CI runner says `Close without Saving` on
GNOME, XFCE, MATE and Cinnamon, since Qt takes that from the desktop. Where tests run on both, use
`QPushButton[text~='Discard|Close without Saving']`, or start the application as
[Linux](linux.md#on-a-desktop) describes.

An action that makes the application quit is an action like any other, and returns. Whatever you
ask of the application after it raises `ConnectionLostError`. So does an action that makes it
crash, since the agent tells the two apart.

`app.close()` asks the application to quit, and gives it `timeout` seconds (5) to save what it
saves at the end. It does not answer questions: an application that asks one is ended at once. To
test quitting itself, wait for it before you close, since `app.close()` would quit an application
that is still there:

```python
from liberaqt.waits import wait_until

win.menu("File > Quit").trigger()
wait_until(lambda: not app.is_running, timeout=10, description="the application to quit")
assert app.close() == 0                 # its own exit code
```

What the application saves as it quits is there at its next start: the layout of its windows, its
recent files, whatever else a test changed. The next test then begins with it, and so do you, since
these are your own settings. After a test that changes such things, end the application with
`app.kill()`, which leaves it no time to save. On Linux you can also give it settings of its own:

```python
app = lq.launch(exe, env={"XDG_CONFIG_HOME": str(tmp_path)})
```

On Windows `QSettings` keeps them in the registry, which cannot be moved like that.

## File dialogs

`File > Open...` usually shows the system's own dialog: that of Windows, or on GNOME and the other
Linux desktops built with GTK that of GTK. It has no Qt widgets in it, so a test cannot use it.
`app.windows` lists a `QFileDialog`, and nothing is found inside. KDE has one too, made of Qt
widgets, but not of those below.

Qt has a dialog of its own, which is the same everywhere, and shows it when the application is
started like this:

```python
import sys

QT_DIALOGS = ({"QT_QPA_PLATFORM": "windows:dialogs=none"} if sys.platform == "win32"
              else {"XDG_CURRENT_DESKTOP": "X-Generic"})
app = lq.launch(exe, env=QT_DIALOGS)
```

Then it is a window like any other:

```python
win.menu("File > Open...").trigger()
dlg = app.wait_for_window(title="Open File")            # the application chooses the title
dlg.locator("QLineEdit#fileNameEdit").fill(str(path))
dlg.locator("QPushButton[text='Open']").click()
```

Fill the name rather than typing it. Typing opens a list of suggestions, which takes the click
that was meant for the button.

When pytest starts the application from its configuration, set the variable for pytest.

## Native versus synthetic

| | Native (default) | Synthetic |
|---|---|---|
| Delivered via | `QWindowSystemInterface` | `QApplication::sendEvent` to one widget |
| Hit-testing, hover, implicit grab | yes | no |
| Popup dismissal, focus-on-click | yes | no |
| Modal blocking respected | yes | no |
| Widget sees `spontaneous()` | yes | no |
| Can reach an off-screen or covered widget | no | **yes** |

```python
app.set_input_mode("synthetic")     # session default
loc.click(mode="synthetic")         # this call only
```

Every input-ish action takes a per-call `mode=`, including `Window.mouse.*` and
`Window.keyboard.*`.

**Use native by default.** Reach for synthetic when the target is one a user could not reach and
you have decided that is acceptable — a tabified dock parked at negative coordinates while its tab
is not current, for instance.

### The deliberate exception

```python
loc.fill("some value")              # writes the property, for cheap setup
```

`fill` writes the property directly rather than typing -- `input.set_text` on the wire. It
**refuses a read-only widget**, because succeeding where a user could not type is a false
pass.

## Reading state

```python
loc.text                            # a label, a button, a QLineEdit
loc.value                           # a slider or spin box -- None for a text field
loc.is_visible
loc.is_enabled
loc.is_checked
loc.count
loc.geometry                        # (x, y, width, height), relative to the parent
loc.properties()                    # every Q_PROPERTY
loc.methods()                       # everything the meta-object can call
```

## Item views, tables and trees

Rows and cells are not objects, so no selector finds them. Ask the view for one, by what it reads
or by where it is:

```python
table = win.locator("QTableView")
table.row(has_text="Widget A").click()
table.cell(row=2, column=1).text
table.row(has_text="Widget A").context_menu("Delete")
```

`row()` and `cell()` scroll their own view as part of addressing a cell, so you do not need
`scroll_into_view()` for them.

You can keep a row and use it again. It goes on meaning what you asked for:

| You ask with | It is |
|---|---|
| `row(has_text=...)`, `item(text)` | the row that reads that, wherever sorting or filtering has moved it |
| `row(index=...)`, `cell(row, column)` | whatever is at that position when you use it |

When the view has no such row any more, it no longer exists. Nothing is ever done to another row
in its place:

```python
row = table.row(has_text="Widget A")
row.context_menu("Delete")
expect(row).to_be_hidden()                # gone, not just moved
```

An action on a row that is gone waits for it to come back, as for any other object, and then fails
with `StaleObjectError` as the reason.

A row is all of its columns: `.geometry`, `.screenshot()` and `.highlight()` take in every one that
shows, and a `cell()` is one of them. A click on a row lands on the cell whose text matched, or on
the first one, and `click(position=(x, y))` is counted from the row's own corner.

Keys are different: they go to the view, which gives them to its *current* row. Click a row before
you press a key meant for it.

Chained off a row, the same calls work **beneath that row** -- the way down a tree:

```python
tree = win.locator("QTreeView")
category = tree.item("Arithmetic")
category.to_records()                     # that row's children, not the whole tree
category.row(index=0).text                # its first child
category.cell(2, "Version").text          # its third child's Version column
```

A row is one object: `.first`, `.last` and `.count` answer about that row, never about every row
the view's selector could match.

## Actionability

Before acting, the agent checks: **exists → visible → enabled → not obscured → has geometry**.

A failure names what was wrong, and in native mode it will tell you *what* is covering the target
— an obscuring widget, a blocking modal, a position outside the window.

!!! note "It detects, it does not yet adjust"
    Actionability names an obscuring widget but does not currently move the click point to an
    uncovered part of the target.

## The escape hatches

When no locator is the right target — a custom-painted canvas, a chart area:

```python
win.mouse.click(x=420, y=310)
win.mouse.move(x=100, y=100)
win.keyboard.type("text")
win.keyboard.press("Escape")
```

Coordinate-based interaction is supported because sometimes there is genuinely no object. It is
deliberately not the ergonomic path — prefer locators, which survive layout changes.

## When the meta-object is the only way in

A widget that paints its own contents has **nothing in the object tree** — no per-item objects, no
properties of your interest. For those, the meta-object is the door:

```python
loc.methods()                       # discover slots and Q_INVOKABLEs
loc.invoke("setZoom", 2.0)          # call one
```

And when even that is not enough, `call_native()` resolves an exported symbol in a module the
application already loaded. It is genuinely sharp — a wrong signature is an access violation, not
an exception — and it exists for cases like driving an embedded NLview schematic canvas.

See the full [actions matrix](../ACTIONS.md) for per-method, per-mode detail.
