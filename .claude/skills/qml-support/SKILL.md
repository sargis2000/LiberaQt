---
name: qml-support
description: The measured state of LiberaQT's Qt Quick / QML support - what works (locators, object.tree, Window.kind, rootless searches across both trees, keys delivered to a Quick item or window, screenshots of a Quick window or item), what does not (mouse input, highlight and geometry at Qt Quick, a scene inside a QQuickWidget, and Qt Quick Controls items matched several times each), why the old "QML is deferred" impression was really three bugs, how a key reaches a Quick item and why Quick focus is not widget focus, the build-time Quick switch (LIBERAQT_HAVE_QUICK), where to start on the Quick mouse, and how to test against qmleasing without flaky counts. Use whenever work or a question touches QML, Qt Quick, QQuickItem, QQuickWindow, quick_backend.cpp, the quick.* commands, qmleasing or tests/e2e/qt/test_qml_live.py - including "why does click raise unsupported on this QML button", "why is my QML selector ambiguous", "does LiberaQT support QML" and any plan to make Quick mouse input work.
---

# Qt Quick support, as measured

Everything here is measured against `qmleasing`, a real Qt tool that puts a QWidget shell and a
live Quick window in one process, on Qt 6.7.3 and 6.5.3 (MinGW) and 5.15.0 (MSVC, x86), and is
pinned by `tests/e2e/qt/test_qml_live.py`. qmleasing's scene has no text input and no Qt Quick
Controls, so typing into real fields and the Controls behaviour below were measured on Qt's own
`quick/layouts` example under the `qml` tool (Qt 6.7.3), which is not in the suite. QML support has
moved faster than its documentation more than once, so re-measure before relying on any line of
this after a change.

## First: does this agent have Quick at all?

`agent/CMakeLists.txt` compiles `quick_backend.cpp` only when `find_package(Qt Quick Qml)`
succeeds. Without it `LIBERAQT_HAVE_QUICK` is undefined, the Quick splice compiles out, and every
QML failure looks like a bug in code that was never built. CI's Qt 5.15 legs install no
`qtdeclarative`, so those agents have no Quick support at all. An agent built without Quick also
registers fewer commands, so check `app.capabilities["commands"]` before debugging anything else.
Such an agent refuses a key aimed at a `QQuickItem` with `unsupported`, naming the build, and can
grab no Quick window; a key aimed at a Quick *window* still goes to it as to any `QWindow`. That is
read from the code: no agent without Quick has been driven at a Quick scene.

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

## Qt Quick Controls items are matched several times over

Open, and the one discovery defect left. On Qt's `quick/layouts` example (6.7.3) the engine
matched `TextField` 16 times for 4 fields, `TextArea` 6 times for 2 (one 4 times, one twice),
`QQuickItem` 268 times for 78 distinct items, and `*` 416 times for 122; `object.tree` reported 269
nodes for 79. Each repeat carries the same handle, so a strict selector raises
`AmbiguousSelectorError` ("matched 4 objects") listing four identical matches, `.first` works, and
`.count` and `.all()` count each item more than once. qmleasing's plain items are each found once,
which is why the suite never saw it.

The mechanism is in `visualChildren`: it returns an object's QObject children *and* its visual
children (`QuickBackend::appendVisualChildren`), de-duplicated per parent only. Controls parents an
item visually somewhere other than its QObject parent (a control's `contentItem`, a layout), so the
item is reached once along each path, and two such levels make four. The likely fix is there: skip
a QObject child whose `parentItem()` is set and is not the object being walked, since it is reached
through that parent anyway. Check first that nothing is then lost (an item whose visual parent is
outside every walked tree), and pin it on a Controls scene, which the suite does not have yet.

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
  aimed into one are refused with `unsupported`. Not measured: no target here uses one.

**Quick focus is not widget focus.** Qt grants *active* focus only inside the window that has focus
(`QGuiApplication::focusWindow()`). In a window behind another, `forceActiveFocus` sets the focus
chain (each scope's `scopedFocusItem`) and no more: `hasActiveFocus()` stays false until the
window is activated, and activation follows the chain down to the item. So "did it take focus?" is
"has active focus, or is where the chain ends" (`focusChainEnd`). The first build checked
`hasActiveFocus()` alone and refused every synthetic key in an inactive window. For the same
reason a test reads the item's `focus` after synthetic input and `activeFocus` only after native
input. An item that will not take focus, so that Qt hands it to the enclosing scope, is refused
with `not_actionable`, as F11 refuses a non-focusable widget; no target here has produced one yet.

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

## Testing against qmleasing

- Follow the `easing` fixture in `tests/e2e/qt/test_qml_live.py`: it launches qmleasing through
  `qt_tool`, and skips when the tool is absent or does not open both its windows.
- **Never assert an exact object count.** qmleasing renders a grid of curve previews whose number
  tracks the window size: 155 objects at 669 px tall, 355 at 720 px. Assert relationships instead
  ("the tree finds at least what the engine finds", "more than one").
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
