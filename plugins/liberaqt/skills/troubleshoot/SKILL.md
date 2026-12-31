---
name: troubleshoot
description: Diagnose why LiberaQT cannot drive a Qt application or why a LiberaQT test fails - "the liberaqt agent did not report a port", LaunchError, AgentMismatchError, a child process with no agent, LiberaQtTimeoutError, ObjectNotFoundError, AmbiguousSelectorError, NotActionableError, StaleObjectError, UnsupportedOperationError, a click that does nothing, typing that goes nowhere, or a flaky UI test. Use as soon as a liberaqt launch or test misbehaves, before changing test code.
---

# Troubleshooting LiberaQT

To have a failing or flaky test diagnosed and fixed in isolation, with the trace and the
reruns kept out of the conversation, use the `test-fixer` agent; it follows this skill.

Most LiberaQT failures are silent. The symptom rarely names the cause, so work through the
checks in order and do not jump to a fix. First decide which kind of failure you have:

- **The application cannot be driven at all.** The launch fails, there is no port, or there is no
  agent. Go to part A. Changing test code will not help.
- **The application is driven, but a test fails.** Go to part B.

## A. The agent never attaches

The application starts, but `launch()` raises `LaunchError` ("the liberaqt agent did not report a
port") or `AgentMismatchError`. Check these in order:

1. **`liberaqt doctor "<exe>"`.** It reads the Qt version, compiler and architecture from the
   binary itself, then says whether a matching agent is installed:
   - **No matching agent.** An agent has to match the application's Qt version, its compiler
     family (MSVC and MinGW cannot be swapped) and its architecture (x86 or x86_64). The 5.15
     agent serves Qt 5.15, the 6.5 agent 6.5 and 6.6, the 6.7 agent 6.7 and later. Get the right
     one with `liberaqt agents install "<exe>"`, which reads all three from the
     binary the way `doctor` does (`--tag <tag>` with the tag `doctor` names works too;
     `--qt`/`--compiler` without the application assume this machine's architecture, wrong for a
     32-bit application on 64-bit Windows), or build it from
     a local Qt kit with `liberaqt agents build --tag <tag>` (`liberaqt agents kits` lists the
     kits on this machine). None is published for Qt 6.0 to 6.4, for Alpine or for ARM: build it.
   - **`debug build`** beside the version, and no match. An MSVC debug build loads debug plugins
     only, and none is published: test the release build, or build a debug agent
     ([how](https://sargis2000.github.io/LiberaQt/getting-started/install/#a-debug-build-with-msvc)).
   - **The agent needs a library that the application does not bring.** The message names it. The
     usual case is a program written purely in QML and shipped without QtWidgets. Take the library
     from the same Qt version, and add its folder with `launch(env=...)` to `PATH` on Windows, to
     `LD_LIBRARY_PATH` on Linux.
   - **`STALE`.** The installed binary does not carry its own plugin key. Rebuild or reinstall
     it.
   - **Static Qt.** The application cannot be instrumented this way, by any means. Only an
     application built with the agent embedded can be driven.
   - **`CANNOT TELL`.** A script or an AppImage, which does not say which Qt the application behind
     it uses. Say it with `launch(exe, qt="5.15")`, as text, and install the agent by naming the
     application itself: `liberaqt agents install "<application>"`.
   - **No Qt found.** Either this is not a Qt application, or its Qt is in a folder that only a
     variable names, `PATH` on Windows and `LD_LIBRARY_PATH` on Linux. An IDE sets that for a
     program it has just built. Run `doctor` with the same variable set, and pass it to
     `launch(env=...)`. A small launcher that starts the real program has no Qt either: give the
     real program.
2. **The process never creates a GUI.** The agent is started by Qt's platform plugin, which only
   exists once a `QGuiApplication` has been constructed. A `QCoreApplication`-only tool ignores
   the injection environment entirely: no agent, no port file, no error. Some tools only build a
   GUI when given certain arguments.
3. **On Linux, is there a screen?** An application without one ends at once, and the `LaunchError`
   says so. Run under `xvfb-run -a`, or with `--liberaqt-headless`, which needs Qt's offscreen
   plugin; an application as shipped often lacks it. An agent from 0.1.0-dev.8 or older also fails
   to load, without a word, on Ubuntu 20.04 and Debian 10 and into most applications that use the
   distribution's own Qt: `liberaqt agents update`.
4. **A bundled `qt.conf`** can redirect plugin paths away from the agent.
5. **Make Qt explain itself.** With `QT_DEBUG_PLUGINS=1` set, Qt lists every plugin it considers
   and why it refuses one. This is the most useful diagnostic there is. Pass it with
   `lq.launch(exe, env={"QT_DEBUG_PLUGINS": "1"})`. The `LaunchError` then carries the
   application's last 40 output lines in `exc.data["log"]`. That output is long, so for the full
   trace run the application by hand with the variable set.

Generic-plugin injection is the only mode that works. If the installed version's `LaunchError`
hint suggests "LD_PRELOAD mode" or "the in-app embed API", ignore it: neither is implemented, and
later builds no longer offer them.

If `doctor` reports a match but the launch still fails, also check `liberaqt agents list` for the
tag in use, and look for a second copy of the agent shadowing it from `LIBERAQT_AGENT_PATH`.

### A child process has no agent

Qt child processes inherit the injection environment and load their own agents. Reach them with
`app.wait_for_child_agent()` and `app.attach_child(endpoint)`. When none appears:

- **The child has a different architecture** (a 64-bit viewer started by a 32-bit application,
  say). Install an agent for each ABI. The launcher offers all of them, and each process picks the
  one it can load.
- **The child never builds a GUI** (see A.2). Launch the tool yourself with the arguments the
  parent would use.
- **Inspect the process.** On Windows,
  `(Get-Process -Id <pid>).Modules | ? ModuleName -match 'Qt.Gui|qwindows|liberaqt'`. No GUI
  module means the process has no GUI. `qwindows` without `liberaqt` means the agent was found
  and refused, so use `QT_DEBUG_PLUGINS`.
- A child's output does **not** reach `app.logs`.

## B. A test fails

### 1. Find the real error

A failure that was retried is raised as `LiberaQtTimeoutError`, with the real error at the end of
its `__cause__` chain. Walk there before you reason about the failure:

```python
def root_cause(exc):
    while exc.__cause__ is not None:
        exc = exc.__cause__
    return exc
```

Then gather the evidence before changing anything:

- **`liberaqt-trace/`** under the pytest rootdir: a screenshot of each window of every running
  application at the moment of failure (`<test>.png` for one window, `<test>.window1.png`, ...
  for several), and the last protocol messages. It is only written for applications launched
  through the plugin's `liberaqt` / `app` / `app_session` fixtures. A window that cannot be
  grabbed is named in a `liberaqt: no screenshot of window N` warning with the reason; for a Qt
  Quick window that means an agent from 0.1.0-dev.6 or older, which `liberaqt agents update`
  replaces, or one built without Qt Quick.
- **`--liberaqt-slowmo 0.5`** pauses before every command, so you can watch the test.
- **`--liberaqt-trace`** logs every protocol message.

### 2. Act on the root cause

**`ObjectNotFoundError`**: nothing matched. Read the near misses in the message first. Then:

- Is the search in the right window? A dialog's widgets are not inside the main window. Get the
  dialog with `app.wait_for_window(title=...)`.
- Did the window close? A `Window` kept after its dialog closed raises `StaleObjectError`.
  Fetch it again.
- Is the class namespaced? Write `ns::Class`, as `QMetaObject::className()` reports it.
- Is the `objectName` really an identifier? Names containing spaces or `/` need
  `[objectName='...']`, not `#`.
- Does a regex in the selector use a backslash? Older library versions dropped it (`\d`
  arrived as `d`); the doubled form, `[text~='^\\d+$']`, works on every version.
- Does the object exist yet? It may only be created when a menu or tab is opened. Do that first.
- Is it Qt Quick drawn inside a `QQuickWidget`? That scene is not reached in 0.1.x: it is drawn
  from a window that is never shown, so nothing in it can be found. The `QQuickWidget` itself
  can be, and its screenshot shows the scene.
- Take the selector from the live application (`liberaqt inspect`, or the `explorer` agent).
  Do not guess it.

**`AmbiguousSelectorError`**: several objects matched a strict locator. Type matching includes
subclasses, so `QPushButton` also matches `MyButton`. Narrow the selector: add an `objectName`,
use `Type!` for the exact class, scope it under a parent, or use `:has(...)`. Use `.nth()` only
when the order really means something. If the matches listed are all the same object, the agent
is from 0.1.0-dev.6 or older, which matched most Qt Quick Controls items several times over, and a
field once for every `QWidget` around it in `QWidget QLineEdit`: `liberaqt agents update`.

**`NotActionableError`**: found, but a user could not act on it. The message gives the reason:

| Reason | Fix |
|---|---|
| not visible | bring it on screen: open its tab, menu or dock first |
| outside the window ("in the dock 'Index', whose tab is not current") | `select_tab(text="Index")` on the dock's tab bar first |
| scrolled out of view | `scroll_into_view()`, or `wheel` on the view it is in |
| covered by a widget | close or move the widget that covers it. A `QCompleter` popup holds a mouse grab; press Escape first |
| blocked by a modal dialog, also "the menu bar cannot be clicked" | deal with that dialog first |
| disabled, also "the item at row 3 is disabled" | wait for it to become enabled: `expect(loc).to_be_enabled()` |
| "nothing can be dropped on the target" | what is wrong with the target of `drag_to` follows: the same reasons as above |
| read-only (`fill`) | a user could not type there either; the test is wrong |
| cannot take focus (`type`) | aim at the field, not at a label or status bar |

Use `mode="synthetic"` only when you have decided that a target a user cannot reach is still
acceptable to test, and say why in a comment.

**`StaleObjectError`**: the object was destroyed, usually a dialog that closed. Fetch the `Window`
or locator again rather than reusing the old one. For a row (`the item is no longer in the view`)
the view has no such row now: it was removed or filtered out, or it reads something else, and the
message says which one was asked for. "The window closed when 3 of the 10 characters had been typed"
is from `type()`: the text itself closed the window, or the application did, and the rest was not typed.
A screenshot or `keyboard.type()` through a closed dialog's `Window` raises it too. An older
agent answered those with the *active* window instead, its picture or its focused field, so if
a screenshot shows the wrong window or keys land in the wrong field after a dialog closed, run
`liberaqt agents update`.

**`UnsupportedOperationError`**: the loaded agent does not implement the command. This error is
not retried, so it arrives within milliseconds. Check `app.capabilities["commands"]` and
`app.supports("...")`. In 0.1.x that means mouse input and `highlight()` at QML items,
`evaluate()`, the recorder, and `app.screenshot()` while the application is in the background.
An agent from 0.1.0-dev.6 or older also refuses screenshots of a Quick window or item.

**"was sent, and the application did not answer"**: a `LiberaQtTimeoutError` with no cause to look for
in the locator. The application was busy for longer than the timeout, or hangs, so the action may
have been done and is not sent again. Raise the timeout (`--liberaqt-timeout`, or `timeout` in
`liberaqt.toml`) if it is only slow. A `drag_to` with an agent from 0.1.0.dev9 or older ends like
this on Windows: `liberaqt agents update`.

**`IdleTimeoutError`**: the action happened; the application was still busy when the wait for
idle afterwards ran out. Do not retry the action, which would perform it twice. If the
application is meant to stay busy (a click that opens a long-running tool), wrap the call in
`with lq.timeout(3):` and catch `IdleTimeoutError`; otherwise find out what is keeping it busy.
When it clearly does nothing, the agent may be one from 0.1.0-dev.8 or older. Those counted the time
other programs took as the application's own, so on a loaded machine, or in a container with little
CPU, it was never idle: `liberaqt agents update`. On a virtual machine that is fully loaded and
whose host is too, a wait can still take seconds: raise `default_timeout` there.

**"a menu did not appear after being clicked"**, now and then: another program came to the front
while the menu was open, and Qt closes every menu then. A newer agent clicks the path open again,
up to three times, so update one from 0.1.0-dev.8 or older. If it says that another program came to
the front several times in a row, close that program, or run the tests on a desktop of their own.
When it happens every time, the test has left a menu open with a click of its own, which an agent
from 0.1.0-dev.9 or older does not close.

**`ConnectionLostError`**: the application is gone. It crashed, or had already quit when the
test went on; the action that makes it quit does not raise this. `app.close()` returns its exit
code, and `app.logs` holds its last words. With an agent from 0.1.0-dev.8 or older, File > Quit
raises it too.

**`InvalidSelectorError`**: the selector does not parse. The message gives the offset and
puts a `^` under the problem. For a regular expression in it (`~=`), it says what is wrong with that.

### 3. The test does the wrong thing without failing

- **Two clicks act as a double click**, and open what the test only meant to select. An agent from
  0.1.0-dev.8 or older does that when they follow each other quickly: `liberaqt agents update`.
  `double_click()` is for when you mean one.
- **Clicks hit the wrong thing, too far to the left and too high.** An agent from 0.1.0-dev.9 or
  older clicks, scrolls and drags like that in an application that Qt scales, and reports success:
  `liberaqt agents update`. LiberaQT starts an application unscaled, so look for `QT_SCALE_FACTOR` or
  `QT_SCREEN_SCALE_FACTORS` in the environment, or for `QT_ENABLE_HIGHDPI_SCALING` set to 1.
- **`menu("A > B > C").trigger()` or `select_option()` does nothing.** An agent from 0.1.0-dev.9 or
  older lost the click in a submenu with Qt 6.8 and later, nearly always on X11. It also lost the one
  at an option that lies where the combo box was clicked: on Linux, and wherever the Fusion style is
  used, that is the first option while nothing is chosen. Both reported success, so assert the
  outcome, and run `liberaqt agents update`.
- **The click does nothing.** Is a popup holding the mouse grab? Is the window inactive? A native
  press activates the window first, a synthetic one does not. Was the target still animating?
  Waiting for idle does not cover animations in 0.1.x, so assert the end state with `expect`.
- **Typing goes nowhere.** Nothing has focus while the application is in the background. Click
  the field first, then assert on the field's text rather than on focus. An editor that a double click
  opened, in a cell for one, may have closed again: many do when another program comes to the front.
  Type into the editor's own locator, so that the test says so.
- **Typing at a QML item changes a field in another window.** An agent from 0.1.0-dev.6 or older
  sends keys aimed at Qt Quick to the widget window's focused field and reports success. Run
  `liberaqt agents update`, and assert on the field that should *not* change as well.
- **The test is flaky.** Look for a plain `assert` reading state once (use `expect`), a model
  filled by a worker thread (`row(..., timeout=)`), a missing `wait_for_window` for a dialog, or
  `.first` picking a different object depending on timing. A `sleep` is never the fix.
- **The test passes when it should not.** Check the assertion can fail: change the expected value
  and watch it go red. A negative assertion such as "this has gone" should use
  `expect(loc).to_have_count(0)` or `.not_.to_exist()`. With LiberaQT 0.1.0.dev9 or older, any other
  `not_` assertion also passes when the selector finds nothing: `pip install -U liberaqt`.

## Things that look like bugs and are not

| Observation | Why |
|---|---|
| a search from a window never finds the window itself | a window is not inside its own subtree |
| `ancestor("QDockWidget")` returns another class name | it matches subclasses too; compare `resolve()` handles |
| QML object counts change between runs | a Quick scene's object count depends on the window size |
| a child process outlives the test | cleanup only stops what the launcher started |
| `win.menu("View > Zoom In")` fails | menu paths match exactly, including case; `win.menu("View").entries()` lists what is there |
