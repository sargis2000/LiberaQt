# Troubleshooting

Most LiberaQT problems fail *silently* rather than loudly, so the symptom rarely names the cause.
This page is organised by what you actually see.

## First: do the client and the agent belong together?

Upgrading the package does not change the agents that are installed, and an old agent under a new
client can fail in ways that nothing on this page explains. A launch warns of an agent that came
with another release, which pytest shows below the results, and `liberaqt doctor` marks it. This
brings both parts up to date:

```bash
pip install -U liberaqt
liberaqt agents update
```

An agent that you built yourself is never replaced: build it again from the sources of the same
version.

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

## "the application ended before the agent connected"

It started and was gone before a test could use it. The error quotes its last lines, which
usually name the cause, and adds what to do about the ones it knows. Run the application by hand
to see whether it starts at all.

| It said | Cause | What to do |
|---------|-------|------------|
| `could not connect to display` | Linux, and there is no screen | `xvfb-run -a pytest ...`, or `--liberaqt-headless`: see [Linux](guide/linux.md#on-a-server-or-a-ci-runner) |
| `Could not find the Qt platform plugin "offscreen"` | the application was shipped without it, and headless needs it | `xvfb-run -a pytest ...` instead |
| `Could not load the Qt platform plugin "xcb" in "" even though it was found` | a library that the plugin needs is missing: since Qt 6.5 often `libxcb-cursor0` | install the ones [Running in CI](guide/ci.md#3-give-the-windows-somewhere-to-exist) lists |
| `Failed to create OpenGL context` | Qt Quick found no OpenGL | `QT_QUICK_BACKEND=software` in its environment |
| `Cannot mix incompatible Qt library` | two versions of Qt met in it | look at what `LD_LIBRARY_PATH` names |

## "no liberaqt agent for Qt 6.?", or "it may not be a Qt application"

LiberaQT did not find the application's Qt. `launch()` looks where the system would, with the
environment that the application gets. If the error says that its `Qt6Core.dll` or
`libQt6Core.so.6` is not found, the application could not start either: name the folder of its Qt
in `PATH` or `LD_LIBRARY_PATH`, or for one launch
`lq.launch(exe, env={"PATH": r"C:\Qt\6.7.3\msvc2019_64\bin"})`.

A debug build made with MSVC needs an agent of its own: see
[A debug build with MSVC](getting-started/install.md#a-debug-build-with-msvc).

## "the liberaqt agent did not report a port"

The application launched but no agent called home. When a library that the agent needs is missing,
the error says `the liberaqt agent could not load into the application` and names it. Otherwise,
in order of likelihood:

1. **No agent for that ABI.** Run `liberaqt doctor <exe>`. An agent for the right Qt version but
   the wrong compiler or architecture will not load.
2. **The application is statically linked.** `doctor` says so. It cannot be driven: there is no
   plugin loader to inject through, and the way round it that
   [INJECTION.md §4](INJECTION.md#4-an-agent-linked-into-the-application-not-implemented) sketches
   is not implemented.
3. **A damaged agent is in the way of the right one.** `doctor` marks it `STALE`. Install it again.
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

## "the agent did not answer within ..."

The agent reported its port and then the application was too busy to answer, which it does from
its GUI thread. An application that loads a lot as it starts can take longer than the 30 seconds
that a launch allows: `lq.launch(exe, timeout=120)`. The same goes for a program that it starts,
`app.attach_child(timeout=120)`. If it never answers, it is most likely stuck in a dialog of the
system or waiting for something, so look at its window.

## The application stands still for up to 30 seconds, now and then, on Linux

An ordinary click ends in `no response to sync.wait_idle within 15.0s`, and the same test passes
when it is run again. The copy of the application before this one was ended while it was saving
its settings. Qt guards a settings file with a lock beside it, such as
`~/.config/YourCompany/YourApp.conf.lock`. When that is left behind empty, Qt cannot tell that its
owner is gone, and waits until it is 30 seconds old.

- **`app.kill()` can do this**, and so can a test run that is ended from outside. End with
  `app.close()` where you can: it gives the application time to save and to finish.
- **Settings of their own keep tests apart**, which is worth having anyway, since no test then
  starts with what another one saved:
  `lq.launch(exe, env={"XDG_CONFIG_HOME": str(tmp_path)})`.

## `IdleTimeoutError`, and the application does nothing

The application is busy in a way that does not show: it works for a long time in one go, or again
and again without a pause. The time it spends waiting for a processor does not count, so a loaded
machine alone does not cause this.

There is one exception, a virtual machine that is fully loaded itself and whose host is too. It
cannot tell how long its host kept it waiting, so a wait that takes 0.05 s elsewhere took 2 to 3 s
there. Give the run a longer `default_timeout`, or one of the two machines less to do.

## `ConnectionLostError`

The application is gone. `the application has quit` says that it went by itself, so look at what
the test did before: closing the last window makes most applications quit. Anything else means
that it crashed, or that something ended it. `app.logs` has what it printed, and `app.close()`
returns its exit code.

Under pytest the message also names the test in which that happened, as in `the application is gone:
it has crashed, or something ended it, during tests/ui/test_export.py::test_pdf`. With `app_session`
that is often an earlier test than the one that fails, and it is the one to look at.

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
from liberaqt import LiberaQtTimeoutError

def root_cause(exc):
    while exc.__cause__ is not None:
        exc = exc.__cause__
    return exc

try:
    win.locator("QPushButton#save").click()
except LiberaQtTimeoutError as exc:
    print(root_cause(exc))    # ObjectNotFoundError, AmbiguousSelectorError, ...
```

Then check, in this order:

1. **Is it ambiguous?** `win.locator("...").count`. Type matching walks the inheritance chain, so
   `QPushButton` also matches every subclass.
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
- **Is the target scrolled away, off-screen or in a hidden tab?** A user could not click it either,
  and the error says which it is. `scroll_into_view()` brings back what is scrolled away; use
  `mode="synthetic"` if reaching the rest anyway is what you want.
- **Is the window inactive?** A native press activates it first, but a *synthetic* one does not.
- **Did something else come to the front?** Qt closes the open menus and combo box lists then.
  `menu(...)` and `select_option()` open them again. A menu that your test opened with a click of
  its own stays closed.
- **Was the target still moving?** Waiting for idle covers the event queue, not animations, so an
  action right after one that starts a slide or an expansion can land mid-animation. Assert the
  end state with `expect(...)` before acting on what the animation revealed.

## A drag never ends, or drops nothing

- **Nothing is dragged with `steps=1`.** The lists, tables and trees of Qt 5 pick a row up on the
  second move of the pointer. Leave `steps` alone, and by hand move the pointer at least twice
  between `down()` and `up()`.
- **Nothing is dragged with `mode="synthetic"`.** Some widgets look at the state of the mouse before
  they begin, and Qt knows only that of native input. Use the native mode for a drag.

## A row is the wrong row, or is no longer in the view

- **`no item in the view reads 'Widget A'`.** The row has been removed or filtered out, or it reads
  something else now. If its text changed, ask for it by the new text; if a filter hides it, clear
  the filter. An element of `.all()` says `the item is no longer in the view` instead.
- **`several rows of the view read 'Widget A'`.** The message says which, and none of them is simply
  taken. Choose one with `.first`, `.last` or `.nth(i)`, or look for it beneath its parent, as in
  `view.item("Tools").item("Widget A")`.
- **`a view gives keys to its current row, which is not this one`.** Click the row before you press
  a key meant for it.
- **`the two items do not fit in the view together`.** `drag_to` cannot scroll halfway through a
  drag. Make the window taller, or collapse what lies between the two rows.
- **`the search stopped after loading 100 closed branches`.** The text may be further down. A tree
  can have the whole disk beneath it, so a search does not go on for ever. Look first for the row
  that it is beneath: `tree.item("src").item("main.cpp")`.
- **A row that is there reads `is_visible` as `False`.** It is in a branch that is closed, or its
  row is hidden. Reading it does not open the branch; an action on it does.

## A regular expression in a selector matches nothing

Most likely Python took the backslashes before LiberaQT saw them. Write the selector as a raw
string. Inside the quotes only `\'`, `\"` and `\\` are escapes, and every other backslash reaches the
regular expression:

```python
win.locator(r"QLabel[text~='^\w+$']")
```

`~=` finds the expression anywhere in the text, so say `^` and `$` where the whole of it is meant.

## Typing goes nowhere

`QApplication::focusWidget()` is null whenever the application is not the foreground one, which is
normal under test and guaranteed when several are running. Keys are therefore aimed at a
**window**, and Qt hands them to its focus object.

- Type into the field, `win.locator("QLineEdit#name").type("...")`: it is given the focus first.
  `win.keyboard.type("...")` goes to whatever has the focus in that window, so click a field before
  it.
- Assert on **where the text landed**, not on `hasFocus()`.
- **A field that a double click opened may have closed again.** A cell being edited, or a caption
  being edited in place, often closes when it loses the focus, and that happens when another program
  comes to the front. Type into the field itself, as in `table.locator("QLineEdit").type("new")`, so
  that a field which is gone is reported. Do not run two suites on one desktop at the same time, since
  each brings its own windows to the front.
- `StaleObjectError: the window closed when 3 of the 10 characters had been typed` means what it
  says: `Return` closed the dialog, for example. The rest is not typed anywhere else, and the text is
  not begun again.
- **A `<b>` in the text was pressed as the key B**, and a `<int>` is refused: `'int' names no key this
  Qt knows`. `type(text, chords=False)` types a text as it stands.

## `UnsupportedOperationError`

The agent does not implement that command. Ask what it does implement:

```python
app.capabilities["commands"]
app.supports("input.drag")
```

A command that the client has and the agent has not usually means that the two are from different
releases: see [the top of this page](#first-do-the-client-and-the-agent-belong-together).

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
  names could not be grabbed. For a Qt Quick window that means an agent built without Qt Quick.
  The other windows' pictures and the protocol log are still written. With no window named,
  `liberaqt: no screenshot for ...` means the application had no visible window, or could not even
  list its windows, usually because it had exited.
- **`win.screenshot()` raises `StaleObjectError`.** The window has closed: take the screenshot
  while it is open.

## Checking that a window closed

```python
expect(dlg).to_be_hidden()
```

waits until it has. Then `dlg.exists` is `False`, and so is `exists` of anything searched for inside
it. That holds for a dialog the application destroys and for one it only hides, to show it again
later.

Anything else asked of a window that was destroyed raises `StaleObjectError`.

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

!!! note "Check `app.capabilities["quick"]` first"
    Every published agent drives QML. An application that ships no Qt Quick libraries loads the
    agent's second half, which cannot, and reports `False`; it has no QML to drive. If a program that
    does show QML reports `False`, its agent was built from a Qt without the `qtdeclarative`
    development files (`qt6-declarative-dev` on Ubuntu and Debian). Install them and build it again.

## A widget has nothing inside it

A widget that paints its own contents has no child objects at all — no per-item objects, no
accessibility children. No selector will ever reach inside it.

The meta-object is the way in:

```python
loc.methods()                 # what can be called
loc.invoke("someSlot", 1, 2)
```

A `QFileDialog` with nothing in it is something else: the dialog on the screen is the system's own.
[File dialogs](guide/actions.md#file-dialogs) says how to get Qt's.

## Things that look like bugs and are not

| Observation | Explanation |
|-------------|-------------|
| A search from the tree root finds zero windows | a window is never inside its own subtree |
| `ancestor("QDockWidget")` returns a different class name | ancestor matching walks the inheritance chain; compare handles |
| Object counts change between runs of a QML app | a Quick scene's object count tracks the window size |
| A child process outlives the test | cleanup only terminates what the launcher started |
| `scroll_into_view()` succeeded but nothing scrolled | only a `QScrollArea` ancestor is scrolled; with none, it does nothing silently |
| `[role=...]`, `[id=...]` or `[index=...]` matches nothing | any key other than `text` and `objectName` is read as a Qt property, and those are not properties |
| An empty line edit reads `""`, although it says `Search` | that is only its hint: `loc["placeholderText"]`, or `[placeholderText='Search']` in a selector |
| `is_visible` is `False` where the Qt property `visible` is `True` | what lies in a dock behind another one, or in a pane that is pushed shut, does not show: [what does](guide/actions.md#what-shows-and-what-does-not) |
| A window's title ends in `[*]` | Qt shows a `*` there while something is not saved, and nothing otherwise. The title reads as the application wrote it, so `app.window(title="notes.txt[*]")` |
| `is_checked` is `False` where the Qt property `checked` is `True` | a box that shows the dash of a third state is `is_partially_checked` instead, and a group box without a tick box cannot be checked |
| `menu(...).is_enabled` opens the menu for a moment | many applications work out what is enabled only as they open it |
