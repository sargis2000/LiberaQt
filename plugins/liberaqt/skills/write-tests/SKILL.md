---
name: write-tests
description: Write, extend, review or fix UI tests for a Qt desktop application with LiberaQT - the `liberaqt` Python package, which injects an agent into an application built with Qt 5.15 or with 6.5 and later and drives its live QObject tree from Python and pytest. Use whenever the work touches `from liberaqt import ...`, `win.locator(...)`, `expect(...)`, a `liberaqt.toml`, an `objects.yaml` object map or the `liberaqt` CLI, or when asked to automate or test a Qt Widgets or QML application and the project already depends on liberaqt.
---

# Writing LiberaQT tests

LiberaQT drives a real Qt application. A C++ agent is loaded into the application as a Qt plugin,
and the test talks to it over a loopback socket. Tests address objects with CSS-like selectors
over the live `QObject` tree, and every action waits for the application on its own.

This skill describes LiberaQT **0.1.x**. When it disagrees with the installed package, the
installed package wins. Check anything surprising against it:

```bash
python -c "import liberaqt; print(liberaqt.__version__)"
python -c "from liberaqt.cli import docs_root; print(docs_root() / 'docs')"   # docs for this version
python -c "import liberaqt; help(liberaqt.Locator.click)"                     # any signature
```

Every public call, verified against 0.1.x, is listed in [references/api.md](references/api.md).
Behaviour that is broken or surprising in 0.1.x is in
[references/limitations.md](references/limitations.md). Read that file before working with QML.
Two more references, read when the task needs them:

- [references/recipes.md](references/recipes.md): measured ways to drive message boxes, file
  dialogs, menus, combo boxes, tabs and docks, item views, wizards, tooltips, long operations,
  child processes, help links and self-painted widgets.
- [references/suite-design.md](references/suite-design.md): fixture scopes, page objects, object
  maps, keeping a shared application clean between tests.

The sister skills: `setup` takes a project with no LiberaQT tests to a first green one;
`review-tests` reviews a suite and ships a checker for the mechanical mistakes; `migrate-tests`
ports a Squish, pytest-qt or pywinauto suite; `troubleshoot` diagnoses failures.

## The loop: look, write, run, read the failure

1. **Confirm the application can be driven.** Run `liberaqt doctor "<path to exe>"`. If it does
   not report a matching agent, no test code will help; switch to the `troubleshoot` skill. If the
   project has no LiberaQT tests yet, follow the `setup` skill first.
2. **Look before you write.** Get every selector from the live application:

   ```bash
   liberaqt inspect "<exe>" --depth 3
   ```

   Each row is checked against the same engine the test uses, and its status says how far to
   trust it:

   | Status | Meaning |
   |---|---|
   | `unique` | Use it. A two-part one (`QDockWidget#IndexWindow QLineEdit`) is unique beneath the ancestor it names first, which is how `inspect` tells apart objects with no handle of their own |
   | `positional (N of this type)` | No stable handle (see "Choosing a selector" below) |
   | `..., hidden` | Exists but is not shown right now (a closed menu, a page not selected). It resolves, but a click reaches it only once it is shown |

   `inspect` never builds a selector from what a field holds, because that changes the moment
   someone types. The application's source code is a good hint for `objectName`s, but confirm
   every selector live: type matching follows inheritance, so a selector that looks unique in the
   source can match several objects at runtime.

   The output of a large application runs to tens of kilobytes. `--window TITLE` keeps only the
   windows whose title contains TITLE, and `--grep TEXT` only the rows that mention TEXT. When
   you need just a few selectors, use the **`explorer` agent**, which returns a short verified
   table. `inspect` sees the windows open once the application has started. For a dialog you
   have to navigate to, open it from a throwaway script and inspect it there:

   ```python
   from liberaqt import liberaqt

   with liberaqt(default_timeout=15.0) as lq:
       app = lq.launch(EXE, timeout=120.0)
       app.window(title="Main Window").menu("Edit > Preferences...").trigger()
       dlg = app.wait_for_window(title="Preferences", timeout=10)
       print(dlg.inspect())                                       # the whole dialog
       print(dlg.locator("QGroupBox[title='Fonts']").inspect())   # or one part of it
   ```

   `liberaqt inspect "<exe>" -i` does the same interactively, with `app` and `win` bound. A
   dialog is a child of the window that opened it, so the window's table leaves the dialog out
   and names it at the end: inspect each window on its own.
3. **Write the test** following the rules below.
4. **Run it.** When it fails, read the root cause and `liberaqt-trace/` before you change
   anything (see "When it fails").
5. **Prove it can fail.** Once the test is green, change one expected value, confirm the test goes
   red with a readable message, then restore the value. It is easy to write a GUI assertion that
   passes whatever the application does.
6. **Run the checker** from the `review-tests` skill over the files you changed. It finds an
   assertion missing its parentheses, a menu path never triggered, a `sleep`, and the other
   mistakes that pass silently.

## Project setup

The pytest plugin loads itself once `liberaqt` is installed. **Do not** add
`pytest_plugins = ["liberaqt.pytest_plugin"]` to a conftest: that registers the plugin a second
time and pytest aborts.

```toml
# liberaqt.toml, at the pytest rootdir. Relative paths are relative to this file.
[liberaqt]
executable = "C:/Program Files/MyApp/myapp.exe"
object_map = "objects.yaml"        # optional; enables win.obj("dotted.name")
timeout = 10.0
```

| Fixture | Scope | Use |
|---|---|---|
| `app` | function | a fresh application for each test |
| `app_session` | session | one shared application; get windows with `app_session.window(...)` |
| `win` | function | first window of a **fresh** `app`. Requesting it alongside `app_session` launches a second process |
| `liberaqt` | session | the driver; build your own fixtures on it |

Launching a large application for every test is slow, so suites usually use a module-scoped
fixture. **Build it on the `liberaqt` fixture, not on a new `LiberaQt()`.** Only applications
launched through that fixture get a failure screenshot and protocol log, and only they honour
`--liberaqt-timeout` and `--liberaqt-slowmo`:

```python
import pytest
from liberaqt import LiberaQtError

@pytest.fixture(scope="module")
def app(liberaqt):
    application = liberaqt.launch(EXE, timeout=120.0, object_map="objects.yaml")
    try:
        application.wait_for_window(title="Tip of the Day", timeout=5).close()
    except LiberaQtError:
        pass  # not shown on every start
    yield application
    application.close()
```

A fixture for something that may be missing (an application, a licence, a file) must call
`pytest.skip`, never raise: a fixture error is not covered by `xfail`.

### In CI

A runner has no agent and often no display. The docs have a full page and a GitHub Actions job:
[Running in CI](https://sargis2000.github.io/LiberaQt/guide/ci/), or `liberaqt docs` offline.
These are the steps that catch people out:

- **Install the agent from the application:** `liberaqt agents install "<exe>"` reads the ABI
  from the binary. Pass `--base-url https://github.com/sargis2000/LiberaQt/releases/download/<release>`
  to pin it to the release the package came from. Then run `liberaqt doctor "<exe>"` as a step
  of its own: it exits non-zero when no agent matches.
- **Linux:** `xvfb-run -a pytest ...`, or `--liberaqt-headless` where nothing can be installed. The
  second needs Qt's offscreen plugin, which an application as shipped often lacks. **Windows:** no
  headless mode; the runner needs a logged-in desktop session, which GitHub's hosted Windows runners
  have and a runner installed as a service does not.
- **A missing application skips, and skips pass.** Pass `--liberaqt-exe=<exe>` explicitly and
  add `-rs` so the job log shows every skip and its reason.
- **Upload `liberaqt-trace/` on failure.** The token is redacted from it. Raise the timeout on
  slow runners with `--liberaqt-timeout 15`, which overrides `liberaqt.toml`.

## Choosing a selector

Prefer the most stable handle the application gives you, in this order:

1. **`objectName`.** `QPushButton#okButton`. If the name contains spaces or slashes, use
   `[objectName='comment/context view']`, because `#` only takes an identifier.
2. **Visible text.** `QPushButton[text='Apply']`. Breaks when the product is translated or the
   wording changes. Never a field's contents, which change as soon as someone types.
3. **A description**, for a widget with no caption: `QLineEdit[placeholderText='Filter']`,
   `QToolButton[toolTip='Previous search']`, `*[accessibleName='Volume']`. Translated like text.
4. **Structure.** `QDockWidget#IndexWindow QLineEdit`, `QListView:has(QLabel[text='Inbox'])`.
5. **Position.** `.nth(3)`. Last resort, and needs a comment. If the application is yours, add an
   `objectName` instead.

`inspect` ranks its suggestions in this order. A caption with a number in it (`3 items`) is
ranked after the structure, because it changes with the data.

Four rules that catch people out:

- **Type matching includes subclasses.** `QPushButton` also matches `MyButton : QPushButton`. Use
  `QPushButton!` for the exact class. You cannot work out uniqueness by reading a tree dump. Ask
  the engine (`.count`, `inspect`, `explorer`).
- **A window is not inside its own subtree.** Get a window with `app.window(title=...)` or
  `app.wait_for_window(...)`, not with a locator.
- **Class names may be namespaced.** `Aqwidget::AQDockWidget` works as written.
- **`:has(X)` and `:parent(X)` are filters.** They return the object on the left.
  `.parent()` and `.ancestor("QDockWidget")` move up the tree and return a different object.
  `ancestor()` can return a subclass, so compare handles (`loc.resolve()`), not class names.

Selectors that keep breaking belong in an object map (`objects.yaml`, used through
`win.obj("dialog.ok")`). `liberaqt inspect "<exe>" --map objects.yaml` writes a first draft from
every unique selector, one section per window. Rename its keys and delete what you will never
use. Check the map against the live application with
`liberaqt inspect "<exe>" --validate objects.yaml`. It exits non-zero on a missing, ambiguous or
unparseable entry, so it also works as a CI check after the application is upgraded.

## Rules that make GUI tests reliable

**Assert with `expect`, never with a single read.** `expect(loc).to_have_text("Ready")` retries
until the text matches or the timeout expires. `assert loc.text == "Ready"` reads once and races
the application. `expect(loc).not_.to_have_text("Loading")` also retries, until the condition stops
being true. The object still has to be there: for one that should be gone, assert
`expect(loc).to_have_count(0)`. Pass `timeout=` on one assertion when that step is genuinely slow.

**Never `sleep`.** Every action resolves its target, checks it is actionable, acts and then
waits for the application to go idle. If you seem to need a sleep, you are waiting for something
specific, so wait for that instead:

| Waiting for | Use |
|---|---|
| a window or dialog | `app.wait_for_window(title=..., timeout=...)` |
| a widget's state | `expect(...)` |
| a model filled by a worker thread | `expect(view.row(index=0), timeout=30).to_exist()`, or `view.row(has_text="A").click(timeout=30)` |
| a job that finishes by itself | `loc.wait_for_signal("finished", timeout=...)`. Never for what a `click()` did at once: that is over when the call returns |
| something outside the application | `liberaqt.waits.wait_until(lambda: path.exists(), timeout=...)` |

`app.wait_for_idle()` returns as soon as the event queue is empty, so it does **not** cover a
model that a worker thread fills later.

**Locators are strict.** A selector that matches two objects raises `AmbiguousSelectorError`;
it does not pick one for you. The same goes for a row, a tab, an entry of a combo box or of a menu
whose text stands there twice. Write a better selector first. Use `.first` or `.nth(i)` only when
the order really means something. When several objects match and only one shows, say so in the
selector:

```python
win.locator("QTabBar:visible").select_tab(text="Index")
```

**Chaining from a narrowed locator searches inside it.**
`win.locator("QDockWidget#IndexWindow").first.locator("QLineEdit")` means the line edit *inside
that dock*.

**Type into the field, not into the window.** `field.type("...")` gives the field the focus first,
also while another program is in front. `win.keyboard.type("...")` goes to whatever has the focus in
that window. Assert on where the text ended up (`expect(field).to_have_text(...)`), not on which
widget has focus.

**`type()` tests behaviour; `fill()` sets up state.** `type()` sends key events the way a user
does, and goes on in the next field after a `<Tab>`. `fill()` writes the text directly. That makes it
fast, and it works on a field in a tab page that is not shown, but no key events are sent:
`textEdited` handlers do not run and no completer opens. Use `fill()` to prepare a test and `type()`
for the input the test is about. What a user could not have entered, `fill()` refuses: anything in a
read-only or disabled field, a text that is too long or that the field's validator rejects.

**Keep native input, which is the default.** It goes through Qt's real input path (hit-testing,
focus-on-click, popup dismissal, modal blocking), so it fails exactly where a user would.
`mode="synthetic"` reaches widgets that are covered, off-screen or on a hidden tab page. Use it
for a single call, with a comment explaining why the user's path cannot be tested.

**Selecting means clicking.** `select_tab`, `select_item`, `select_option`, `spin` and
`win.menu(...).trigger()` all click the way a user does. A tab scrolled off its bar, or an entry
at the bottom of an overlong menu, therefore fails in native mode. `mode="synthetic"` sets the
state directly instead.

**What a user could not do is refused**, and the error says why: a click at a window behind a modal
dialog, at something covered or scrolled out of its view, a key for a row that is not the current one,
a disabled entry. Such an error is about the test's path through the application far more often than
about the library, so look at the pictures in `liberaqt-trace/` before you reach for
`mode="synthetic"`.

**Menus do not retry.** `win.menu("File > Export > PDF...")` must match every level exactly,
including case, and it fails at once. List a level before writing the path --
`win.menu("File > Export").entries()`, or `loc.context_menu_entries()` for a context menu -- or
copy it from the error, which lists the entries that do exist.

**Expect a refusal quickly.** When a test asserts that an action fails, pass `timeout=0`.
Otherwise the test waits out the whole timeout before raising the error it predicted.

**Check that a window closed with `expect(dlg).to_be_hidden()`.** It waits for that, whether the
application destroys the dialog or only hides it.

## When it fails

A locator that cannot be resolved raises **`LiberaQtTimeoutError`**, with the real error
attached as `__cause__`. Walk to the end of the chain rather than counting its levels:

```python
import pytest
from liberaqt import LiberaQtTimeoutError, ObjectNotFoundError

def root_cause(exc):
    while exc.__cause__ is not None:
        exc = exc.__cause__
    return exc

with pytest.raises(LiberaQtTimeoutError) as excinfo:
    win.locator("QPushButton#nope").click(timeout=0)
assert isinstance(root_cause(excinfo.value), ObjectNotFoundError)
```

The root cause names the problem and usually lists near misses. Next, look at
`liberaqt-trace/` (a screenshot of every window of every running application, plus the last
protocol messages).
Then rerun with `--liberaqt-slowmo 0.5` to watch the test. The `troubleshoot` skill has a
checklist for each error type.

## Things that are not widgets

- **A widget that draws its own contents** (a chart, a schematic, a canvas) contains no child
  objects, so no selector can reach inside it. Use its meta-object instead: `loc.methods()` lists
  what can be called, and `loc.invoke("setZoom", 2.0)` calls it. Coordinates
  (`win.mouse.click(x=..., y=...)`) are the last resort.
- **Item views.** A cell has no object of its own, so `row()`, `cell()` and `item()` address one
  by position or text. They are locators like any other, looked up when used, waited for, and strict;
  an action scrolls to its row: `table.row(has_text="Widget A").context_menu("Delete")`.
  `row(...).cell("Price")` is a cell of that
  row. The other calls work beneath the row they are chained off, which is how to walk down a tree:
  `tree.item("Arithmetic").to_records()` reads that row's children. Where names repeat, address by
  position, `tree.row(index=2).cell(0, "Name")`.
  A row found by its text can be kept: it is still that row after a sort or a filter, and
  `expect(row).to_be_hidden()` passes once it has gone. Keys go to the view's current row, and a key
  for another one is refused: click a row before pressing a key at it.
- **A window that belongs to a child process** (a configurator or viewer the application starts)
  has its own agent. Reach it with `app.wait_for_child_agent()` and then
  `app.attach_child(endpoint)`. A child process can outlive the application, so terminate it in
  your fixture teardown if necessary.
- **Documentation, Help menus and links.** What they open is usually outside the application.
  Wrap the action in `with app.expect_opened() as opened:` and check `opened.value.kind`: a
  `"url"` is captured rather than opened (no browser tab appears), and `opened.value.url.fetch()`
  reads the page so you can assert its `title`; a `"process"` is a Qt program you can
  `app.attach_child()`; a `"window"` is a dialog in the application. A link inside a
  `QTextBrowser` is followed with `view.click_link("its text")`.
- **QML.** Locators find Quick items and read their properties; typing at them and screenshots of
  them work, and clicking does not. A scene inside a `QQuickWidget` is not reached at all. See
  [references/limitations.md](references/limitations.md) before writing a QML test.
