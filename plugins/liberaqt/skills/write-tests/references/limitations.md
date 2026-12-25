# Known limitations in LiberaQT 0.1.x

Each item below was measured against LiberaQT 0.1.0.dev0 (agent revision 77c72cc, Qt 6.7.3), and
the Qt Quick items again after 0.1.0-dev.6, where each says so. Some
of them contradict the project's own documentation; where they do, this file is the measured
behaviour. Each item also says how to tell whether a newer version has fixed it. Check that
before you build a workaround into a suite.

## QML: you can find, type at and screenshot Quick items, but not click them

Locators reach `QQuickItem`s, QML-defined types (`Button_QMLTYPE_0`) and their properties, and
`win.kind == "quick"` identifies a Quick window. Measured on Qt's qmleasing (Qt 6.7.3, 6.5.3 and
5.15) and Qt's own `quick/layouts` example (Qt 6.7.3):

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
`UnsupportedOperationError: nothing to grab`. `liberaqt agents list` shows the agent's revision,
and `liberaqt agents update` replaces it.

After synthetic keys, assert an item's `focus` property rather than `activeFocus`: Qt gives active
focus only inside the window that has focus, and synthetic input activates nothing. Native keys
bring the item's window to the front first, as a click would.

So a QML test can find items, assert their properties, type into them and take screenshots, but
cannot click. To drive a Quick item's logic, check what its meta-object exposes with
`loc.methods()` and call it with `loc.invoke(...)`.

The agent may also have been built without Qt Quick at all. In that case nothing inside a Quick
window can be found. Check `app.capabilities.get("quick")` before debugging any QML failure.

The number of objects in a Quick scene depends on the window size (a delegate grid creates more
items in a taller window), so never assert an exact count of QML objects.

**Fixed yet?** `app.supports("quick.evaluate")` returns True, or a `click()` on a Quick item no
longer raises.

## A Qt Quick Controls item is matched several times

In a scene built from Qt Quick Controls, most items are found several times over, each time as
the same object. Measured on Qt's `quick/layouts` example (Qt 6.7.3): four `TextField`s were
matched 16 times. So a strict selector for one of them raises `AmbiguousSelectorError`, listing
"matches" that are all the same field, and `.count` and `.all()` count the repeats (the first two
elements of `.all()` were the same field). Plain Qt Quick items, as in qmleasing, are found once
each.

Tell the items apart by a property, and take `.first`, which is the right object:

```python
name = win.locator("TextField[placeholderText='Name']").first
name.type("Ada")
```

Do not assert a count of Qt Quick Controls items, and do not pick one by position.

**Fixed yet?** `win.locator("TextField").count` equals the number of text fields on screen.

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

## Windows have their own, smaller set of assertions

`expect(win)` returns a different assertion object from `expect(loc)`. It has only
`to_have_title` and `to_be_active`, and no `not_`, so `expect(dlg).to_be_visible()` and
`expect(dlg).not_...` both raise `AttributeError`. After a window closes, `dlg.is_visible` raises
`StaleObjectError` rather than returning `False`; `dlg.exists` returns `False` (early 0.1.0 builds
raise there too). To assert that a window has gone, wait on `dlg.exists` as shown in the
`write-tests` skill. To assert on what is inside a window, use a locator:
`expect(dlg.locator("QPushButton#ok")).to_be_visible()`.

**Fixed yet?** `hasattr(expect(win), "not_")`.

## Waiting gaps

- **Menus never retry.** When a path is wrong, the error message lists the entries that do exist.
  To look first, list them: `win.menu("View").entries()`, `row.context_menu_entries()`,
  `bar.tabs()`, `combo.options()`. Early 0.1.0 builds have none of these, and there the error
  message is the only enumeration.
- **Actionability names whatever covers the target, but does not click around it.** The check
  always probes the widget's own interaction point (its centre, or a checkbox's indicator), and
  `click(position=...)` does not change which point is checked. Close or move the covering widget.
  `mode="synthetic"` skips the check, but then the test no longer proves a user could do it.
- **`scroll_into_view()` only scrolls a `QScrollArea` ancestor.** If there is none, it silently
  does nothing. `row()`, `cell()` and `item()` scroll their own view.

## The recorder does not work yet

`liberaqt record` fails immediately with `UnsupportedOperationError`, because the agent does not
register `record.start`. Write tests by hand, using `liberaqt inspect` or the `explorer` agent for
selectors.

**Fixed yet?** `app.supports("record.start")`.
