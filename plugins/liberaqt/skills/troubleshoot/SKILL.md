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

Before either, make sure that the client and the agent belong together. Upgrading the package does
not change the installed agents, and an old one can fail in ways that nothing here explains. A
launch warns of an agent that came with another release ("They are only tested together"), and
`liberaqt doctor` marks it with `[from ...]`. This updates both:

```bash
pip install -U liberaqt
liberaqt agents update
```

A project that pins an old version may keep it for a reason, so ask before you move the pin.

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
   plugin; an application as shipped often lacks it.
4. **A bundled `qt.conf`** can redirect plugin paths away from the agent.
5. **Make Qt explain itself.** With `QT_DEBUG_PLUGINS=1` set, Qt lists every plugin it considers
   and why it refuses one. This is the most useful diagnostic there is. Pass it with
   `lq.launch(exe, env={"QT_DEBUG_PLUGINS": "1"})`. The `LaunchError` then carries the
   application's last 40 output lines in `exc.data["log"]`. That output is long, so for the full
   trace run the application by hand with the variable set.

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
  Quick window that means an agent built without Qt Quick.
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
- Does a regex in the selector use a backslash? Write the selector as a raw string,
  `r"QLabel[text~='^\d+$']"`, or Python takes the backslash first.
- Does the object exist yet? It may only be created when a menu or tab is opened. Do that first.
- Is it Qt Quick drawn inside a `QQuickWidget`? That scene is not reached in 0.1.x: it is drawn
  from a window that is never shown, so nothing in it can be found. The `QQuickWidget` itself
  can be, and its screenshot shows the scene.
- Take the selector from the live application (`liberaqt inspect`, or the `explorer` agent).
  Do not guess it.

**`AmbiguousSelectorError`**: several objects matched a strict locator. Type matching includes
subclasses, so `QPushButton` also matches `MyButton`. Narrow the selector: add an `objectName`,
use `Type!` for the exact class, scope it under a parent, or use `:has(...)`. Use `.nth()` only
when the order really means something. Rows, tabs, options and menu entries that read the same raise
it too, and the message lists them: `view.item(text)` takes the exact text where `row(has_text=...)`
takes a part of it, `index=` chooses a tab or an option by its place, and `"notes.txt [2]"` a menu
entry.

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
| "a view gives keys to its current row, which is not this one" | click the row first, then press the key |
| read-only, or "its validator refuses it" (`fill`) | a user could not enter that either; the test is wrong |
| cannot take focus (`type`) | aim at the field, not at a label or status bar |
| the point is outside | `position=` is counted from the top left corner of the object, `mouse.click(x, y)` from the window's |

Use `mode="synthetic"` only when you have decided that a target a user cannot reach is still
acceptable to test, and say why in a comment.

**`StaleObjectError`**: the object was destroyed, usually a dialog that closed. Fetch the `Window`
or locator again rather than reusing the old one. An element of `.all()` raises it too, once its
object or its row (`the item is no longer in the view`) is gone.
"The window closed when 3 of the 10 characters had been typed" is from `type()`: a key in the text,
such as a `<Return>`, closed the window, or the application did, and the rest was not typed.
A screenshot or `keyboard.type()` through a closed dialog's `Window` raises it too.

**`UnsupportedOperationError`**: the loaded agent does not implement the command, or the object has
no such property, method or signal, and then the message lists close ones. This error is
not retried, so it arrives within milliseconds. For a command, check `app.capabilities["commands"]`
and `app.supports("...")`. In 0.1.x that means mouse input and `highlight()` at QML items, and
`app.screenshot()` while the application is in the background.

**`InvalidArgumentError`**: the call itself is wrong, whatever the application does: a misspelt
button, modifier, key or event. For a text with a `<b>` in it that is to be typed as it stands,
`type(text, chords=False)`. A `TypeError` is about the call as well: an option given by its position
instead of its name, or a locator used as a condition, where `loc.exists` is meant.

**"was sent, and the application did not answer"**: a `LiberaQtTimeoutError` with no cause to look for
in the locator. The application was busy for longer than the timeout, or hangs, so the action may
have been done and is not sent again. Raise the timeout (`--liberaqt-timeout`, or `timeout` in
`liberaqt.toml`) if it is only slow.

**`IdleTimeoutError`**: the action happened; the application was still busy when the wait for
idle afterwards ran out. Do not retry the action, which would perform it twice. If the
application is meant to stay busy (a click that opens a long-running tool), wrap the call in
`with lq.timeout(3):` and catch `IdleTimeoutError`; otherwise find out what is keeping it busy.
On a virtual machine that is fully loaded and whose host is too, a wait can take seconds although
the application does nothing: raise `default_timeout` there.

**"a menu did not appear after being clicked"**, now and then: another program came to the front
while the menu was open, and Qt closes every menu then. The path is clicked open again, up to three
times. If it says that another program came to the front several times in a row, close that program,
or run the tests on a desktop of their own.

**`ConnectionLostError`**: the application is gone. It crashed, or had already quit when the
test went on; the action that makes it quit does not raise this. `app.close()` returns its exit
code, and `app.logs` holds its last words.

**`InvalidSelectorError`**: the selector does not parse. The message gives the offset and
puts a `^` under the problem. For a regular expression in it (`~=`), it says what is wrong with that.

### 3. The test does the wrong thing without failing

- **The click does nothing.** Is a popup holding the mouse grab? Is the window inactive? A native
  press activates the window first, a synthetic one does not. Was the target still animating?
  Waiting for idle does not cover animations in 0.1.x, so assert the end state with `expect`.
- **Typing goes nowhere.** `win.keyboard` types into whatever has the focus in that window. Type into
  the field's own locator, which is given the focus first, and assert on the field's text rather than
  on focus. An editor that a double click opened, in a cell for one, may have closed again: many do
  when another program comes to the front. Through the editor's own locator, the test says so.
- **The test is flaky.** Look for a plain `assert` reading state once (use `expect`), a model
  filled by a worker thread (`expect(row, timeout=30).to_exist()`), a missing `wait_for_window` for a
  dialog, a `wait_for_signal` for something that the click before it did at once, or `.first` picking
  a different object depending on timing. A `sleep` is never the fix.
- **The test passes when it should not.** Check the assertion can fail: change the expected value
  and watch it go red. A negative assertion such as "this has gone" should use
  `expect(loc).to_have_count(0)` or `.not_.to_exist()`. Any other `not_` assertion needs the object
  to be there.

## Things that look like bugs and are not

| Observation | Why |
|---|---|
| a search from a window never finds the window itself | a window is not inside its own subtree |
| `ancestor("QDockWidget")` returns another class name | it matches subclasses too; compare `resolve()` handles |
| QML object counts change between runs | a Quick scene's object count depends on the window size |
| a child process outlives the test | cleanup only stops what the launcher started |
| `win.menu("View > Zoom In")` fails | menu paths match exactly, including case; `win.menu("View").entries()` lists what is there |
