---
name: migrate-tests
description: Move existing Qt GUI tests to LiberaQT from Squish (Python), pytest-qt / QTest, or pywinauto - map their calls, waits, verifications and object names onto LiberaQT locators, actions and expect(), rebuild each object name as a selector verified against the live application rather than translated by hand, and say plainly what has no equivalent. Use when asked to port, convert, migrate or rewrite a GUI suite to LiberaQT, or to compare one of those tools with it.
---

# Migrating a GUI suite to LiberaQT

Translate behaviour, not syntax. Every old suite carries workarounds for its own tool, such as
sleeps, retries, coordinate clicks and object names padded until they were unique. Copying
them across keeps the flakiness and loses what LiberaQT does for you.

## The procedure

1. **Inventory.** List the old tests and their helpers, what each covers, and how the suite is
   started (the application, its arguments, its data). Note the old object map: Squish's
   `names.py` or `objects.map`, a pywinauto spec dictionary, or the constants a pytest-qt suite
   uses.
2. **Set up LiberaQT beside the old suite**, following the `setup` skill. Do not delete the old
   suite until the new tests cover what it did.
3. **Rebuild the object map from the live application.** Run `liberaqt inspect` (or the
   `explorer` agent) on each window the old suite touches, and pick each selector from what the
   engine reports as unique: `--map objects.yaml` writes them all as a draft to start from, and
   `print(dlg.inspect())` covers a dialog you have to open first. Keep the old symbolic names as
   the keys of `objects.yaml`
   (`login.ok_button`), so the old and new tests can be read side by side. Never translate an
   old name by hand without checking it: LiberaQT's type matching includes subclasses, so an
   old exact-type name can match several objects here.
4. **Port one test at a time**, using the tables below. Run it, prove it can fail (change one
   expected value), then move on. Delete every sleep instead of translating it, and replace
   every verification with a retrying `expect(...)`.
5. **Keep a migration table**: old test, new test, status (ported, ported with a change, not
   portable), and the reason for every one not ported. Run the `review-tests` checker over the
   new tests before you call it done.

## From Squish (Python)

Squish and LiberaQT both drive a Qt application from outside through an agent inside it, so
most tests port directly. The biggest change is waiting: Squish makes you wrap objects in
`waitForObject`, while every LiberaQT action and assertion waits on its own.

| Squish | LiberaQT |
|---|---|
| `startApplication("aut")` | the `app` fixture, or `liberaqt.launch(exe)` in your own fixture |
| `waitForObject(name)` | a locator; nothing to call. Actions and `expect` wait on their own |
| `clickButton(o)`, `mouseClick(o)` | `loc.click()` |
| `doubleClick(o)` | `loc.double_click()` |
| `type(o, "text")` | `loc.type("text")`. Squish's key syntax is the same: `loc.type("abc<Return>")`, `"<Ctrl+A>"` |
| `nativeType(...)`, `nativeMouseClick(...)` | **none**: LiberaQT has no OS-level input. Use `loc.type()`, `loc.click()` |
| `activateItem(waitForObjectItem(menubar, "File"))` and so on, level by level | `win.menu("File > Open...").trigger()`: one call, every caption exact |
| `openContextMenu(o, x, y, 0)` then `activateItem(...)` | `loc.context_menu("Delete")` |
| `clickTab(tabwidget, "Advanced")` | `loc.select_tab(text="Advanced")` |
| `waitForObjectItem(view, "row/column")`, `clickItem(...)` | `view.cell(row, column).click()`, `view.item("text").click()`, `view.row(has_text=...)`. Each waits for its row |
| `test.compare(o.text, "x")` | `expect(loc).to_have_text("x")` |
| `test.verify(o.enabled)` | `expect(loc).to_be_enabled()` |
| `dragAndDrop(a, x, y, b, x2, y2, Qt.MoveAction)` | `a.drag_to(b)`; for a copy, hold the key: `win.keyboard.down("Ctrl")` before it and `up("Ctrl")` after |
| `object.exists(name)` | `loc.exists`, or `expect(loc).to_exist()` |
| `findObject(name)` (fails at once) | `loc.resolve(timeout=0)` |
| `snooze(2)` | delete it, and wait for what it was waiting for |
| `waitFor(lambda: cond, 5000)` | `wait_until(lambda: cond, timeout=5)`, from `liberaqt.waits`. **Seconds**, not milliseconds |
| `test.log(...)` | `print` or `logging`; pytest captures both |

A Squish real name maps onto a selector property by property:

| Real-name property | Selector |
|---|---|
| `"type": "QPushButton"` | `QPushButton`, which also matches subclasses; `QPushButton!` matches the exact class |
| `"name": "okButton"` (the objectName) | `#okButton`, or `[objectName='ok button']` when it is not an identifier |
| `"text": "OK"` | `[text='OK']`. `&` mnemonics are removed before matching |
| `"visible": 1` | `:visible` |
| `"occurrence": 2` | `.nth(1)`: Squish counts from 1, LiberaQT from 0. A comment, or better an objectName |
| `"window": names.main_window` | search from that window: `app.window(title=...).locator(...)` |
| `"container": names.some_group` | chain: `group_loc.locator(...)` |
| `"unnamed": 1` | nothing; LiberaQT has no such flag |

## From pytest-qt or QTest

These tools run **inside the test process**: the test builds the widget and calls it directly.
LiberaQT drives the built application as a separate process, so the test cannot see your Python
objects or monkeypatch them. Migrate the end-to-end tests that start the real application, and
keep the widget unit tests in pytest-qt, where they belong.

| pytest-qt / QTest | LiberaQT |
|---|---|
| `qtbot.addWidget(w)`, building the window yourself | the application's own window: `app.window(title=...)` |
| `qtbot.mouseClick(button, Qt.LeftButton)` | `loc.click()` |
| `qtbot.keyClicks(edit, "text")` | `loc.type("text")` |
| `qtbot.keyClick(edit, Qt.Key_Return)` | `loc.press("Return")` |
| `edit.setText("x")` to arrange state | `loc.fill("x")`, which also sends no key events |
| `qtbot.waitUntil(cond, timeout=5000)` | `expect(...)`, or `wait_until(cond, timeout=5)` |
| `with qtbot.waitSignal(obj.finished): button.click()` | usually `button.click()` and an `expect(...)` on what the job leaves on the screen. `loc.wait_for_signal("finished", timeout=...)` begins to listen only when it is called, so it is for a job that is certainly still running then, and never for a signal that the click itself emits. Seconds, not milliseconds |
| `assert edit.text() == "x"` | `expect(loc).to_have_text("x")` |
| a direct call on the object (`model.reload()`) | `loc.invoke("reload")` when it is a slot or `Q_INVOKABLE` (`loc.methods()` lists them); otherwise it is not reachable from outside |
| `monkeypatch` on application code | not possible across processes; drive the input that causes the behaviour, or keep that test in pytest-qt |

## From pywinauto

pywinauto sees a Qt application through Windows UI Automation, which reports what Qt exposes
to accessibility: often a class or role rather than the objectName. LiberaQT sees the real
`QObject` tree, so selectors usually get shorter and more stable.

| pywinauto | LiberaQT |
|---|---|
| `Application(backend="uia").start(path)` | the `app` fixture, or `liberaqt.launch(path)` |
| `app.window(title="Settings")`, `app["Settings"]` | `app.window(title="Settings")` (exact title), or `app.wait_for_window(title=...)` for one about to open |
| `.child_window(title="OK", control_type="Button")` | `.locator("QPushButton[text='OK']")` |
| `.child_window(auto_id="...")` | usually `#objectName`; confirm with `inspect`, since UI Automation may report a path |
| `.click_input()`, `.click()` | `loc.click()` |
| `.type_keys("abc{ENTER}")`, `"^a"` | `loc.type("abc<Return>")`, `"<Ctrl+A>"` |
| `.set_edit_text("x")` | `loc.fill("x")` |
| `.select("Metric")` on a combo box | `loc.select_option(text="Metric")` |
| `.menu_select("File->Open")` | `win.menu("File > Open...").trigger()`: captions exact, including `...` |
| `.wait("visible", timeout=10)` | `expect(loc, timeout=10).to_be_visible()` |
| `.exists()` | `loc.exists` (a property) |
| `.window_text()`, `.texts()` | `loc.text` |
| `app.windows()` | `app.windows`, a **property** in LiberaQT |
| `app.kill()` | `app.kill()` |

## What has no equivalent

Say so in the migration table rather than forcing a port:

- **OS-level input** (`nativeType`, `SendInput`, image or OCR clicks). LiberaQT delivers input
  through Qt. A step that needs the operating system's own input does not port.
- **A native file dialog**, which Windows and GNOME have. Start the application so that it shows
  Qt's own dialog, which can be driven: `env={"QT_QPA_PLATFORM": "windows:dialogs=none"}` on
  Windows, `env={"XDG_CURRENT_DESKTOP": "X-Generic"}` on Linux (`write-tests` →
  `references/recipes.md`).
- **QML clicks**: in 0.1.x, mouse input at a Quick item raises. Port the discovery, the property
  checks, the typing and the screenshots, and mark the click steps as not portable yet
  (`write-tests` → `references/limitations.md`).
- **Screenshot comparison.** `win.screenshot()` returns PNG bytes. Comparing images is up to
  you, and comparisons of a GUI's pixels are brittle anyway.
