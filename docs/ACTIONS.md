# The action surface: native vs synthetic

Every interactive method the client offers, in one table.

> Enforced again, in part, by the suites in `tests/e2e/qt`, which drive Qt's own Assistant, Designer
> and Linguist: text input, chords, window shortcuts, tick boxes, item views, menus, drags and the
> wheel are asserted there, as is every selector rule. Run them with `pytest tests/e2e/qt`; they
> skip when Qt is absent.
>
> `spin` is not covered by them. Its row is **documentation, not enforcement**, recording what was
> measured on Qt 6.7 and in Libero SoC.

The two modes, in one sentence each:

* **native** (the default) hands events to Qt at the seam a platform plugin uses, so Qt routes
  them exactly as it routes a real user's input — hit-testing, hover, focus-on-click, the
  implicit grab, double-click derivation, window activation, modal blocking.
* **synthetic** delivers an event straight to one widget with `QApplication::sendEvent`; the
  widget's handler runs and nothing around it does. That happens in the application's event loop, so
  the call returns also when the handler opens a modal dialog.

The session default is set with `Application.set_input_mode()` / `--liberaqt-input-mode` /
`LiberaQt(input_mode=...)`; each method also takes a per-call `mode=` override unless the table
says otherwise. Wire details live in `docs/PROTOCOL.md`.

Legend: **yes** — works as user input · **prop** — writes state, no input involved ·
**part** — works with caveats · **no** — not available yet.

| Method | Description | Native | Synthetic | Details |
| --- | --- | --- | --- | --- |
| `click` / `double_click` | Click the object; `count=2` double-clicks | yes | yes | Native focuses what it clicks, activates an inactive window first, and derives the double click from two presses. Two calls are two clicks, however close together. A left click on a row or a cell that is disabled is refused, since it would do nothing, and in native mode so is a `position=` outside the object. A synthetic click runs the handler only: focus does **not** follow it, so `click()` then `type()` types wherever focus already was. |
| `right_click` | Click to open a context menu | yes | yes | Context menus open in either mode, by different routes: `QWidgetWindow` derives the `QContextMenuEvent` from a natively delivered right button, exactly as it does for the platform's own input, so the agent must *not* add one — doing so opens the menu twice. Synthetic delivery never reaches `QWidgetWindow`, so there the agent posts it. |
| `context_menu` | Right-click, then activate an entry in the menu that appears | yes | no | Opening the menu and activating an entry in one call. Works on item rows and cells (`row(...).context_menu(...)`), and `>` walks a submenu; a path that goes on past an ordinary entry is refused before anything is chosen. Native only, by nature: the menu is built inside `contextMenuEvent`, so there is no action to trigger without genuinely opening it. A wrong entry lists what the menu really offers, which is also how to discover one. |
| `hover` | Move the pointer over the object | yes | part | Native updates enter/leave and hover state; synthetic delivers one move event and no bookkeeping, so tooltips and hover highlights may not react. In both, a move with a button held down is part of a drag. |
| `type` | Type character by character; `<Ctrl+A>` chords may ride in the text (`Keyboard.type` too) | yes | yes | Native aims at the *window* and Qt gives the keys to its focus widget; synthetic aims at the named widget directly. Keyboard shortcuts fire in both (measured). A target that cannot take focus is **refused**, rather than typing into whatever has focus instead and reporting success; aiming at a window is still fine, which is how `Window.keyboard.*` works, unless that window is no longer on screen. `delay=` is the time between two characters. When the window closes before the text is at its end, which is noticed with a delay or in synthetic mode, the rest is not typed and the call raises `StaleObjectError`. |
| `press` | Press one key or chord, or several in turn: `"Ctrl+K, Ctrl+C"` | yes | yes | Same delivery split as `type`. The key enters its character: `a`, `Shift+A`, `5`, `Space`. With Ctrl, Alt or Meta it is a command and enters nothing; nor does Shift with a digit or a sign, which is another character on every keyboard layout (`type` that character instead). |
| `wheel` | Scroll the mouse wheel over the object | yes | yes | Synthetic is rerouted to a scroll area's viewport by hand; native hit-tests there itself. |
| `drag_to` / `Mouse.drag` | Press, move in steps, release | yes | part | Native holds the implicit press-to-release grab, as a real drag does. What the application then drags with `QDrag` follows the test's pointer and is dropped where it lets go, with the held modifiers, whatever the real mouse does. From one row of a view to another, both are scrolled into view first; two too far apart to show together are refused, and so is a target of `drag_to` that is hidden, covered, scrolled away or behind a modal dialog. The item views of Qt 5 pick a row up on the second move, so `steps=1` drags nothing there. Synthetic does the same, except from a widget that asks Qt which buttons are down before it begins, as the widget box of Qt Designer does: nothing is dragged then. |
| `Mouse.*` / `Keyboard.*` | Raw input at window coordinates | yes | yes | Every method takes a per-call `mode=`, like the locator actions; omitting it falls back to the session mode. Synthetic mouse events go to the widget that shows at that point. Nothing is checked beforehand: there is no object to ask. `Keyboard.type` parses the same `<Ctrl+A>` chords as `Locator.type` -- the two share one splitter, so a given string means the same thing whichever is handed it. |
| `select_tab` | Switch to a tab by caption or index | yes | yes | Native clicks the tab where its bar shows it, beside the arrows that lie over the last tabs of an overfull bar, and refuses one the bar has scrolled out of reach; synthetic writes `setCurrentIndex` and reaches it anyway. Works on `QTabWidget`, `QTabBar`, and the bar Qt creates for tabified docks. |
| `select_option` | Choose a combo-box entry | yes | yes | Native clicks the combo open and clicks the entry in its popup, so `activated` fires as for a user; one whose text can be edited is opened by its arrow, and an entry that is disabled is refused. Synthetic writes `setCurrentIndex`, which emits `currentIndexChanged` but **not** `activated`, and no popup ever opens. |
| `select_item` | Select a row or cell in an item view | yes | yes | Native scrolls the item into view and clicks it — the resulting selection is the view's own click policy; synthetic writes the current index and selects the full row. A disabled one is refused. |
| `click_header` | Click the header of a column | yes | yes | By caption or number, scrolled to sideways first. What that does, sorting for the most part, is the view's own affair. |
| `highlight` | Draw a coloured box over the object for a moment | n/a | n/a | A debugging aid, not an action: nothing in the application changes. Returns as soon as the marker is up, so its duration is not added to the test's runtime. The overlay is invisible to the selector engine and to `object.tree`, transparent to the mouse, and refuses focus — a tool for finding out what a selector matched must not change the answer or block the click. A row is marked across every column that shows, and a cell by itself. Widgets only; Quick items raise `unsupported`. The object only has to be in sight: a disabled or covered one is marked all the same, one partly scrolled away is marked where it shows, and one that is hidden, behind another tab, scrolled away or in a minimized window is refused with the reason. |
| `parent` / `ancestor` | Step up to the containing object | n/a | n/a | Navigation, not actions, and the only way to move *up* the tree. `parent()` is one level; `ancestor(sel)` climbs until something matches, which is usually what is wanted because Qt interposes layouts and viewports. Both resolve immediately rather than lazily, since the answer is a specific object. Ancestor matching walks the inheritance chain, so the class name of the result may be a subclass. |
| `row` / `item` / `cell` | Address a row, an item by exact text, or one cell | n/a | n/a | Locators, not actions: looking one up and reading it leaves the view as it is, and an action on it scrolls to it. `row(has_text=)` means *containing*; `item(text)` is exact — reach for it whenever one label is a substring of another (searching a Libero flow for "Synthesize" with `row()` finds "Verify Pre-Synthesized Design"). Both look at what the view has open first and then descend into closed branches, which a lazy model may have to load; after a hundred of those the search stops, and says so. A row found by its text is followed while the view is sorted and filtered, for as long as it reads that; one asked for by position is whatever is there when it is used. With no such row left in the view, `exists` is `False` and every action is refused as `stale`. |
| `spin` | Step a spin box via its arrow buttons | yes | yes | The arrow position comes from the widget's `QStyle` in both modes; synthetic sends the click to the same point. |
| `set_checked` / `check` / `uncheck` | Tick or untick a check box, a radio button, a button that stays down, a group box by its title, or the tick box of a row or a cell | yes | yes | Sugar over `click`, clicking only when the state differs, and reading it again afterwards: a click that leaves it as it was is a failure. A box with three states is clicked past the dash of the third one, which counts as neither. Aimed at the tick box, where the style puts it — the centre of a stretched checkbox or of a group box is a dead zone a user's click would miss too, and in a row it only selects. A radio button cannot be *un*checked in either mode, because a user cannot either. Something with no such state, such as an ordinary button, is refused. |
| `menu(...).trigger()` | Activate a `"File > Import > ..."` menu path | yes | yes | Native clicks each menu open along the path and resolves every level only **after** its menu is genuinely on screen — so entries a menu creates inside `aboutToShow` ("Recent Files" lists) are addressable there. A menu that Qt closes because another program came to the front is clicked open again, as it is for `context_menu` and `select_option`; all three close whatever menu or list is open first, and count a click only once it has arrived. Only the last entry of a path is ever activated: one before it that is no submenu is refused. So is a menu behind a modal dialog, which is named. Synthetic queues `QAction::trigger` without opening anything, so it can only see entries that exist while the menus are closed. |
| `menu(...).entries()` / `.is_enabled` / `.is_checked` | What a menu offers, and how one entry of it stands | yes | part | Native opens the menu, reads it and closes it, because applications work out much of it only then. Synthetic reads it closed, as it was the last time. |
| `fill` / `clear` | Set or clear text in one shot | prop | prop | Deliberately not input, in any mode: writes the `text` property so change signals fire once, for state that is not itself under test. Refuses a read-only **or disabled** field — succeeding where a user could not type is a false pass. Does **not** require visibility: filling a field on a form page that is not currently shown is exactly what a state-setup helper is for. |
| `locator[...] = value` | Write any property | prop | prop | Escape hatch by design. |
| `invoke` / `evaluate` | Call slots / `Q_INVOKABLE` methods | prop | prop | Introspection and setup, not interaction. |
| `scroll_into_view` | Scroll ancestors until visible | prop | prop | Asks every `QScrollArea` ancestor to `ensureWidgetVisible` — programmatic by design, like `fill`. Rows and cells do not need it before an action, which scrolls their view by itself. A non-`QScrollArea` scroll ancestor is refused with a hint. |
| Keys at Qt Quick | `type`, `press` and `Keyboard.*` at a Quick item or window | yes | yes | The item is given focus first, as a click would give it. Native activates its window and posts the keys there, and the window hands them to its focused item; synthetic sends them to the item and on up its parents until one accepts them, activating nothing. Aimed at a Quick window, the keys go to its focused item. An item that will not take focus is refused, and so is a scene drawn inside a `QQuickWidget`. |
| Mouse at Qt Quick | `click`, `hover`, `wheel`, `drag_to` and `Window.mouse` at a Quick item or window | no | no | Raises `unsupported` at once, as does `highlight`, and `geometry` is `()`. Locators, property reads, keys and screenshots all work on Quick objects. |
| `quick.*` commands | QML evaluate / find-by-id / list items | no | no | Not registered; raise `UnsupportedOperationError`. |
| `record.start` / `record.stop` | The recorder, `liberaqt record` | no | no | Not registered. |
| OS-level input | Input delivered by the operating system rather than by Qt | no | no | No third mode yet. Would need `SendInput`, screen coordinates and a foreground window — incompatible with headless runs and driving several applications at once, so it waits for a widget that ignores the platform seam in practice. |
| Touch, gestures, IME | Taps, flicks, composition | no | no | Milestone 2. |

One rule that spans every pointer row: on the native path, actionability also demands the target
be **reachable**, and the refusal names what is in the way — `blocked by the modal dialog 'New
Form' (QDialog)`, `covered by QLabel 'overlay'`, `scrolled out of view in QScrollArea 'form';
scroll_into_view() brings it back`, `outside its window's on-screen area` (the parked-dock case).
It is the point the action uses that counts, `position=` included. Synthetic delivery skips those
checks deliberately; bypassing them is what it is for. The check is same-window only — another
*application's* window in front never counts, because an application under test is routinely covered
by a terminal without being any less drivable.

## Choosing a mode

Stay native. It is the default because a test that passes natively is evidence a user can do the
same thing. Reach for `mode="synthetic"` per call, not per session, and for exactly two reasons:
a target a user genuinely cannot reach (a tab scrolled off the bar, an entry in an overlong
scrolling menu, a widget in a dock parked off-screen), or state setup where fidelity is not the
point and `fill()` has no equivalent.
