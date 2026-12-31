---
name: qml-support
description: The measured state of LiberaQT's Qt Quick / QML support - what works (locators, object.tree, Window.kind, rootless searches across both trees, keys delivered to a Quick item or window, screenshots of a Quick window or item), what does not (mouse input, highlight and geometry at Qt Quick, a scene inside a QQuickWidget), why Qt Quick Controls items used to be matched several times each and how every walk now avoids it, why the old "QML is deferred" impression was really three bugs, how a key reaches a Quick item and why Quick focus is not widget focus, the build-time Quick switch (LIBERAQT_HAVE_QUICK), where to start on the Quick mouse, and how to test against qmleasing and Qt's Layouts example without flaky counts. Use whenever work or a question touches QML, Qt Quick, Qt Quick Controls, QQuickItem, QQuickWindow, quick_backend.cpp, the quick.* commands, qmleasing, tests/e2e/qt/test_qml_live.py or test_qml_controls_live.py - including "why does click raise unsupported on this QML button", "why is my QML selector ambiguous", "does LiberaQT support QML" and any plan to make Quick mouse input work.
---

# Qt Quick support, as measured

Everything here is measured on Qt 6.7.3 and 6.5.3 (MinGW) and 5.15.0 (MSVC, x86), and its suites
also pass on Linux with Qt 5.15 and 6.5 to 6.13, against two targets. `qmleasing` is a real Qt tool
that puts a QWidget shell and a live Quick window in one process, pinned by
`tests/e2e/qt/test_qml_live.py`. Its scene has no text input and no Qt Quick Controls, so Controls
are measured on Qt's own `quick/layouts` example under Qt's `qml` runtime,
pinned by `test_qml_controls_live.py`; Qt 5.15's copy of that example uses Qt Quick Controls 1, a
different implementation of the same controls. QML support has moved faster than its
documentation more than once, so re-measure before relying on any line of this after a change.

## First: does this agent have Quick at all?

`agent/CMakeLists.txt` compiles `quick_backend.cpp` only when `find_package(Qt Quick Qml)`
succeeds. Without it `LIBERAQT_HAVE_QUICK` is undefined, the Quick splice compiles out, and every
QML failure looks like a bug in code that was never built. `app.capabilities["quick"]` says it, so
check that before debugging anything else.

Every published agent has Quick, the Qt 5.15 ones too, as a kit with `qtdeclarative` always gives
two plugins. The second, `liberaqt_widgets`, is the same code without Quick, for an application that
ships no Qt Quick and so cannot load the first (`agent-loading`). It answers `quick: false`, which is
no fault: such a process has no Quick scene either. The one way to be wrong is a kit without
`qtdeclarative` (a distribution's, before `qt6-declarative-dev` is installed): its only agent then
loads into a QML program too. It refuses a key aimed at a `QQuickItem` with `unsupported`, naming
the build, and can grab no Quick window; a key aimed at a Quick *window* still goes to it as to any
`QWindow`. That is read from the code: no agent without Quick has been driven at a Quick scene.

## Discovery works

- Locators reach Quick objects: `QQuickRectangle`, `QQuickText` and QML-defined types such as
  `Button_QMLTYPE_0` resolve, and their properties read back.
- `object.tree` reaches them too, and so does `liberaqt inspect`.
- `Window.kind` reports `"quick"` for a `QQuickWindow` and `"widget"` for a QWidget window.
- Rootless searches find objects across both trees.

Both the engine and the tree walk step from a `QQuickWindow` into its `contentItem` through one
function, `SelectorEngine::visualChildren`. Any new walk must go through it rather than around it,
because every discovery bug below was a walk that did not.

### Why it used to look unsupported

The long-standing "QML is deferred" impression was three separate bugs, not a missing feature.
Each is the kind of thing a new walk or query can reintroduce:

1. `dumpTree` had its own child walk that never stepped into `contentItem`, *and* dropped anything
   that was neither `QWidget` nor `QWindow` (a `QQuickItem` is neither). The tree reported one
   bare node where the engine found forty objects, so `liberaqt inspect` printed "no objects
   found" for a window full of them.
2. `Window.kind` answered `"widget"` for every window in existence, because only `window.list`
   ever sent `window_type`, and `kind` reads `object.info`.
3. `rootObjects()` enumerated only top-level *windows*, so a rootless search found zero widgets in
   an application full of them.

Fixing the third left a rule worth keeping: `topLevelWidgets()` means "is a window", not "has no
owner". A dialog, a menu and a popup are all windows *and* QObject children of the widget that
owns them, so they are skipped as roots. Otherwise their subtrees are walked twice and every
widget inside is reported two times over.

## Every walk keeps a set of what it has seen

`visualChildren` returns an object's QObject children *and* its visual children
(`QuickBackend::appendVisualChildren`), so an item whose visual parent is not its QObject parent is
a child of both. Qt Quick Controls does that everywhere: a child declared on a control is drawn
inside the control's `contentItem`, and an `ApplicationWindow`'s inside its own. So an object is
reached once along each path, and `SelectorEngine::find` and `dumpTree` each keep a `QSet` of what
they have seen, placing an object where the walk first reaches it. Do the same in any new walk.

Before that, on the layouts example (6.7.3), `TextField` matched 16 times for 4 fields,
`QQuickItem` 268 times for 78 items and `*` 416 times for 122, and `object.tree` listed 417 nodes
for 123 objects; on 5.15's Controls 1 each field was matched 10 times. Each repeat carried the same
handle, so a strict selector for one field raised `AmbiguousSelectorError` listing four identical
matches, `:nth(1)` named the same field as `:nth(0)`, near misses repeated the closest one, and
`liberaqt inspect` on 5.15 reported "3598 objects: 1 uniquely addressable" (358 and 34 since).
qmleasing's plain items are each found once, which is why its suite never saw it.

The same set closed a second path to a repeat that has nothing to do with Quick: a descendant step
is searched beneath every scope the step before it matched, so an object inside nested scopes was
collected once from each. `QWidget QLineEdit` found Assistant's 5 fields 10 times, and the rootless
`QQuickItem TextField` 72 times for 4.

Skipping a QObject child whose `parentItem()` is elsewhere would have fixed the Quick half too, but
not the nested-scope half, and it would drop an item from a search rooted at its QObject parent
whenever its visual parent is outside that tree, as a `Popup`'s contents are (reasoned, not
measured). **A tree dump places an object where the whole tree places it**: past a
depth limit the walk carries on without reporting, so `tree(depth=3)` is the top of `tree()`.

## Keys work

**How a key reaches a Quick item** (`QuickBackend::prepareKeys` and `sendKey`, called from
`keyTarget()` in `agent/src/input_synth.cpp`):

- The item is given focus first, as a click would (`forceActiveFocus(Qt::MouseFocusReason)`).
- Native keys activate the item's window (not past a modal window it is not part of, as for
  widgets) and are posted to the `QQuickWindow`, which hands them to its active focus item.
- Synthetic keys are sent to the item and, while nobody accepts them, to each parent item in turn,
  which is what `QQuickWindow` itself does. Nothing is activated.
- Aimed at a Quick *window* (`Window.keyboard` on it), native keys go to the window; synthetic ones
  go to its active focus item, or to where its focus chain ends.
- With no window named, keys go to the open popup, the modal dialog, `QApplication::activeWindow()`,
  and then `QGuiApplication::focusWindow()` when no widget stands behind it. When no window is
  active and exactly one is on screen, that one, Quick windows included.
- A scene drawn inside a `QQuickWidget` renders into a `QQuickWindow` that is never on screen
  (`QQuickRenderControl::renderWindowFor`), and its input arrives through the widget, so keys
  aimed into one are refused with `unsupported` (measured, [below](#a-scene-inside-a-qquickwidget-is-not-reached)).

**Quick focus is not widget focus.** Qt grants *active* focus only inside the window that has focus
(`QGuiApplication::focusWindow()`). In a window behind another, `forceActiveFocus` sets the focus
chain (each scope's `scopedFocusItem`) and no more: `hasActiveFocus()` stays false until the
window is activated, and activation follows the chain down to the item. So "did it take focus?" is
"has active focus, or is where the chain ends" (`focusChainEnd`). The first build checked
`hasActiveFocus()` alone and refused every synthetic key in an inactive window. For the same
reason a test reads the item's `focus` after synthetic input and `activeFocus` only after native
input. An item that will not take focus, so that Qt hands it to the enclosing scope, is refused
with `not_actionable`, as F11 refuses a non-focusable widget; no target here has produced one yet.

**A selection does not outlive the focus with Qt 5.** `press("Ctrl+A")` followed by `press("Delete")`
left the text once in nine whole runs, side by side with others: a program that started in between
had taken the focus, and Qt 5.15's text input drops its selection then (6.7's keeps it, and so does a
`QLineEdit`). `press("Ctrl+A, Delete")` sends both keys in one command.

**The bug this replaced.** Anything named that was not a widget fell back to the widget shell's
focus widget. Measured on qmleasing (6.7.3 MinGW and 5.15.0 MSVC x86): `type("9")` at its
`QQuickText` turned the shell's `QSpinBox` from 500 into 9500, `Window.keyboard` on the Quick
window did the same, and with the Quick window in front an unnamed keyboard typed into the shell,
because `QApplication` knows only widget windows. Every call reported success. To see a leak like
that, watch the spin box's *text*: a "9" typed over the selected "500" is below its minimum of 50,
so the value stayed 500 while the box read "9", and a synthetic Up afterwards put the text back
too. That is why the tests check after every action.

Measured on `quick/layouts`, native and synthetic: typing, Backspace, `<Ctrl+A>xyz`, a held Shift,
`<Return>` in a `TextArea`, and `Window.keyboard` reaching the field last focused.

## Screenshots work

- A Quick window is rendered and read back with `QQuickWindow::grabWindow()`, which blocks until
  the render loop has done so without turning the event loop. The picture is in device pixels.
- An item is the part of its window's picture it covers: `mapRectToScene` of its rectangle, scaled
  by the ratio between the picture's width and the window's logical width, measured from the
  picture rather than assumed. Whatever is drawn over the item is in it, as on the screen. An item
  that is invisible, in no window, or covering no part of its window is refused.
- `app.screenshot()` grabs `QApplication::activeWindow()`, else `QGuiApplication::focusWindow()`.
  With the Quick window in front it used to say that no window was active.
- The pytest plugin's failure diagnostics, which grab every window by its handle, now save the
  Quick window too instead of warning `liberaqt: no screenshot of window N`.
- **Qt 5 offscreen has no OpenGL without an X display**, and Qt Quick then ends the application
  ("Failed to create OpenGL context") as its window is shown. So `_choose_platform()` in
  `launcher.py` sets `QT_QUICK_BACKEND=software` there. `grabWindow()` answers nothing for what that
  backend has drawn, so the agent takes the picture from the offscreen screen, which holds each
  window's own. Qt 6 draws in software by itself and needed neither.

Before this, a screenshot of a Quick item returned the shell's picture byte for byte: anything that
was neither a widget nor a window fell through to `QApplication::activeWindow()`. It was then
refused, and is grabbed now.

## The mouse does not work

| At a `QQuickItem` or a `QQuickWindow` | Result |
|---|---|
| `click`, `hover`, `wheel`, `drag_to`, `Window.mouse.*`, also with `mode="synthetic"` | raise `unsupported` at once, "... is Qt Quick, and mouse input at Qt Quick is not supported yet" (not retried, so no timeout wrapper) |
| `highlight()` | raises `unsupported` |
| `geometry` | `()` |

### Where to start on the Quick mouse

The click is refused first in `targetWidget()` (`agent/src/input_synth.cpp`), which casts the
target to `QWidget*` and throws `unsupported` before the input mode is even read. Behind that
gate everything on the mouse path is widget-only: `Target`/`locate`, `requireWindow`,
`enterWindow`, and the click-point helper in `agent/src/widget_backend.cpp`
(`TODO(m2): QQuickItem -> mapToScene(boundingRect().center())`). `ensureActive` already takes a
null widget and checks modality between windows, as the keyboard needed. The `compat::post*` input
functions already take a `QWindow*`, and a `QQuickWindow` is one, so no protocol or `compat.h`
change is needed to post the events. `QuickBackend::describe` computes geometry but nothing calls
it, which is why `geometry` is `()`; note it uses scene coordinates where widgets report
parent-relative ones.

Qt Quick hit-tests differently from widgets: an item that accepts no buttons does not block a
click, Qt 6 pointer handlers (`TapHandler`) are invisible to an item-only hit test, and Quick does
not clip hit-testing to the window. So copying the widget "obscured" check would refuse clicks a
user can make, and an off-window check is needed that widgets get for free.

Whatever the mouse path becomes, it must never fall back to another window, as the keyboard did
for years. Until delivery works the refusal is the honest answer, and
`test_mouse_input_at_qt_quick_is_refused_rather_than_sent_elsewhere` pins it.

The four `quick.*` commands are unregistered. `add-agent-command` has how far each is from done
(`quick.evaluate` is one `registerCommand` line away).

## A scene inside a `QQuickWidget` is not reached

Measured on Qt's own `quickwidget` example (Qt 6.7.3 MinGW), built in a scratch directory because
no tool Qt installs uses one:

- The scene is not under the widget. A `QQuickWidget`'s QObject children are its `QQmlEngine` and
  `QQmlComponent`; its items belong to a `QQuickWidgetOffscreenWindow`, a `QQuickWindow` that is
  never shown. So `QQuickWidget QQuickItem` matches nothing, and the window is not in
  `app.windows`, which lists visible windows only.
- That window is a top-level `QWindow`, so `rootObjects()` includes it and a rootless search
  inside the agent finds its items (`QQuickText`, once). The client has no public rootless search,
  so for a user the scene cannot be reached at all.
- Aimed at an item there, keys and screenshots are refused with `unsupported`, naming the
  `QQuickWidget`; the mouse is refused as at any Quick item. A screenshot of the `QQuickWidget`
  itself works (a 300x300 PNG), since it is a widget. The screenshot refusal used to read
  "rendered no image; is it shown?".
- **Never call `winId()` to ask a question about a window.** `rootObjects()` used to skip a
  widget's backing window with `QWidget::find(window->winId())`, and `winId()` creates a native
  window for a `QWindow` that has none: every rootless search gave the offscreen window a hidden
  `Qt673QWindowOwnDCIcon` window (the process owned 4 native top-level windows before, 5 after).
  It compares pointers with each top-level widget's `windowHandle()` now, and stays at 4. The
  agent's other `winId()` calls are made only once `handle()` is set or the window is visible.
  No suite target has a hidden window without a handle, so nothing in `tests/e2e` pins this.

Where to start on reaching the scene (reasoned, not measured): the agent must not link
QtQuickWidgets, or it would no longer load into an application that lacks it. Without that,
`QQuickRenderControl::renderWindowFor(window, &offset)` names the widget window an offscreen
scene is drawn into and where in it, which is enough to find the `QQuickWidget` under that point.

## Testing against qmleasing and the layouts example

- Follow the `easing` fixture in `tests/e2e/qt/test_qml_live.py`: it launches qmleasing through
  `qt_tool`, and skips when the tool is absent or does not open both its windows.
- For Controls, follow the `layouts` fixture in `test_qml_controls_live.py`: `qt_tool("qml")` runs
  the file `qt_example` finds through the same installation's `qmake -query QT_INSTALL_EXAMPLES`,
  so `--liberaqt-qt-bin` selects the runtime and the example together. It skips when the examples
  are not installed.
- **Never assert an exact object count.** qmleasing renders a grid of curve previews whose number
  tracks the window size: 155 objects at 669 px tall, 355 at 720 px. Assert relationships instead
  ("the tree and the engine hold the same objects", "no handle twice", "more than one").
- **Bring a window to the front with a native keystroke, not `Window.activate()`.** `activate()`
  asks the window manager, which may refuse an application that is not in front; it once timed out
  after 5 s and once left both of qmleasing's windows reporting active at once. A native Shift
  through the window's keyboard is activated inside Qt and types nothing (`_bring_to_front`).
- `--liberaqt-qt-bin` selects the Qt, as for every Qt suite. Against an agent built without
  `qtdeclarative`, the Quick tests fail for the build reason above, not because of your change.

## After changing QML behaviour

Update every description of the old state: the QML summary in CLAUDE.md's project state, this
skill, `docs/troubleshooting.md`, the open-defect list in `.claude/agents/qt-automation-tester.md`,
and `plugins/liberaqt/skills/write-tests/references/limitations.md`, then bump the plugin version.
`fix-finding` step 7 has the full list.
