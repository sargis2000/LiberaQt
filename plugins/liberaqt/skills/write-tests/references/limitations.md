# Known limitations in LiberaQT 0.1.x

What the library cannot do yet, or does in a way that surprises. Each item was measured in a running
application, and says how to tell whether a newer version has fixed it. Check that before you build a
workaround into a suite.

These hold when the client and the agent come from the same release. An agent that was left behind by
an upgrade can be wrong in more ways: `liberaqt doctor` marks it, and `liberaqt agents update`
replaces it.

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
| an item's QML `id` | no part of a selector, and not to be read. Give the item an `objectName` |
| reading properties: `loc.text`, `to_have_property(...)`, `loc.properties()` | works |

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

**Fixed yet?** A `click()` on a Quick item no longer raises.

## A misspelt attribute matches nothing, without an error

Apart from `text` and `objectName`, every attribute in `[key=...]` is looked up as a Qt property
(`QObject::property("key")`), and one that does not exist matches nothing. `role`, `id` and `index`
are no Qt properties. Use the names that `loc.properties()` lists, such as `[accessibleName=...]`,
`[toolTip=...]`, `[placeholderText=...]` or `[windowTitle=...]`.

## Waiting for idle does not wait for animations

Every action waits for "idle", which in 0.1.x means only that the event loop has caught up.
Running `QPropertyAnimation`s, sliding panels and expanding trees are **not** detected. After an
action that starts an animation, assert the final state with `expect(...)` rather than reading
geometry or acting on something that is still moving.

## Screenshots of an application in the background

`app.screenshot()` grabs only the *active* window, and raises
`UnsupportedOperationError: nothing to grab` when the application is not the foreground one. That
is common when several applications are running, or after a click in another one.
`win.screenshot()` works regardless, so use it. The automatic failure screenshots in
`liberaqt-trace/` grab each window that way, so they are not affected.

**Fixed yet?** `app.screenshot()` returns an image while another application is in front.

## Waiting gaps

- **Menus never retry.** When a path is wrong, the error message lists the entries that do exist.
  To look first, list them: `win.menu("View").entries()`, `row.context_menu_entries()`,
  `bar.tabs()`, `combo.options()`.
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

## Nothing records a test

There is no recorder: tests are written by hand, or by Claude. Take selectors from
`liberaqt inspect` or the `explorer` agent.

**Fixed yet?** `liberaqt --help` lists `record`.
