# Actions

Every action resolves its locator, checks the object is actionable, performs the action, and waits
for the UI to settle. You never add a sleep.

## Mouse

```python
loc.click()
loc.click(button="right")
loc.click(modifiers=["Ctrl", "Shift"])
loc.click(position=(5, 5))          # counted from the object's own top left corner
loc.double_click()
loc.hover()
loc.wheel(dy=-3)                    # notches; positive scrolls down, positive dx right
loc.drag_to(other)
```

Two calls of `click()` are two clicks, however quickly they follow each other. Ask for a double
click by its name. A point beside the object is refused, and so is a button or a modifier key that
does not exist.

The pointer is the test's own: your mouse does not move, and you can use it while a test runs, as
long as you do not click or type in the application yourself. Keep it off the application's windows
when `hover()` is to bring up a tooltip, which opens only once nothing has moved there for a while.
Another program that comes to the front closes open menus and some editors in a cell, as it does for
everybody.

For a gesture no locator call describes, `win.mouse` works in the window's coordinates, and
its button stays down between calls, as a real one does. They are counted in Qt's own pixels, as
`geometry` is. In an application that Qt scales to 150%, a screenshot has 1.5 times as many each way.
A launch switches that scaling off
[unless you ask for it](../getting-started/concepts.md#1-the-agent-runs-inside-your-application).

```python
win.mouse.move(x1, y)
win.mouse.down()                    # where the pointer is
win.mouse.move(x2, y)               # a move with the button down: a drag
win.mouse.up()
```

`down()` and `up()` act where the pointer last moved to, and every move between them reports
the button held -- which is what lets a field select the text the pointer crosses.

### Drag and drop

```python
source.row("Report").drag_to(target)            # a row onto another list

win.keyboard.down("Ctrl")                       # with a key held, as a user copies
source.row("Report").drag_to(target)
win.keyboard.up("Ctrl")
```

Whether the drop is taken, and what it does, is up to the application, so assert on that. A target
that is hidden, covered, scrolled away or behind a modal dialog is refused before the drag begins.

For what `drag_to()` cannot say, do it by hand:

```python
source.row("Report").hover()
win.mouse.down()
source.hover()                                  # moves the pointer, within the list at first
target.hover()                                  # and then over the target
win.keyboard.press("Escape")                    # calls it off; mouse.up() would drop
win.mouse.up()
```

Move the pointer at least twice before you let go. The lists, tables and trees of Qt 5 pick a row up
on the second move.

## Keyboard

```python
loc.type("hello")                   # types character by character
loc.fill("hello")                   # writes the property; does NOT type (see below)
loc.type("hello", delay=0.1)        # a tenth of a second between two characters
loc.press("Return")
loc.press("Ctrl+A")
loc.press("Ctrl+K, Ctrl+C")         # one chord after the other
```

The object is given the focus first, so no click is needed. `win.keyboard` has the same two calls, for
whatever has the focus in that window.

Both `Locator.type` and `Keyboard.type` accept **embedded key chords** through one shared
splitter, so the same string means the same thing whichever you hand it to:

```python
loc.type("abc<Ctrl+A>xyz")          # types abc, selects all, types xyz
loc.type("bob<Tab>secret<Return>")  # goes on in the next field, as a person's typing does
```

A `<` that does not begin such a key is typed as it stands, as in `"a < b"`. For a text that comes
from elsewhere and may have a `<b>` in it, `type(text, chords=False)` types all of it as it stands.

`press` names a key, and enters what the key would: `press("d")` a `d`, `press("Shift+D")` a `D`,
`press("Space")` a space. `press("D")` is the same key as `press("d")`. Shift with a digit or a
sign enters nothing, because each keyboard layout has another character there; `type("%")` enters
the character itself.

A modifier can also be held across calls, and every `press()` and click until it is released
carries it. `type()` still enters the characters that it is given:

```python
win.keyboard.down("Shift")
win.keyboard.press("Left", count=3)    # selects three characters
win.keyboard.up("Shift")
```

A key goes by the name Qt has for it: `Return`, `Escape`, `PageUp` or `PgUp`, `F5`, or by its
character in any alphabet. A name Qt does not know -- `press("Ener")` -- raises rather than pressing
nothing. If a test dies with a key or button still down, the agent lets go when the test's
connection closes, and the pytest plugin does after each test.

A text may close the window it is typed at, as `Return` does in a dialog. What is left of the text
then is typed nowhere: the call raises `StaleObjectError`, which says how much was typed.

Keys and clicks for a window behind a modal dialog are refused, and the error names the dialog. A
person could not use that window either.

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
    `select_tab` clicks the tab where it shows; `select_option` clicks the combo open and clicks the
    entry in its popup; `menu().trigger()` walks the path by clicking each menu open. They
    therefore **fail where a user would fail** — a tab scrolled out of reach, an entry in an
    overlong menu.

    Qt closes every open menu and combo box list when another program comes to the front. If that
    happens in the middle of a menu path, it is clicked open again from the start, up to three
    times. A menu or a list that is open already, from an earlier click, is closed first.

Several entries can read the same, and then none of them is simply taken: the error says which there
are. Choose one by its place, counted from 0: `select_tab(index=2)`, `select_option(index=0)`, and
in a menu path `"Edit > Paste [3]"`, where the number is the entry's place in `entries()`.

`check()` and `uncheck()` click only when the state is not there yet, and then see that it followed.
They fail when the click changed nothing -- a radio button goes off only when another in its group
goes on -- and when there is no such state at all, as for an ordinary button.

A box with three states shows a dash for the third one. That is neither checked nor unchecked:
`is_partially_checked` reads it, and `check()` clicks on until the box is ticked.

What a user cannot do is refused: choosing a row, a cell or an entry that is switched off, selecting
in a list that lets nothing be selected, and clicking the arrow of a spin box that is at its limit or
shows no arrows. A date field with a calendar has a button for that instead; `press("Up")` steps it.

To find out what there is to choose from, list it:

```python
loc.options()                           # a combo box's entries, in index order
loc.tabs()                              # a tab bar's (or tab widget's) captions
win.menu("View").entries()              # opens the menu, reads it, closes it again
win.menu("").entries()                  # the menu bar's own menus
row.context_menu_entries()              # right-clicks, reads the menu, closes it unchosen
win.menu("Edit > Paste").is_enabled     # as the open menu shows it
win.menu("View > Toolbar").is_checked   # whether it has a tick
expect(win.menu("Edit > Paste")).to_be_enabled()    # opens it again until that is so
```

Listing a menu opens it with real clicks, so entries a menu builds as it opens are there, and it
never activates anything: a path that ends at an ordinary entry rather than a submenu is refused
before the click. So is a path that goes on past one, `"File > Quit > Now"`, also by `trigger()`.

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
`app.kill()`, which leaves it no time to save. To the application that is a crash, so one that keeps
copies of open files asks at its next start whether to load them. On Linux you can also give it
settings of its own:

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
loc.fill("some value")              # writes the text, for cheap setup
```

`fill` writes the text directly rather than typing it, so what the application does at each
keystroke does not happen. Use `type` where the typing is what you test. The field need not show: it
may be on a page of the form that is not in front.

**What a user could never have entered is refused**, because writing it would be a false pass: a text
for a field that is read-only or disabled, one that is longer than the field takes, or one that its
validator or its input mask rejects. So is a text for something that is no field, such as a button.
A spin box or a date field takes the text that it would show: `fill("12 %")`.

## Reading state

```python
loc.text                            # a label, a button, a QLineEdit
loc.value                           # a slider or spin box -- None for a text field
loc.is_visible
loc.is_enabled
loc.is_checked                      # and loc.is_partially_checked, for a third state
loc.exists                          # whether it is there now
loc.count                           # how many there are now
loc.geometry                        # (x, y, width, height), relative to the parent
loc["placeholderText"]              # any property, by its name
loc.properties()                    # every Q_PROPERTY
loc.methods()                       # everything the meta-object can call
```

These read once. `exists` and `count` answer at once, and the others wait for the object to be there,
but not for what it says: in a test, `expect(loc).to_have_text("Ready")` waits for that too.
`if loc:` raises, since a locator is there whether or not the object is; ask `loc.exists`.

`text` is what the object reads on screen. A field's is exactly what is in it, and empty when
nothing is: the grey hint in an empty field is `loc["placeholderText"]`. A caption is without the
`&` that marks its shortcut, and a rich text without its markup.

### What shows, and what does not

`is_visible`, `:visible` in a selector and `expect(loc).to_be_visible()` agree on this:

| It shows | It does not |
|---|---|
| on the page in front | on a page behind another tab, or in a dock behind another one |
| scrolled out of view, in a list or a scroll area | in a pane that is pushed shut, or without any size |
| covered by something else, or behind another window | in a window that has closed |
| a row that is only scrolled away | a row that the view hides, one in a closed branch, a cell in a hidden column |

`loc["visible"]` is Qt's own property, which is true of a dock behind another one as well.

## Item views, tables and trees

Rows and cells are not objects, so no selector finds them. Ask the view for one, by what it reads
or by where it is:

```python
table = win.locator("QTableView")
table.row(has_text="Widget A").click()
table.cell(row=2, column=1).text
table.row(has_text="Widget A").context_menu("Delete")
```

What you get is a locator like any other: it looks for its row each time it is used, and waits for
it. An action on a row or a cell scrolls it into view first, and opens the branch of a tree that it
is in, so you do not need `scroll_into_view()`. Reading one leaves the view as it is.

`row()` takes a part of what the row reads, and `item()` all of it. When several rows match, an
action fails and says which they are, as with several objects. Choose one, or ask for all:

```python
table.item("Widget A").click()                        # not "Widget A, large"
table.row(has_text="Widget").first.click()            # the first of several
table.row(has_text="Widget").count                    # how many
[row.cell("Price").text for row in table.row(has_text="Widget").all()]
```

A column goes by its number or by its caption. Where a view has two of one caption, the second is
`"Name [2]"`; `headers()` lists what each is called.

```python
table.row(has_text="Widget A").cell("Price").text     # a cell of that very row
table.click_header("Price")                           # sorts, in many views
table.headers()                                       # ["Name", "Price", "In stock"]
table.to_records()                                    # [{"Name": "Widget A", "Price": ...}, ...]
```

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
with `ObjectNotFoundError` as the reason.

A row is all of its columns: `.geometry`, `.screenshot()` and `.highlight()` take in every one that
shows, and a `cell()` is one of them. A click on a row lands on the cell whose text matched, or on
the first one, and `click(position=(x, y))` is counted from the row's own corner.

Keys go to the view, which gives them to its *current* row. A key for any other row is refused, so
click the row first:

```python
row.click()
row.press("Delete")
```

Chained off a row, the same calls work **beneath that row** -- the way down a tree:

```python
tree = win.locator("QTreeView")
category = tree.item("Arithmetic")
category.to_records()                     # that row's children, not the whole tree
category.row(index=0).text                # its first child
category.cell(2, "Version").text          # its third child's Version column
```

A search for a text looks through the rows that the view has open first, and then in its closed
branches. Many trees load a branch only when somebody asks, and one can have the whole disk beneath
it, so the search ends after a hundred of them, and the error says so. Look for the row above first,
then:

```python
tree.item("src").item("main.cpp").click()
```

## Actionability

Before acting, the agent checks: **exists → visible → enabled → not obscured → has geometry**.

A failure names what was wrong, and in native mode it will tell you *what* is in the way — the modal
dialog in front, the widget that covers the target, the area it is scrolled out of.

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
