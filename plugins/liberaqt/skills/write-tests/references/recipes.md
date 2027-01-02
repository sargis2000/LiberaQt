# Recipes for common Qt widgets and dialogs

How to drive the things most Qt applications have, in LiberaQT 0.1.x. Every recipe here was
measured against a real application unless it says otherwise. Each one is a starting point:
take the titles, captions and object names from your own application, from `liberaqt inspect`
or the `explorer` agent, never from this page.

The snippets assume `from liberaqt import expect` and `from liberaqt.waits import wait_until`.

## Message boxes

A `QMessageBox` is a window of its own. Its title is often the **application's name**, not what
the box is about: Qt Linguist's "About Qt" box is titled "Qt Linguist". It can therefore share
its title with the window behind it, so find it by class:

```python
win.menu("File > Close").trigger()
wait_until(lambda: any(w.class_name == "QMessageBox" for w in app.windows), timeout=10,
           description="the message box")
box = next(w for w in app.windows if w.class_name == "QMessageBox")
expect(box.locator("QLabel#qt_msgbox_label")).to_contain_text("unsaved changes")
box.locator("QPushButton[text='Yes']").click()
expect(box).to_be_hidden()                   # it has closed
```

- The message is `QLabel#qt_msgbox_label`, the detail text is `QLabel#qt_msgbox_informativelabel`,
  and the buttons sit in `QDialogButtonBox#qt_msgbox_buttonbox`. Those names are Qt's own, so
  they are the same in every application.
- A rich-text message's `text` is its HTML source (`<h3>About Qt</h3><p>...`), so match with
  `to_contain_text` or `to_match_text`.
- `[text='Yes']` matches a button captioned `&Yes`, because mnemonics are removed before
  matching. Standard captions come from the platform, so list the real ones before you write a
  selector: `[b.text for b in box.locator("QPushButton").all()]`.

## File dialogs

`QFileDialog`'s convenience functions show **the system's dialog**, which is not made of Qt
widgets: the Windows one on Windows, and GTK's on GNOME and the other Linux desktops built with
GTK. `app.windows` lists a `QFileDialog` window, but it has no visible children and nothing in it
can be driven. KDE may show its own as well, made of Qt widgets but not of the ones below. A CI
runner on Linux shows Qt's, so a test can pass there and fail at a desk.

Start the application with Qt's own dialogs instead, which are the same everywhere. Add this to
the `launch()` call in your fixture:

```python
import sys

QT_DIALOGS = ({"QT_QPA_PLATFORM": "windows:dialogs=none"} if sys.platform == "win32"
              else {"XDG_CURRENT_DESKTOP": "X-Generic"})
application = liberaqt.launch(exe, timeout=120.0, env=QT_DIALOGS)
```

On Windows it changes nothing else about the application. On Linux it also leaves out the
desktop's fonts and colours, and the words that GNOME has for some buttons.

```python
def test_opening_a_file_shows_its_name(app, win, tmp_path):
    path = tmp_path / "sample.txt"
    path.write_text("hello", encoding="utf-8")
    win.menu("File > Open...").trigger()
    dlg = app.wait_for_window(title="Open File", timeout=10)
    dlg.locator("QLineEdit#fileNameEdit").fill(str(path))
    dlg.locator("QPushButton[text='Open']").click()
    expect(dlg).to_be_hidden()
    expect(win).to_have_title("sample.txt[*] - My Editor")   # raw title, see setup
```

- **Fill the file name, then click Open.** Typing into `fileNameEdit` opens a completer popup,
  which is a window of its own that holds the mouse grab, so a click on Open straight after
  typing is swallowed. If you type, finish with `press("Return")` instead of a click.
- To tell which dialog you got: only Qt's own has a visible `fileNameEdit`
  (`dlg.locator("QLineEdit#fileNameEdit:visible").count`).
- Measured with an Open dialog on Windows, GNOME and KDE, with Qt 5.15 to 6.13.

## Menus, context menus and shortcuts

```python
assert win.menu("File").entries() == ["New", "Open...", "Save", "Quit"]   # read once, on purpose
win.menu("File > Export > PDF...").trigger()
expect(win.menu("Edit > Paste")).to_be_disabled()     # as the open menu shows it
expect(win.menu("View > Status Bar")).to_be_checked()
table.row(has_text="draft.txt").context_menu("Rename")
win.keyboard.press("Ctrl+F")
expect(win.locator("FindWidget")).to_be_visible()
```

- Paths match **exactly**, `...` and case included, and never retry. List a level before writing
  a path. `entries()` and `context_menu_entries()` open the menu, read it and close it without
  choosing anything. `win.menu("")` lists the menu bar.
- Entries a menu builds as it opens (recent files) are reachable, because the native walk really
  opens each level.
- Keys go to the **window**, and Qt hands them to its focus widget. That does for a shortcut of the
  window. One of a field goes to the field, which is given the focus first: `field.press("Ctrl+A")`.

## Combo boxes, tabs and docks

```python
combo = dlg.locator("QComboBox#units")
assert "Metric" in combo.options()        # read without opening the popup
combo.select_option(text="Metric")        # opens it and clicks the entry, so `activated` fires
expect(combo).to_have_text("Metric")

dlg.locator("QTabWidget").select_tab(text="Advanced")
```

- `select_option` in native mode clicks, as a user does. `mode="synthetic"` writes the index:
  `currentIndexChanged` fires but `activated` does not.
- An entry or a caption that stands there twice is refused. `select_option(index=2)` and
  `select_tab(index=0)` choose by place, counted from 0.
- Tabified docks share a `QTabBar` that Qt creates, and a main window often has several such
  bars. Pick the one whose `tabs()` contain the caption you want:

```python
bar = next(b for b in win.locator("QTabBar").all() if "Index" in b.tabs())
bar.select_tab(text="Index")
```

## Check boxes, radio buttons, spin boxes and sliders

```python
dlg.locator("QCheckBox#autosave").check()           # clicks only if it is not checked yet
expect(dlg.locator("QCheckBox#autosave")).to_be_checked()
dlg.locator("QSpinBox#interval").spin(3)             # three clicks on the up arrow
expect(dlg.locator("QSpinBox#interval")).to_have_value(8)
```

- `check()` aims at the style's indicator, not the widget's centre. A stretched check box's
  centre is a dead zone a user's click would miss too.
- `check()` also ticks a group box through its title, and a row of a list or table that has a tick
  box: `view.row(has_text="Autosave").check()`.
- A box with three states shows a dash for the third one, which is neither checked nor unchecked.
  `check()` clicks past it, and `expect(box).to_be_partially_checked()` is for the dash itself.
- A radio button cannot be *un*checked, in either mode, because a user cannot do that either:
  `uncheck()` raises. Check another one in its group.
- `spin()` raises at the limit of the box, where the arrow does nothing, and for a box that shows no
  arrows. A date field with a calendar is one: step it with `press("Up")` and `press("Down")`, or
  write the date with `fill("2027-03-04")`, in the format that the field shows.
- `to_have_value` is for sliders and spin boxes. A text field's content is `to_have_text`.
- To put a slider somewhere as test *setup*, write the property: `loc["value"] = 30`. That is not
  input, so do not use it for the behaviour under test.

## Tables, trees and lists

A cell has no object of its own, so these address one by position or text. What they give is a
locator: it looks for its row whenever it is used, waits for it, and an action scrolls the view to
it first:

```python
table = win.locator("QTableView#results")
row = table.row(has_text="Widget A")
expect(row, timeout=30).to_exist()                 # a model that a worker thread fills
expect(row.cell("Status")).to_have_text("Done")    # a cell of that very row
expect(table.cell(0, "Status")).to_have_text("Done")   # of row 0, by index
table.click_header("Status")                       # sorts, in many views
row.context_menu("Delete")

tree = win.locator("QTreeView")
tree.select_item(text="Settings")
children = tree.item("Settings").to_records()      # that item's children, as dicts by header
```

- `row(has_text=...)` means *containing*. `item(text)` is exact. Use `item()` whenever one
  label is a substring of another ("Synthesize" and "Verify Pre-Synthesized Design"). When several rows
  match, an action raises `AmbiguousSelectorError` and lists them; `.first` or `.nth(i)` chooses one,
  and `.all()` and `.count` are for all of them.
- A column is a 0-based number or a header text. `headers()` lists the header texts, where a second
  column of the same caption is `"Name [2]"`, and `to_records(max_rows=...)` reads rows as dicts keyed
  by them.
- Chained off a row, `cell(column)` is a cell of that row. `row()`, `item()`, `to_records()` and
  `cell(row, column)` work on its **children**, which is how to walk down a tree. So
  `table.row(has_text="Widget A").cell(0, 1)` is not that row's second column, and `.cell(1)` is.
- In a tree that loads its branches as they are opened, such as a file tree, search for the branch
  first: `tree.item("src").item("main.cpp").click()`. A search of the whole tree gives up after a
  hundred closed branches, and says so.
- A row you keep stays the row you asked for. Found by its text, it is followed when the view is
  sorted or filtered, for as long as it reads that text; asked for by index, it is whatever is
  there now. So check that a deletion worked on the row itself, not on the number of rows:

  ```python
  row = table.row(has_text="Widget A")
  row.context_menu("Delete")
  expect(row).to_be_hidden()
  ```
- Keys go to the view's *current* row, and a key for any other one is refused. Click the row first:
  `row.click()`, then `row.press("Delete")`.
- To edit a cell in place, double-click it and type into the **editor**, not into the view:

  ```python
  row.cell("Name").double_click()
  table.locator("QLineEdit:visible").type("<Ctrl+A>Widget B<Return>")
  expect(table.row(has_text="Widget B")).to_exist()
  ```

  Many editors close when they lose the focus, which happens when another program comes to the
  front. Typed at the view, the text then goes somewhere else; typed at the editor, a test says that
  it has gone. For the same reason, do not run two GUI suites on one desktop at a time.

## Wizards and stacked pages

Every page of a `QWizard`, and every page of a `QStackedWidget`, exists from the start, hidden.
A selector for "the combo box on this page" therefore matches the combo boxes on every page.
Add `:visible`:

```python
wizard = app.wait_for_window(title="New Project", timeout=10)
wizard.locator("QLineEdit:visible").fill("demo")     # the only visible field on page 1
wizard.locator("QPushButton[text^='Next']").click()  # "Next" or "Next >", by wizard style
expect(wizard.locator("QComboBox:visible")).to_have_count(2)
```

`:checked` counts the hidden pages' buttons too. Read the button captions from the live wizard,
because they depend on the wizard style.

## Text fields

- `type()` sends key events: a character that the validator rejects does not get in, and
  `textEdited` fires. Use it for the input the test is about. `fill()` writes the text at once, for
  setup, and refuses one that the validator rejects or that is too long. `clear()` empties the field.
- An empty field reads `""`. The grey hint in it is `loc["placeholderText"]`.
- `type("abc<Ctrl+A>xyz")` embeds chords, and `type("bob<Tab>secret<Return>")` fills two fields and
  sends the form. For a text with a `<b>` in it that must stay literal, use `type(text, chords=False)`.
- When a key in the text closes the window, as that `<Return>` does, let it be the last: what comes
  after it is typed nowhere, and the call raises `StaleObjectError`.
- A field with a completer opens a popup that grabs the mouse. Press Escape before clicking
  anything else, or the click is swallowed.

## Tooltips

A tooltip is a top-level window of class `QTipLabel`. Hover, then wait for it:

```python
win.locator("QToolButton[toolTip='New Project']:visible").hover()
wait_until(lambda: any(w.class_name == "QTipLabel" and w.text == "New Project"
                       for w in app.windows), timeout=10, description="the tooltip")
```

The first window to appear on hover can be a `QRollEffect` (Qt's animation), not the tip, so
match class *and* text. Toolbars are often duplicated, with one hidden, so add `:visible` to the
button.

A tip opens only once nothing has moved over the application for a while, and that includes the real
mouse. On a machine that somebody uses, keep it off the application's windows.

## Long-running operations

```python
win.locator("QPushButton#build").click()
expect(win.locator("QLabel#status"), timeout=300).to_have_text("Build finished")
```

- Give the slow step its own `timeout=`, not the whole suite.
- If the click itself does not return because the application stays busy, the action **has
  happened** and `IdleTimeoutError` is raised. Never retry it. When busy is expected, bound the
  wait and catch it:

```python
from liberaqt import IdleTimeoutError

with liberaqt.timeout(3):          # `liberaqt` is the pytest fixture, a LiberaQt
    try:
        win.locator("QPushButton#build").click()
    except IdleTimeoutError:
        pass   # the build started; the assertion below waits for it to finish
```

## Files the application writes

Point the application at pytest's `tmp_path`, and wait for the file rather than for a delay:

```python
out = tmp_path / "report.pdf"
dlg.locator("QLineEdit#outputPath").fill(str(out))
dlg.locator("QPushButton[text='Export']").click()
wait_until(lambda: out.exists() and out.stat().st_size > 0, timeout=60,
           description="the report written")
```

## Windows from another process

A configurator, viewer or helper the application starts as a separate Qt program loads an agent
of its own. `app.windows` never lists its windows:

```python
with app.expect_opened() as opened:
    win.locator("QPushButton#configure").click()
assert opened.value.kind == "process"
child = app.attach_child(opened.value.child)
dialog = child.wait_for_window(title="Configure", timeout=30)
```

A 64-bit child of a 32-bit application needs the 64-bit agent installed too. A child can outlive
its parent, so close it in the fixture's teardown.

## Help, documentation and links

What a Help entry opens is usually outside the application. Capture it instead of letting a
browser open:

```python
with app.expect_opened() as opened:
    win.menu("Help > Online Documentation").trigger()
page = opened.value.url.fetch()
assert page.ok and "User Guide" in page.title
```

A link inside a `QTextBrowser` is followed with `view.click_link("its text")`. `links()` lists
them. A fetch runs no JavaScript, so assert on the page's title, and treat a `403` from a CDN as
unverifiable.

## Widgets that paint themselves

A chart, schematic or canvas draws its own contents, so no selector reaches inside it. Use its
meta-object, then coordinates as a last resort:

```python
canvas = win.locator("SchematicView")
print(canvas.methods())                       # the slots and Q_INVOKABLEs it exposes
canvas.invoke("zoomToFit")
canvas.context_menu("Properties", position=(120, 80))
```

## Drag and drop

```python
todo, done = win.locator("QListWidget#todo"), win.locator("QListWidget#done")
todo.row(has_text="Write report").drag_to(done)
expect(done.row(has_text="Write report")).to_exist()

win.keyboard.down("Ctrl")                            # with a key held, as a user copies
todo.row(has_text="Call Ani").drag_to(done)
win.keyboard.up("Ctrl")
```

- `drag_to` presses, moves in steps and lets go. It works for what an application drags with Qt's
  drag and drop -- rows, text, files onto a window -- and for a slider or a splitter. The real mouse
  is not used, and may be anywhere.
- Whether a drop is accepted, and what it does, is the application's own code, so assert what it
  produced. `drag_to` returns normally when the target refuses the drop.
- A target that is hidden, covered, scrolled away or behind a modal dialog is refused at once. Between
  two rows of one view, both have to fit in it.
- By hand, to call a drag off or to pass over something on the way: `row.hover()`,
  `win.mouse.down()`, `todo.hover()`, `done.hover()`, and then `win.mouse.up()` to drop or
  `win.keyboard.press("Escape")` to call it off. Move at least twice before letting go: Qt 5 picks a
  row up on the second move. For the same reason `steps=1` drags nothing there.

## Closing the application

`app.close()` asks the application to quit, gives it `timeout` seconds (5) to save what it saves at
the end, and returns its exit code. `assert app.close() == 0` is a cheap check that it also quits
without crashing.

An application with unsaved changes may ask about them first, with a message box. `close()` does not
answer: it ends the application at once, with an exit code other than 0. That is right for a
fixture's teardown. When quitting is what the test is about, do what a user does, and answer:

```python
win.menu("File > Quit").trigger()
app.wait_for_window(title="Save changes?").locator("QPushButton[text='Discard']").click()
wait_until(lambda: not app.is_running, timeout=10, description="the application to quit")
assert app.close() == 0
```

- `win.close()` does what the window's close button does, so it can lead to the same question.
- Qt takes that button's words from the desktop: `Discard` on Windows, on KDE and on a CI runner is
  `Close without Saving` on GNOME, XFCE, MATE and Cinnamon. Where tests run on both, use
  `QPushButton[text~='Discard|Close without Saving']`, or start the application as under
  [File dialogs](#file-dialogs), which gives it the usual words.
- The wait is what proves it. `app.close()` quits an application that is still there, so without
  the wait this test would pass with a File > Quit that does nothing.
- The action that makes the application quit returns like any other. `ConnectionLostError` from it
  means that the application crashed.

`app.kill()` ends it without asking, so nothing is saved. It is for an application that hangs, and
for the end of a test that changed the layout, which the next start would otherwise begin with. What
the application was writing at that moment stays half written.
