# Known limitations in LiberaQT 0.1.x

Each item below was measured against LiberaQT 0.1.0.dev0 (agent revision 77c72cc, Qt 6.7.3), and
the Qt Quick items again after 0.1.0-dev.6, where each says so. Some
of them contradict the project's own documentation; where they do, this file is the measured
behaviour. Each item also says how to tell whether a newer version has fixed it. Check that
before you build a workaround into a suite.

## QML: you can find, type at and screenshot Quick items, but not click them

Locators reach `QQuickItem`s, QML-defined types (`Button_QMLTYPE_0`) and their properties, and
`win.kind == "quick"` identifies a Quick window. Measured on Qt's qmleasing and Qt's own Qt Quick
Controls example `quick/layouts` (Qt 6.7.3, 6.5.3 and 5.15):

| Call on a Quick item or Quick window | 0.1.x behaviour |
|---|---|
| `click`, `double_click`, `hover`, `wheel`, `drag_to`, `win.mouse.*` | `UnsupportedOperationError`, at once |
| `type`, `press`, `win.keyboard.*` | work, natively and synthetically. The item is given focus first, as a click would give it; keys sent through a Quick window's keyboard go to the item focused in it |
| `win.screenshot()` on a Quick window, `loc.screenshot()` of a Quick item | work. An item is the part of its window's picture it covers, so anything drawn over it is in the picture too |
| `geometry` | `()`, an empty tuple, not `(x, y, w, h)` |
| `highlight()` | `UnsupportedOperationError` |
| `loc.evaluate(...)`, `app.evaluate(...)` | `UnsupportedOperationError` (`quick.evaluate` is not registered) |
| selector attribute `[qmlId='...']` | matches nothing |
| reading properties: `loc.text`, `to_have_property(...)`, `loc.properties()` | works |

**With an agent from 0.1.0-dev.6 or older, typing at Qt Quick is wrong, not just missing.**
`type`, `press` and `win.keyboard.type` aimed at a Quick item or window report success and type
into the focused field of the application's *widget* window instead (measured: typing `9` at a
`QQuickText` turned qmleasing's spin box from 500 into 9500), and screenshots of Qt Quick raise
`UnsupportedOperationError: nothing to grab`. Such an agent also matches most items in a Qt Quick
Controls scene several times over, as the same object (four `TextField`s matched 16 times), so a
strict selector for one raises `AmbiguousSelectorError` listing that object again and again, and
`.count`, `.all()` and `:nth(i)` count the repeats; a descendant selector such as `QWidget
QLineEdit` repeats a field once for every `QWidget` around it, in a widget application too.
`liberaqt agents list` shows the agent's revision, and `liberaqt agents update` replaces it.

After synthetic keys, assert an item's `focus` property rather than `activeFocus`: Qt gives active
focus only inside the window that has focus, and synthetic input activates nothing. Native keys
bring the item's window to the front first, as a click would.

So a QML test can find items, assert their properties, type into them and take screenshots, but
cannot click. To drive a Quick item's logic, check what its meta-object exposes with
`loc.methods()` and call it with `loc.invoke(...)`.

**A Qt Quick scene inside a `QQuickWidget` cannot be reached at all.** The widget draws it from a
window that is never shown, so the window is not in `app.windows`, and the scene is not under the
widget: `win.locator("QQuickWidget QQuickItem")` finds nothing, and the widget's only children are
its `QQmlEngine` and `QQmlComponent`. The `QQuickWidget` itself is an ordinary widget, so it can
be found, its properties read, and `win.locator("QQuickWidget").screenshot()` returns a picture of
the scene. Measured on Qt's own `quickwidget` example, Qt 6.7.3. **Fixed yet?**
`win.locator("QQuickWidget QQuickItem").count` is above 0 in a window that holds one.

An agent built from a Qt without its `qtdeclarative` development files knows no Qt Quick at all, and
finds nothing inside a Quick window. The published ones all do. Check
`app.capabilities.get("quick")` before debugging any QML failure; it is also `False` in an
application that ships no Qt Quick, which has no QML to drive.

The number of objects in a Quick scene depends on the window size (a delegate grid creates more
items in a taller window), so never assert an exact count of QML objects.

**Fixed yet?** `app.supports("quick.evaluate")` returns True, or a `click()` on a Quick item no
longer raises.

## Some documented selector attributes do not exist

Apart from `text` and `objectName`, every attribute in `[key=...]` is looked up as a Qt property
(`QObject::property("key")`). `role`, `path` and `qmlId` are not Qt properties, so they match
nothing. Use real property names, which `loc.properties()` lists, such as `[accessibleName=...]`,
`[toolTip=...]`, `[placeholderText=...]` or `[windowTitle=...]`.

## Waiting for idle does not wait for animations

Every action waits for "idle", which in 0.1.x means only that the event loop has caught up.
Running `QPropertyAnimation`s, sliding panels and expanding trees are **not** detected, although
the documentation shipped with early 0.1.0 builds says they are. After an action that starts an animation, assert the
final state with `expect(...)` rather than reading geometry or acting on something that is still
moving.

## Screenshots of an application in the background

`app.screenshot()` grabs only the *active* window, and raises
`UnsupportedOperationError: nothing to grab` when the application is not the foreground one. That
is common when several applications are running, or after a click in another one.
`win.screenshot()` works regardless, so use it. The automatic failure screenshots in
`liberaqt-trace/` grab each window that way, so they are not affected.

**Fixed yet?** `app.screenshot()` returns an image while another application is in front.

## LiberaQT 0.1.0.dev9 or older gives some wrong answers

`pip show liberaqt` says which version the project has. Update both halves, with
`pip install -U liberaqt` and `liberaqt agents update`. Where a project has to stay on an older one,
these were measured with dev9:

- **An assertion with `not_` passes when nothing is found.** `expect(loc).not_.to_have_text("x")`
  is green for a misspelt selector, for one that matches twice, and after a crash. Assert
  `expect(loc).to_exist()` before it.
- **`expect(win)` has only `to_have_title` and `to_be_active`.** Everything else, `not_` included,
  raises `AttributeError`. A dialog that the application hides rather than destroys goes on existing,
  so `dlg.exists` stays `True` after it closed. Wait until its title has gone from the list instead:
  `wait_until(lambda: "Preferences" not in [w.title for w in app.windows], timeout=10)`.
- **Native input misses its target in an application that Qt scales**, and reports success. Clicks,
  wheel turns and drags land too far to the left and too high, on whatever is there. That takes
  `QT_SCALE_FACTOR` or `QT_SCREEN_SCALE_FACTORS` in the environment, or `QT_ENABLE_HIGHDPI_SCALING`
  set to 1. Leave them out: LiberaQT starts an application unscaled, whatever the screen is set to.
- **A click in a submenu can be lost with Qt 6.8 and later**, nearly always on X11, and so can the one
  at an option that lies where the combo box was clicked: on Linux, and wherever the Fusion style is
  used, that is the first option while nothing is chosen. `trigger()` and `select_option()` return as
  if it had been done, so assert the outcome.
- **Drag and drop stops the application on Windows**, until somebody moves the mouse, and on Linux
  drops where the real pointer is. Moving a slider or a splitter and selecting text work.
- **A menu path that goes on past an ordinary entry chooses that entry**: `"File > Quit > Now"`
  quits.
- **`menu(...).is_enabled` is read with the menu closed**, so it is what it was the last time the
  menu was open.
- **A box that shows the dash of a third state counts as checked**: `check()` stops there, and
  `to_be_checked()` passes.
- **An action can be done twice** when the application takes longer to answer than the timeout.
- **Reading a row opens its branch of a tree**, and looking for a file that is not there loads all
  of the disk in a file tree. In Qt's own file dialog `row(index=0)` is a disk, not the first file.
- `row(...).cell("Price")` with the column alone, `click_header()`, `to_be_partially_checked()`,
  `menu(...).is_checked` and `press("Ctrl+K, Ctrl+C")` are not there yet.

## Waiting gaps

- **Menus never retry.** When a path is wrong, the error message lists the entries that do exist.
  To look first, list them: `win.menu("View").entries()`, `row.context_menu_entries()`,
  `bar.tabs()`, `combo.options()`. Early 0.1.0 builds have none of these, and there the error
  message is the only enumeration.
- **Actionability names whatever covers the target, but does not click around it.** What is checked
  is the point that the click uses: the widget's centre, or a check box's tick box, or
  `click(position=...)`. Close or move the covering widget, or name a point of the target that shows.
  `mode="synthetic"` skips the check, but then the test no longer proves a user could do it.
- **`scroll_into_view()` only scrolls a `QScrollArea` ancestor.** If there is none, it silently
  does nothing. An action on a row or a cell scrolls its view by itself.

## A drag in synthetic mode may drag nothing

Some widgets ask Qt which mouse buttons are down before they begin a drag, and Qt knows only those of
native input. Measured on the widget box of Qt Designer: `drag_to(target, mode="synthetic")` returns
normally, and nothing was dragged. In native mode, the default, it works. Assert what the drop did.

**Fixed yet?** Try it in your application.

## Rows: keys go to the current one, and an older agent loses track of them

**Keys aimed at a row go to whichever row is current.** A view gives keys to its current row, so
`view.row(index=6).press("Down")` with row 0 current moves to row 1, without an error (measured on
Qt Assistant's index). Click the row first. **Fixed yet?** `press("Down")` at a row that is not the
current one selects the row below *that* row.

**With an agent from 0.1.0-dev.8 or older, a row is only its position.** After a filter or a sort,
a row located by its text is whichever row has taken its place, and once that position is past the
end of the list it is the view itself. Nothing raises. Measured on Qt Assistant: a click on the
row "QTabBar" selected `QTabBar::RoundedWest`; with the row filtered away, `.exists` was still
True and the click selected a row in the middle of the list; `row.screenshot()` was a picture of
the whole list, and `row.click(position=...)` counted from the list's corner. There, locate the
row again before every use, and check that a row is gone with `to_records()`. Such an agent also
takes a row just below the edge of a tree for one that shows: a click on it is refused, and
`select_item()` clicks outside the tree and reports success. `liberaqt agents list` shows the
agent's revision, and `liberaqt agents update` replaces it.

## Linux: what is left

LiberaQT works on Linux as on Windows; the docs' [Linux page](https://sargis2000.github.io/LiberaQt/guide/linux/)
says how to run on a server and what was tried. What does not work, or takes a step more:

- **No agent is published for Qt 6.0 to 6.4**, which Ubuntu 22.04, Ubuntu 24.04 and Debian 12
  package. Applications that use that Qt need an agent built there. **Fixed yet?** `liberaqt agents
  install "<exe>"` finds one.
- **A program written purely in QML may lack QtWidgets**, which the agent needs. The launch error
  names the library.
- **No agent is published for Alpine or for ARM.** One built there works. Alpine was tried; ARM only
  in an emulator.
- **Flatpak and Snap were not tried.**

**An agent from 0.1.0-dev.8 or older is much more particular.** It does not load on Ubuntu 20.04 or
Debian 10, nor into most applications that use the distribution's own Qt, nor into one shipped
without QtNetwork or Qt Quick, and mostly nothing says why. With one from 0.1.0-dev.9 or older, menus
and combo boxes may not open on Wayland itself, and a submenu ends the application from Qt 6.9 on.
That needs `QT_QPA_PLATFORM=wayland`, since a launch chooses X11 by itself. `liberaqt agents update`
replaces such an agent; update the package too.

## The recorder does not work yet

`liberaqt record` fails immediately with `UnsupportedOperationError`, because the agent does not
register `record.start`. Write tests by hand, using `liberaqt inspect` or the `explorer` agent for
selectors.

**Fixed yet?** `app.supports("record.start")`.
