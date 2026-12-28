# Troubleshooting

Most LiberaQT problems fail *silently* rather than loudly, so the symptom rarely names the cause.
This page is organised by what you actually see.

## pytest dies before running anything

```
ModuleNotFoundError: No module named 'liberaqt'
```

...during config parsing, with no test collected.

The package registers a `pytest11` entry point. If the metadata is installed but the module is not
importable — you moved or renamed something under `src/` — pytest dies at startup. It looks
nothing like an install problem.

```bash
pip install -e ".[dev]"
```

## "the liberaqt agent did not report a port"

The application launched but no agent called home. In order of likelihood:

1. **No agent for that ABI.** Run `liberaqt doctor <exe>`. An agent for the right Qt version but
   the wrong compiler or architecture will not load.
2. **The application is statically linked.** `doctor` says so. It cannot be driven: there is no
   plugin loader to inject through, and the embed API sketched in
   [INJECTION.md §4](INJECTION.md#4-in-app-opt-in-most-robust-requires-app-cooperation) is
   declared in `embed.h` but not implemented.
3. **A stale agent is shadowing the right one.** `doctor` marks it `STALE`. Rebuild it.
4. **A bundled `qt.conf`** redirecting plugin paths.
5. **The process never constructs a `QGuiApplication`.** A `QCoreApplication`-only tool ignores
   the injection environment entirely. Launch it with whatever arguments make it build a GUI.

Only generic-plugin injection is implemented; the other modes in
[INJECTION.md](INJECTION.md) are designs.

Make Qt explain itself:

```bash
QT_DEBUG_PLUGINS=1
```

Pass it through the launch -- `lq.launch(exe, env={"QT_DEBUG_PLUGINS": "1"})` -- and the
`LaunchError` carries the application's last 40 lines of output in `exc.data["log"]`. The trace
is long, so for all of it run the application by hand with the variable set.

Qt then narrates every plugin it considers, prints the keys it extracted from each, and says why
it refused one. This is the highest-value diagnostic in the whole system — reach for it early.

## A child process has no agent

Check what is actually loaded in it:

```powershell
(Get-Process -Id <pid>).Modules |
    Where-Object { $_.ModuleName -match 'Qt5Gui|Qt6Gui|qwindows|liberaqt' } |
    Select-Object -Expand ModuleName
```

| What you see | Meaning | Fix |
|--------------|---------|-----|
| no `Gui`, no `qwindows` | the process never built a GUI | none — launch the tool yourself instead |
| `qwindows` but no `liberaqt` | the plugin was found and refused | `QT_DEBUG_PLUGINS=1`; check the ABI keys |
| `liberaqt` present | the agent loaded | look for its `<pid>.port` file |

See [Child processes](guide/child-processes.md) for the full story, including why one plugin key
cannot serve two architectures.

## A test times out on a locator that clearly exists

Remember that **a not-found locator surfaces as a timeout**, with the real error on `__cause__`:

```python
from liberaqt import LiberaQtTimeoutError     # exported here, not from liberaqt.errors

def root_cause(exc):
    while exc.__cause__ is not None:
        exc = exc.__cause__
    return exc

try:
    win.locator("QPushButton#save").click()
except LiberaQtTimeoutError as exc:
    print(root_cause(exc))    # ObjectNotFoundError, AmbiguousSelectorError, ...
```

Walk the chain rather than reading `__cause__` once: an action nests two retries
(`TimeoutError -> TimeoutError -> ObjectNotFoundError`) while `resolve()` nests one.

Then check, in this order:

1. **Is it ambiguous?** `win.locator("...").count`. Type matching walks the inheritance chain, so
   `QPushButton` also matches every subclass. If the matches an `AmbiguousSelectorError` lists are
   all the *same* object, the agent is from 0.1.0-dev.6 or older, which matched an object once
   per path to it: most items in a Qt Quick Controls scene several times over, and a field once
   for every `QWidget` around it in `QWidget QLineEdit`. `liberaqt agents update` replaces it.
2. **Are you searching the right root?** A window is never inside its own subtree.
3. **Is the objectName really an identifier?** Names with spaces or slashes need
   `[objectName='...']`, not `#`.
4. **Is the class namespaced?** `QMetaObject::className()` reports the qualified name.
5. **Was it `positional` when `liberaqt inspect` suggested it?** An `:nth()` counts objects in the
   order the engine finds them, so one that comes or goes before it -- a dock, a status bar
   message -- moves it on. Find the widget by something it has (`print(win.inspect())` again),
   scope it beneath an ancestor that is unique, or give it an `objectName` in the application.

`liberaqt inspect --interactive` answers all five in about a minute.

## The click does nothing

- **Is something covering it?** In native mode the actionability check names an obscuring widget
  or a blocking modal. It detects but does not yet route around it.
- **Is a popup holding a mouse grab?** A `QCompleter` popup is a top-level window with an
  application-wide grab, and it will swallow the click that follows it. Dismiss it with
  ++escape++ first.
- **Is the target off-screen or in a hidden tab?** A user could not click it either. Use
  `mode="synthetic"` if reaching it anyway is what you want.
- **Is the window inactive?** A native press activates it first, but a *synthetic* one does not.
- **Was the target still moving?** Waiting for idle covers the event queue, not animations, so an
  action right after one that starts a slide or an expansion can land mid-animation. Assert the
  end state with `expect(...)` before acting on what the animation revealed.

## A row is the wrong row, or is no longer in the view

- **`StaleObjectError: the item is no longer in the view`.** The row you kept has been removed or
  filtered out, or it reads something else now. The message says which row was asked for. If the
  row's text changed, ask for it by the new text; if a filter hides it, clear the filter.
- **A click on a row selects another one, or `row.screenshot()` is the whole list.** The agent is
  0.1.0-dev.8 or older. It keeps the position a row was found at, so sorting or filtering puts
  another row there, and a position past the end stands for the view itself -- all of it with no
  error. `liberaqt agents update` replaces it. Until then, ask for the row again after anything
  that reorders the view, rather than keeping it.
- **A key goes to another row.** Keys go to the view, which gives them to its current row: click
  the row first.
- **`the two items do not fit in the view together`.** `drag_to` cannot scroll halfway through a
  drag. Make the window taller, or collapse what lies between the two rows.

## A regular expression in a selector matches nothing

Releases up to 0.1.0-dev.4 unescaped *every* backslash inside a quoted value, so
`[text~='^\w+$']` reached the agent as `^w+$` -- no error, just no match. Now only `\'`, `\"`
and `\\` are escapes and every other backslash is kept, so a regular expression is written as
it is. The doubled form works on every build:

```python
win.locator(r"QLabel[text~='^\w+$']")            # releases after 0.1.0-dev.4
win.locator(r"QLabel[text~='^\\w+$']")           # every build: the agent receives ^\w+$
```

## Typing goes nowhere

`QApplication::focusWidget()` is null whenever the application is not the foreground one, which is
normal under test and guaranteed when several are running. Keys are therefore aimed at a
**window**, and Qt hands them to its focus object.

- Click the field first — that is what sets focus.
- Assert on **where the text landed**, not on `hasFocus()`.

## `UnsupportedOperationError`

The agent does not implement that command. Ask what it does implement:

```python
app.capabilities["commands"]
app.supports("quick.evaluate")
```

Currently unimplemented, and expected to raise: all `quick.*` commands (so `evaluate()` on a
locator or an application), and `record.start` / `record.stop` (so `liberaqt record`).

The same error also means "not for this kind of object": mouse input and `highlight()` at Qt
Quick items and windows, and `app.screenshot()` while the application is in the background (next
section).

Note this error is **not retryable**, so it fails in milliseconds rather than burning the timeout.

## A screenshot is missing, or raises

- **`app.screenshot()` raises `nothing to grab`** whenever the application is not the active one
  -- common with several applications running, or after a click in another. It grabs the active
  window only. `win.screenshot()` grabs that window whatever is in front, so use it.
- **A failure screenshot in `liberaqt-trace/` is missing**, with a
  `liberaqt: no screenshot of window N ...` warning. The plugin grabs every window by itself, so
  an application in the background still gets its pictures; the warning says why the window it
  names could not be grabbed. For a Qt Quick window that means an agent built without Qt Quick,
  or one from 0.1.0-dev.6 or older, which could not grab Qt Quick at all; `liberaqt agents update`
  replaces the second. The other windows' pictures and the protocol log are still written. With no window
  named, `liberaqt: no screenshot for ...` means the application had no visible window, or could
  not even list its windows, usually because it had exited.
- **`win.screenshot()` raises `StaleObjectError`.** The window has closed: take the screenshot
  while it is open. An agent from before this was fixed returns a picture of whichever window is
  active instead, with no error; `liberaqt agents update` replaces it.

## Checking that a window closed

`expect(win)` has only `to_have_title()` and `to_be_active()` -- no `not_`, no visibility. Once a
window has closed, `win.exists` is `False` -- so is `exists` on any locator searching inside it
-- and every other read through its old `Window` raises `StaleObjectError`. Wait on `exists`:

```python
from liberaqt.waits import wait_until

wait_until(lambda: not dlg.exists, timeout=10, description="Preferences closed")
```

## QML: discovery, keys and screenshots work; the mouse does not

Locators reach `QQuickItem`s and read their properties, and `object.tree` walks into a
`QQuickWindow`'s `contentItem`, each object once. Measured against qmleasing and against Qt's
own Qt Quick Controls example `quick/layouts`, on Qt 6.7.3, 6.5.3 and 5.15:

| At a Quick item or window | Result |
|-----------------|--------|
| `type`, `press`, `win.keyboard.*` | works, natively and synthetically. The item is given focus first, as a click would give it; keys aimed at a Quick window go to the item focused in it |
| `screenshot()` of a Quick window or item | works. An item is the part of its window's picture that it covers |
| `click`, `double_click`, `hover`, `wheel`, `drag_to`, `win.mouse.*` | `UnsupportedOperationError`: mouse input at Qt Quick is not supported yet |
| `highlight()` | `UnsupportedOperationError` |
| `geometry` | `()` rather than `(x, y, w, h)` |
| reading properties, `expect(...).to_have_property(...)` | works |

After synthetic keys, read an item's `focus` rather than `activeFocus`: Qt gives active focus only
inside the window that has focus, and synthetic input activates nothing. Native keys first bring
the item's window to the front, as the click before a user's typing would.

!!! warning "A scene inside a `QQuickWidget` is not reached"
    A `QQuickWidget` draws its Qt Quick scene from a window that is never shown. That window is
    not in `app.windows`, and the scene is not under the widget, so
    `win.locator("QQuickWidget QQuickItem")` finds nothing. The `QQuickWidget` itself is an
    ordinary widget: it can be found, its properties read back, and its screenshot shows the
    scene. Measured on Qt's own `quickwidget` example, Qt 6.7.3.

!!! warning "An older agent types into another window"
    An agent from 0.1.0-dev.6 or older returns normally from `type()` and `press()` at a Quick
    item or window **and types into the application's widget window** instead, into whatever has
    focus there: typing `9` at a `QQuickText` turned qmleasing's spin box from 500 into 9500.
    `liberaqt agents list` shows each agent's revision, and `liberaqt agents update` replaces one
    that is behind.

!!! warning "An older agent matches a Qt Quick Controls item several times"
    An agent from 0.1.0-dev.6 or older matches most items in a Qt Quick Controls scene several
    times over, each time as the same object: on Qt's own `quick/layouts` example, 4 `TextField`s
    matched 16 times. A strict selector for one of them raises `AmbiguousSelectorError` listing the
    same object again and again, `.count` and `.all()` count the repeats, and `:nth(1)` can name
    the same object as `:nth(0)`. `liberaqt agents update` replaces the agent.

!!! note "Quick support is optional at build time"
    `agent/CMakeLists.txt` compiles the Quick backend only when `find_package(Qt Quick Qml)`
    succeeds. Without it, `LIBERAQT_HAVE_QUICK` is undefined and Quick support compiles out
    entirely. Check `app.capabilities["quick"]` before debugging any QML failure.

## A widget has nothing inside it

A widget that paints its own contents has no child objects at all — no per-item objects, no
accessibility children. No selector will ever reach inside it.

The meta-object is the way in:

```python
loc.methods()                 # what can be called
loc.invoke("someSlot", 1, 2)
```

## Things that look like bugs and are not

| Observation | Explanation |
|-------------|-------------|
| A search from the tree root finds zero windows | a window is never inside its own subtree |
| `ancestor("QDockWidget")` returns a different class name | ancestor matching walks the inheritance chain; compare handles |
| Object counts change between runs of a QML app | a Quick scene's object count tracks the window size |
| A child process outlives the test | cleanup only terminates what the launcher started |
| `scroll_into_view()` succeeded but nothing scrolled | only a `QScrollArea` ancestor is scrolled; with none, it does nothing silently |
| `highlight()` succeeded but no box appeared, or it is around something else | the object is hidden, behind another tab or scrolled away, and the agent is 0.1.0-dev.8 or older; a newer one raises and says which -- update the agent |
| `filter(has_not=...)` returns everything | the agent is 0.1.0-dev.4 or older and ignores it; a current client refuses it on such an agent with `UnsupportedOperationError` -- update the agent |
| `[role=...]`, `[path=...]`, `[qmlId=...]`, `[index=...]` match nothing | any key other than `text` and `objectName` is read as a Qt property, and those are not properties |
| `[text='Search']` matches an empty line edit | `text` falls back to `placeholderText` when the text is empty |
