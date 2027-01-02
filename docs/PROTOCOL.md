# LiberaQT — Wire Protocol v1

Transport: **TCP over `127.0.0.1`**, newline-delimited UTF-8 JSON (one JSON object per line, no
embedded raw newlines). Chosen over shared memory / named pipes because it is identical on Windows
and Linux, trivially debuggable with `nc`, and lets the agent live behind a container boundary later.

The agent binds an ephemeral port and writes it to a file named `<pid>.port` in the folder
`$LIBERAQT_PORT_DIR`, so the launcher never has to guess and a child process has a file of its own.

## 0. Handshake

On connect the agent sends:

```json
{"type":"hello","protocol":1,"agent":"0.1.0","qt":"6.7.2","platform":"linux","pid":48211,
 "app":{"name":"sample_app","widgets":true,"quick":true},
 "capabilities":{"commands":["object.find","input.click","..."],
                 "selectors":["has","parent","has_not","focused"],
                 "quick":false,"abi":64,"abi_key":"liberaqt_6_7_64_gnu"}}
```

`protocol` is the strict gate: a mismatch refuses the connection, because an agent left
over from an older install would otherwise fail much later and much less clearly.

`capabilities` describes features *within* that protocol, and moves independently. It
carries every command the dispatcher registered, whether Qt Quick was compiled in, and the
pointer size with the plugin key that follows from it. `Session.supports()` and
`Application.capabilities` read it, so a caller can ask before acting rather than learning
from an `unsupported` error. An agent built before capabilities existed sends none, and is
assumed capable -- "unknown" must not read as "missing".

`selectors` is the exception to that rule. It names the selector features beyond the base
grammar that the agent evaluates, and an agent that does not name one would *ignore* it rather
than refuse it: `has_not` was dropped that way for its whole life and matched everything. So
the client sends `has_not` only to an agent that lists it, and raises
`UnsupportedOperationError` otherwise -- including for an agent that lists nothing.

The client replies:

```json
{"type":"auth","token":"<LIBERAQT_TOKEN>","protocol":1}
```

Wrong token or unsupported protocol -> agent sends `{"type":"error",...}` and closes. It says
nothing about a right one, so a client that was given its token by hand asks `session.ping` next.
The token is generated per-launch by the client and passed via environment; it prevents another
local process from driving the AUT.

## 1. Message shapes

**Request** (client -> agent)

```json
{"id": 42, "cmd": "object.find", "params": { ... }, "timeout_ms": 5000}
```

**Response** (agent -> client)

```json
{"id": 42, "ok": true, "result": { ... }}
{"id": 42, "ok": false, "error": {"code": "not_found", "message": "...", "data": { ... }}}
```

**Event** (agent -> client, unsolicited, no `id`)

```json
{"type": "event", "event": "window.opened", "data": {"handle": "w7", "title": "Settings"}}
```

`id` is a monotonically increasing integer chosen by the client. Responses may arrive out of order.

### Asynchronous commands

Most commands are answered from inside the handler. A command that has to **let the application
run** must not be: the agent's socket lives on the GUI thread, so a handler that blocks holds its
own reply hostage to whatever the application does next. If the application enters a nested event
loop — a modal `QDialog::exec()` is enough, and one during startup is common — the reply is never
written, while every *other* command keeps being serviced by that nested loop. The failure looks
like a single hung command on a healthy connection.

Such commands resolve later, from the event loop:

* `sync.wait_idle` — driven by chained timers rather than pumping the loop. A prompt tick is
  itself the proof the queue drained; a late one restarts the quiet window. What the application
  waited for a processor does not make a tick late, where the system tells (Linux): that is other
  programs' work, not its own. Timers keep firing inside a nested loop, so the reply still arrives
  with a modal dialog open.
* `sync.wait_signal` — the point is to let the application run until it emits.

* `input.*` — every one of them except `input.set_text`. They queue their events rather than
  delivering them, so they answer two zero-delay timer turns later, once the queue has drained.
  Replying sooner would race the application: the client's next command could arrive before the
  click had been handled, which is exactly how a synthesised click ends up looking as though
  nothing happened. Two turns rather than one because whether the window-system queue is drained
  before or after zero-timers fire within a single pass is a property of the platform dispatcher.
  Synthetic events are no exception: a timer sends them, not the handler, because what handles one
  may open a modal dialog, and its answer would then come only once that is closed. Two of them
  take longer: `input.type_text` with a `delay_ms` answers after its last character, and
  `input.drag` after the drop.

* `widget.select_item`, `widget.tab_select`, `widget.menu_trigger`, `widget.menu_entries`,
  `widget.context_menu`, `widget.context_menu_entries` — selecting *is* clicking on the native path
  (§ Widgets), and a menu or combo needs several clicks with a popup appearing between them, so
  these run as staged walks that resolve when the final click arrives in its popup.

One more command avoids the same trap by *posting* its work and answering immediately, which
necessarily discards the result: `object.invoke` with `"queued": true` — required for anything
that opens a modal dialog. Returns `{"queued": true}` and no value. (`widget.menu_trigger` in
synthetic mode queues its trigger the same way.)

Nothing else may block.

## 2. Error codes

| Code | Meaning |
| --- | --- |
| `not_found` | Selector matched zero objects. |
| `ambiguous` | Several rows, tabs, options or menu entries read what was asked for, and the command takes one. `data.total` says how many there are, where that is known. |
| `stale` | Handle refers to a destroyed object, or to a row or cell its view no longer has. With `data.typed`, a window closed while a text was being typed at it, and that many characters of this command had been typed. |
| `not_actionable` | Object exists but is hidden/disabled/zero-sized/obscured, or behind a modal dialog. With `data.disabled`, a menu entry of that name on the way is disabled. |
| `unsupported` | Command not valid for this object type or Qt version. |
| `invalid_params` | Malformed request. With `data.selector`, that part of the selector is what is malformed: a `~=` whose value is no regular expression. |
| `internal` | Unexpected agent-side failure; `data.trace` carries detail. |
| `timeout` | Handler exceeded `timeout_ms` (usually a blocked GUI thread). |

`not_found` also covers lookups unrelated to the object tree — a menu entry, a tab, a row — and in
those cases the message is the whole diagnosis and lists what *was* there. Clients must not discard
it in favour of a selector-shaped message of their own.

A selector that finds nothing is not an error on the wire. `object.find` answers with no handles and
says what came close, which is what makes a failure debuggable without re-running under a spy:

* `failed_step` is the first step of the selector that nothing matched, counted from 0.
* `near_misses` lists up to five objects that match the steps before it and come closest to that one:
  fewest failed predicates first, then the nearest values. Each has `class`, `objectName` and `text`,
  what every attribute that failed reads instead, under the attribute's name, and
  `failed_predicates`. Those are the attributes, `objectName` for a `#name`, `type` when no object has
  the type at all, `:visible` and its like for a state, `:has`, `has_not`, `:parent`, `>` for an
  object that is there but further down, and `:nth` for one of too few.

A text in them is cut after 100 characters, and that of a password field is left out.

## 3. Command surface (v1)

### Session

| Command | Params | Result |
| --- | --- | --- |
| `session.info` | – | `{"qt": "6.7.3", "pid": 48211, "app": "designer", "platform": "xcb"}`; `platform` is Qt's own name for how it reaches the screen: `windows`, `xcb`, `wayland`, `offscreen` |
| `session.ping` | – | `{"pong": true}` |
| `session.quit` | `{"force": bool}` | `{"quitting": bool}`, as soon as that is known. False when a window refused to close, or the application asks something first; the question stays up and can be answered. `force` ends the process on the spot, with no reply |
| `session.set_options` | `{"input_mode": "native"\|"synthetic"}` | `{"accepted": [...]}` |

`accepted` lists the keys that were actually **applied**, not the ones that were sent: unknown keys
are ignored rather than rejected, so a newer client can talk to an older agent, and comparing the
two is how it finds out. `input_mode` is the only one there is. An unparseable value is an
`invalid_params` error rather than a silent fallback, because the alternative is a suite that
believes it is testing one thing and is testing another.

### Discovery

| Command | Params | Result |
| --- | --- | --- |
| `object.find` | `{"selector": <selector>, "root": handle?, "limit": int}` | `{"handles": [...]}`, and with none, `failed_step` and `near_misses` (§2); a `limit` of 0 is none |
| `object.tree` | `{"root": handle?, "depth": int, "visual_only": bool}` | nested node dump |
| `object.info` | `{"handle", "reveal"?, "require_actionable"?, "mode"?, "pos"?, "part"?}` | class, objectName, text, geometry, visible, enabled, key props; see below |
| `object.exists` | `{"handle"}` | `{"exists": bool}` — a question with a false answer, never an error |
| `object.ancestor` | `{"handle", "selector": <selector>?}` | `{"handle"}` — the object above this one |
| `window.list` | – | `[{handle, title, geometry, active, type: "widget"\|"quick"}]`, the oldest window first |

#### A selector

A selector is its steps, the outermost first, and the text it was written as, for the messages.
`QDialog#settings > QPushButton[text*='App']:visible:nth(1)` is sent as

```json
{"steps": [{"type": "QDialog", "objectName": "settings"},
           {"type": "QPushButton", "attrs": [{"key": "text", "op": "*=", "value": "App"}],
            "states": ["visible"], "index": 1, "direct_child": true}],
 "source": "QDialog#settings > QPushButton[text*='App']:visible:nth(1)"}
```

A step may also have `exact_type` for `Type!`, and `has`, `has_not` and `parent`, each a selector of
its own. Only what is set is sent. An `index` counts from the end when it is negative.

#### What `object.info` says

`text` is what the object says, as a `[text=...]` selector reads it, and `visible` whether it shows,
as `:visible` does. Beside those and the fields named above there are, where they apply:

| Field | Of | Meaning |
| --- | --- | --- |
| `field` | something a text is entered in | white space in its `text` was entered too, so it counts |
| `secret` | a password field | its `text` is not to be printed or logged |
| `title`, `active`, `window_type` | a window | its title, whether it is the active one, and `widget` or `quick` |
| `checked` | what can be ticked | whether it is, as a user sees it |
| `partially_checked` | what shows the dash of a third state | `true`; `checked` is `false` then |
| `check_point` | a row or a cell with a tick box | where to click to tick it, counted from the corner of the row or cell |
| `row`, `column` | a row or a cell | its place in its view |

#### What a tree node carries

Every node of an `object.tree` dump has `handle`, `class` (as `QMetaObject::className()` reports
it, namespace included), `objectName` and `text` -- the display text, read as a `[text=...]`
selector reads it -- and `children` while the depth allows. Fields that only sometimes say
something are sent only then, which keeps the dump of a large application small:

| Field | Sent when | Why `inspect` wants it |
| --- | --- | --- |
| `placeholderText`, `accessibleName`, `toolTip` | the property is set | to tell apart objects with no name or caption: each is read by name, exactly as `[toolTip='...']` reads it |
| `input` | `true` for a `QLineEdit`, `QAbstractSpinBox`, `QTextEdit`, `QPlainTextEdit`, `QComboBox` or `QKeySequenceEdit`, or any subclass | its `text` is a value typed or picked, never a selector |
| `visible` | `false` for an object that is not shown | a closed menu or a page not shown resolves, but cannot be clicked |

An agent older than these fields sends none of them, so a missing field means "not known" as well
as "not set": `inspect` then falls back to Qt's own class names for `input`, and marks nothing
hidden.

#### Walking upwards

`object.ancestor` is the only command that moves *up* the tree; every other search descends. With
no `selector` it returns the immediate parent. With one it climbs until an ancestor matches,
starting at the parent — so an object never matches itself.

The distinction matters in practice because Qt interposes layouts, viewports and container
widgets between a control and the thing it belongs to. `parent()` on an item view in Libero lands
on a splitter; `ancestor("QDockWidget")` reaches the dock.

Matching an ancestor uses the same type rules as a downward search, **inheritance walk included**
— `ancestor("QDockWidget")` in Libero returns an `Aqwidget::AQDockWidget`, because that is what a
dock actually is there. Compare handles rather than class names when asserting on the result.

Not found is an error, not an empty answer, and its message names the chain that was walked:

```
no ancestor of QPushButton matches 'NoSuchClassAtAll';
walked up through QWidget -> QSplitter -> Aqwidget::AQDockWidget -> QMainWindow
```

A multi-step selector is satisfied when its last step matches the ancestor and the earlier steps
match objects above *that*. `>` between those steps is treated as plain descendancy, because the
upward walk does not track how far each hop went; single-step selectors — the normal case — are
unaffected.

### Properties and invocation

| Command | Params | Result |
| --- | --- | --- |
| `object.get_property` | `{"handle", "name"}` | `{"value": <JSON>, "exists": bool}` — `exists` is false when the object has neither a declared nor a dynamic property of that name, and `value` is null then |
| `object.set_property` | `{"handle", "name", "value"}` | `{}`; a name the object does not have, a property that can only be read and a value of the wrong type are `unsupported` |
| `object.list_properties` | `{"handle"}` | `{"properties": [{name, type, writable, readable, declared_in, value}]}` |
| `object.accessible` | `{"handle", "depth": int}` | `{accessibility_active, supported, root: {name, role, rect, child_count, actions, children}}` |
| `object.list_methods` | `{"handle"}` | `{"methods": [{name, signature, kind, callable, return_type, parameters, declared_in}]}` |
| `object.invoke` | `{"handle", "method", "args": [], "queued"?}` | `{"value": ...}` (Q_INVOKABLE / slots only) |

`declared_in` names the class that introduced each property, which is what makes the list usable:
a custom `QTextBrowser` subclass inherits some eighty properties, and the handful it declared
itself are the interesting ones.

**`"secret": true`** in an answer, or in an entry of `properties`, says that this is about the text of
a password field. `input.type_text` and `input.set_text` answer with it too when that is where the
text went. The client leaves such a text out of its record of the messages, in the request and in
the answer, because that record is written to a file when a test fails.

#### Reading a widget that paints itself

`object.list_methods` is the companion to `object.list_properties`, and between them they are the
whole surface a QObject offers when you do not have its headers. `kind` is `slot`, `signal`,
`method` (a `Q_INVOKABLE`) or `constructor`; `callable` says whether `object.invoke` will accept
it. **Signals are listed but never callable** — emitting one fakes an event the application never
had, which is a way to make a test lie rather than a way to drive anything.

Filter by `declared_in` to get anywhere: Assistant's `BookmarkManager::BookmarkTreeView` reports
91 methods, of which its own class introduces 3.

This is the *only* way into a widget that renders its own contents, where nothing is reachable
through the object tree. Libero's schematic canvas is the worked example — `Aqnlvcanvas::NlvSDWidget`
wraps NLview, has no properties of its own, contains no per-item objects, and keeps its entire
pin and net API in slots:

```python
canvas.invoke("isNetHidden", "clk_net")      # False
canvas.invoke("doHideNet", "clk_net", True)  # True
canvas.invoke("isPinHidden", "inst", "pin")
```

#### The accessibility route

`object.accessible` is the other general way into a widget that paints its own contents, and the
only one that yields **coordinates** for things that are not QObjects: Qt's accessibility
framework exists so such a widget can describe what it drew, with a name, a role and a rect per
element. Rects are in screen coordinates.

It is only as good as the widget's own implementation. `supported` and `accessibility_active` are
reported separately from the tree because "this widget exposes nothing", "it has no interface at
all" and "the framework is switched off in this process" look identical otherwise, and mean
different things.

Measured: Qt Assistant's documentation tree reports 73 children with individual rects. Libero's
NLview canvas reports **zero** — it implements no accessibility, so the canvas is one opaque
rectangle. That is a real answer, and it is how that route was ruled out rather than assumed.

#### std::string parameters

Qt has no metatype for `std::string`, so `QVariant` cannot convert into one and such a parameter
would be refused outright. A *direct* invocation never needs the metatype though — it only
forwards a pointer — so the agent builds the value itself, for arguments and return values alike.
`const std::string&` and `std::string&` are treated the same.

This is safe only because the agent is already built with the same compiler and standard library
as the application: a Qt plugin that was not could never have loaded in the first place. Without
it, an application written in ordinary C++ has much of itself unreachable — which was the case
for every one of the canvas calls above.

`QVariant` <-> JSON conversion covers primitives, `QString`, `QDateTime` (ISO 8601), `QPoint`,
`QSize`, `QRect`, `QColor` (`#rrggbb`), `QUrl`, lists, maps, and enums (emitted as
`{"__enum": "Qt::AlignLeft", "value": 1}`). Anything else becomes
`{"__opaque": "QFont", "repr": "..."}` — readable but not round-trippable. Documented explicitly so
users are never surprised by a silent lossy conversion.

Incoming values are shaped to the destination type before use, because JSON cannot express the
geometry types: `set_property` coerces against the declared property type and `invoke` against each
parameter type, so `[x, y]` becomes a `QPoint`, `[w, h]` a `QSize`, and `[x, y, w, h]` a `QRect`.
This is what makes geometry writable — `QWidget` exposes `size` and `pos` as properties whose
setters are `resize()` and `move()`.

#### What `object.invoke` can reach

Only **slots and `Q_INVOKABLE` methods**. Everything else on a `QObject` is invisible to `moc`, so
plain public functions such as `QWidget::resize`, `QWidget::move` and `QWidget::activateWindow`
cannot be called however they are spelled. Signals are excluded deliberately: emitting one would
fake an event the application never produced. A failed lookup returns `unsupported` with the
class's invokable signatures in `data.invokable`, or `invalid_params` with `data.overloads` when
the name exists but the argument count does not match.

Operations Qt does not expose as slots are available as **synthetic methods**, named with a `__`
prefix and handled before meta-object lookup:

| Synthetic method | Effect |
| --- | --- |
| `__activate` | `raise()` + `activateWindow()` (or `QWindow::requestActivate`) |
| `__close` | `close()` on a window, as its close button does, from the event loop, so the answer does not wait for what the application asks then. `not_actionable` behind a modal dialog, which is named |
| `__scroll_into_view` | `ensureWidgetVisible` on every `QScrollArea` ancestor, innermost first; returns `{"scrolled": bool}`. Item cells never need it — cell interactions scroll their own view. |

### Input

| Command | Params |
| --- | --- |
| `input.click` | `{"handle", "button", "modifiers", "pos"?, "part"?, "count"}` — `count` clicks in a row; 2 is a double click |
| `input.press` / `input.release` | `{"handle", "key"}` for a keyboard chord, or `{"handle", "button", "pos"?}` for a mouse button; `input.release` also `{"all": true}` |
| `input.hover` | `{"handle", "pos"?}` |
| `input.drag` | `{"handle", "to_handle"\|"to_pos", "from_pos"?, "steps"}` |
| `input.wheel` | `{"handle", "dx", "dy", "modifiers"}` — one step is a wheel notch; positive `dy` scrolls down |
| `input.key` | `{"handle"?, "key", "modifiers", "count", "follow"?}` — `key` is a chord, or several with commas between them, pressed one after the other: `"Ctrl+K, Ctrl+C"` |
| `input.type_text` | `{"handle"?, "text", "delay_ms", "follow"?}` — the delay is between two characters |
| `input.set_text` | `{"handle", "text"}` (fast path: clear + set + commit signals) |

Every command above also accepts `"mode"`, overriding the session default for one call. A mode, a
button, a modifier or a key that there is not, and a `count` below 1, are `invalid_params`. They used
to be taken for the default, so a misspelt `"right"` clicked with the left button.

**`"follow": true`** says that these keys go on with what the command before them began, as the rest
of a text does after a Tab in it. They go where the focus is by now, and not to `handle`. When the
window that the first of them was aimed at has closed in between, the answer is `stale`, with
`data.typed` 0: the rest of what was meant for a dialog is not typed into the window behind it.

#### Delivery modes

`native`, the default, hands each event to Qt through `QWindowSystemInterface` — the seam a
platform plugin pushes real input through. Qt then does everything it does for a user: it
hit-tests for the receiver, tracks hover and enter/leave, holds the implicit grab between press
and release, derives a double click from two nearby presses, dismisses popups, moves focus to
whatever was clicked, and refuses input to a window a modal dialog has disabled. Widgets see
`spontaneous()` events.

Consequences worth knowing:

* A press on an inactive window **activates it first**, as the platform would. Without this the
  application stays permanently in the background whatever the test clicks: `activeWindow()` stays
  null and window-context shortcuts — nearly all of them — silently match nothing. Not done past a
  modal dialog, where a user could not do it either.
* A chord is pressed the way a hand presses it: modifiers down, key, key up, modifiers up.
* `input.type_text` sends a key code as well as the text for each character, because widgets read
  whichever they need — a `QLineEdit` inserts `text()`, while shortcuts, type-ahead and every
  `keyPressEvent` override switch on `key()`. A character beyond U+FFFF, such as an emoji, is one
  key. Qt 5 takes no such key, so there it is committed the way an input method does it.
* Keys at a window that is not on screen are `not_actionable`: a closed dialog may still exist, and
  used to take them. So are keys at a window behind a modal dialog, which Qt drops without a word,
  unless a popup is open to take them.
* `input.key` and `input.press` send the character a key enters along with it, where that is the
  same on every keyboard layout: not for Shift with a digit or a sign, nor with Ctrl, Alt or Meta.
* No `MouseButtonDblClick` is ever sent: `"count": 2` queues two press/release pairs and lets Qt
  derive the double click, as it does for a user.
* Presses of two commands are two clicks. Commands come milliseconds apart, which Qt would take for
  a double click, so the first press of each is stamped as if the double-click interval had run out
  since the last one. Nothing waits for it. `input.press` of a button after another `input.press`
  is stamped as it comes, so that two of them can make a double click.
* Keys are aimed at a *window*, and Qt hands them to its focus object. `QApplication::focusWidget()`
  is deliberately not consulted — it is null whenever the application is not the foreground one,
  which is the normal state of one under test.

`synthetic` sends each event straight at one widget with `QApplication::sendEvent`, from the event
loop (§1). The widget's own handler runs, but none of the routing above does — most visibly, a
click does not focus what it hits, so typing afterwards goes wherever focus already was. It is kept
because it still reaches a target a user could not: one scrolled out of view, covered, or on a
window parked off-screen (Qt does that to a tabified `QDockWidget` whose tab is not current, and
such a widget still reports `isVisible()`). What a synthetic button is pressed on gets every event
until its release, as Qt's own grab would have it.

`session.set_options({"input_mode": ...})` sets the session default.

`input.set_text` is in neither mode: it writes the `text` / `plainText` / `currentText` property
directly, and that of a spin box or a date through the field inside it. It is the one deliberately
non-user-input command, for setting up state cheaply — but what a user could not have entered is
`not_actionable`, because writing it is a false pass: a text for a field that is read-only or
disabled, one that is longer than the field takes, one that its validator or input mask rejects, and
any for something that is no field. That the field shows is not asked.

`input.press` and `input.release` carry both halves of the API deliberately: `Keyboard.down/up`
sends `key`, `Mouse.down/up` sends `button`, and to the caller they are one idea — hold something
down. The agent picks by which parameter is present. Only one chord can be held, so `input.press`
of a sequence is `invalid_params`. What was pressed can be released also when the window it was
pressed in has closed, and `{"all": true}` releases whatever is held, for which it takes no handle.

`input.drag` likewise accepts a target object (`Locator.drag_to`) or raw coordinates
(`Mouse.drag`). Between two items of one view, both have to show at once, since the view is not
scrolled between the press and the release: they are scrolled into view together, or the answer is
`not_actionable`. So it is, in native mode, when the target could not take a drop: hidden, covered,
scrolled away or behind a modal dialog. The button is released only once the moves have been
handled, since a widget may pick up what is dragged from the event loop.

**A drag that the application makes with `QDrag` is carried out by the agent**, for the agent's own
mouse, whichever command moves it. `QDrag::exec()` hands the drag to the platform, which follows
the real mouse: on Windows the application stood still until somebody moved that, X11 dropped on
whatever was in front at the real pointer, and the offscreen platform drags nothing. The moves the
agent sends now reach the widgets as drag events, with the held modifiers, Escape calls the drag
off, and the release drops it. A drag begun by somebody's own mouse goes to the platform as ever,
and one under way when the client disconnects ends without a drop.

Positions and sizes, here and in every answer, are in Qt's own pixels. In an application that Qt
scales, each is more than one of the screen's, and the agent converts them where Qt wants the
screen's. Only a picture is in the screen's own.

Default click position is the widget's visual centre, mapped to window coordinates via
`QWidget::mapTo` (a Qt Quick item takes no mouse input yet; see Quick below). When the handle
names a row or a cell (see below), the view is scrolled to bring it on screen first, and the
centre is that of the part of the cell that shows. `part` aims at a named
sub-part instead — `"spin_up"` / `"spin_down"` for a spin box's arrows, `"combo_arrow"` for a combo
box's — located through the widget's `QStyle`, so the point is right for whatever style the
application uses. An explicit `pos` wins over both, and is counted from the top left corner of
whatever the handle names: a row's own for a row, never its view's. A click, a press, a drag that
begins and a turn of the wheel at a point outside of it are `not_actionable`, in either mode.

On the synthetic path `input.wheel` and mouse events are redirected to a scroll area's viewport,
because `QAbstractScrollArea` ignores events sent to the frame, and mouse events at a window to the
widget that shows at that point. The native path needs no such special case: Qt hit-tests to the
viewport itself.

With `require_actionable`, `object.info` also checks **reachability** when the delivery mode is
native. The client forwards the action's `mode`, `pos` and `part`, so what is checked is the very
point that the action will use. A modal dialog in front of the target's window, a covering widget
at that point, a point outside the widget, or one that does not show — scrolled out of view, or on
a dock whose tab is not current — each fail with the culprit named, the dialog first. Same-window
only — another application's window in front never counts, since an AUT is routinely covered by a
terminal without being any less drivable. Synthetic delivery skips these checks deliberately.

> Not yet true: obscured-centre *adjustment*. A partially covered target whose centre is under
> the covering widget is refused rather than clicked on an uncovered part.

### Widgets and models

| Command | Params | Result |
| --- | --- | --- |
| `widget.item_rect` | `{"handle", "text"\|"row", "column"?, "match"?, "nth"?, "reveal"?}` | `{"handle", "row", "column", "text", "rect"}` |
| `widget.item_rect` | the same with `"all": true` and `"limit"?` | `{"items": [...], "total": int}`, each item as above |
| `widget.header_rect` | `{"handle", "column"}` | `{"handle", "column", "text", "rect"}` — the header's own handle, and where in it the column's caption is: an `input.click` there is a click on the caption |
| `widget.model_data` | `{"handle", "max_rows"?}` | `{"rows": [...], "headers": [...]}` |
| `widget.select_item` | `{"handle", "text"\|"row"\|"index", "column"?, "mode"?}` | `{"row", "column", "text"}` (`{"index", "text"}` for a combo box) |
| `widget.menu_trigger` | `{"window", "path", "probe"?, "mode"?}` | `{"enabled", "checkable", "checked", "text", "clicked"\|"queued"}` |
| `widget.tab_select` | `{"handle", "text"\|"index", "mode"?}` | `{"index"}` |
| `widget.context_menu` | `{"handle", "path", "pos"?}` | `{"enabled", "checked", "text", "clicked"}` |
| `widget.entries` | `{"handle", "kind": "options"\|"tabs"}` | `{"entries": [{"text", "enabled", "current", "visible"?}]}` |
| `widget.menu_entries` | `{"window", "path", "mode"?}` | `{"entries": [{"text", "enabled", "checkable", "checked", "submenu"}]}` |
| `widget.context_menu_entries` | `{"handle", "path"?, "pos"?}` | `{"entries": [{"text", "enabled", "checkable", "checked", "submenu"}]}` |
| `widget.links` | `{"handle", "reveal"?}` | `{"links": [{"href", "text", "x", "y", "visible"}]}` |

`column` accepts an index or a header caption, since a caller thinks in terms of "the Part Number
column" rather than column 17. A string is always a caption, also when it is a number such as a
year. A column without one is called by its number, and where several have the same caption, the
later ones get their number too: `Name`, `Name [2]`. The keys of `rows` are these names, and
`headers` lists them in the order of the columns.

**A `text` lookup** finds the rows with a cell that reads the text, or that contains it with
`"match": "contains"`, and names the first such cell of each. It looks through what the view has open
first, top to bottom, and then beneath the rows that are closed, nearest first. Several rows are
`ambiguous`, since taking the first was a guess that nobody heard about; `nth` says which of them is
meant, in that order, counted from 0, or from the end when it is negative. A lazily populated model
reports no children until something asks for them with `fetchMore`, and beneath a file tree is all of
the disk, so one lookup loads at most 100 closed branches, asks at most 500 times for more of the
rows that the view shows, and spends no more than 3 s at a time on it. When it stops there, the
`not_found` says so.

**With `"all": true`** the answer has every row that matches, up to `limit`, and `total` counts them
all: a `limit` of 0 only counts. None is an answer here, not an error, unless the lookup had to stop
before it had seen everything, which is `unsupported`.

**Two of a name.** Tabs, options and menu entries may read the same too, and then the text alone is
`ambiguous`. A tab and an option have an index for that. In the path of a menu, `terms.txt [2]` names
one by its place among the entries, counted from 0, and an entry that really reads `terms.txt [2]`
comes before that.

**Looking is not scrolling**, with `"reveal": false`: `widget.item_rect` and `object.info` then
leave the view as it is, and `rect` is empty for a row in a closed branch. Without it they scroll
the item into view, which opens the branch it is in, as every command that acts on an item does.

**Selecting is clicking.** On the native path these three are user actions built out of real
clicks, and only the aiming is programmatic:

* `widget.tab_select` clicks the tab's rectangle on its bar. A tab the bar has scrolled out of
  reach is refused rather than switched behind the user's back.
* `widget.select_item` on a view scrolls the item into view and clicks it; the selection that
  results is the view's own click policy. On a **combo box** it clicks the box open — on its arrow
  if the text can be edited — waits for the popup, and clicks the entry inside it — a staged walk,
  since the popup's view only exists while it is open. An item or entry that is disabled is
  `not_actionable`, and so is a left `input.click` on one, which would do nothing. So is an item that
  its view, or the item itself, does not let anybody select.
* `widget.menu_trigger` walks a `>`-separated path from the window's menu bar (`"File > Import > HDL
  Source Files"`, captions matched with any `&` accelerator removed) by clicking each menu open and
  clicking the entry inside it — and it resolves each level only **after** its menu is genuinely on
  screen, so entries a menu creates in `aboutToShow` ("Recent Files" lists) are addressable on this
  path, and only on this path: `probe` and the synthetic trigger resolve with the menus closed. The
  reply resolves once the final click arrives in the menu, not after its effect — a menu entry
  routinely opens a modal dialog (§1). A click that does not arrive, because the menus closed
  meanwhile, begins the walk again, up to three times. A menu or a list that is open when a walk
  begins is closed first, and so it is for a context menu and a combo box. A menu follows any pointer,
  so until a walk is over the real mouse's moves do not reach the application. Every level but the last
  is checked to be a submenu before it is clicked, because clicking an ordinary entry activates it:
  `"File > Quit > X"` is `unsupported`, and quits nothing. A menu bar that cannot be clicked,
  because a dialog is in front of it, is `not_actionable` after one second, with the dialog named.

With `"mode": "synthetic"` each falls back to writing the state: `setCurrentIndex`, an explicit
selection, a queued `QAction::trigger`. That still reaches what a user cannot — an entry scrolled
out of an overlong menu, a tab past the bar's edge. `probe: true` on `menu_trigger` reports
whether an entry is enabled without activating anything in either mode. It opens nothing, so what
the application works out as the menu opens is as it was the last time: `widget.menu_entries` on
the menu above reads what a user would see.

`widget.context_menu` right-clicks the handle — a widget, or the row or cell it names —
and walks `path` inside the menu that appears, clicking all the way. It has no synthetic mode:
a context menu is built inside `contextMenuEvent`, so there is nothing to trigger without
genuinely opening it. `pos` right-clicks that point inside the target instead of its centre --
the way to reach a canvas that paints its own contents, such as Libero's SmartDesign.

**Listing what is offered.** `widget.entries` reads a combo box's entries (`kind: "options"`) or
a tab bar's tabs (`kind: "tabs"`, a `QTabWidget` or its `QTabBar`) without clicking anything —
both hold their entries while closed — in index order, so entry *i* is what `select_item` /
`tab_select` with `index: i` chooses. Menus are different: they are built as they open.
`widget.menu_entries` opens `path` exactly as `menu_trigger` does, a click per level, reads the
last menu, and closes everything without choosing; `widget.context_menu_entries` does the same
after a right-click, `path` naming a submenu to read instead of the menu itself. Every level is
checked to be a submenu **before** it is clicked, because clicking an ordinary entry would
activate it: listing one is `unsupported`. Separators and hidden entries are left out. An empty
`path` to `menu_entries` lists the menu bar; `"mode": "synthetic"` reads the menus closed, which
sees only entries that exist while they are.

> A right-click delivered natively must **not** be followed by a hand-made `QContextMenuEvent`:
> `QWidgetWindow::handleMouseEvent` already derives one from the right button, and posting a
> second opens the menu twice. The extra menu outlives whatever the walk did to the first, which
> reads as "the click activated nothing and left a menu on screen". Synthetic delivery bypasses
> `QWidgetWindow` entirely, so there the agent does have to post it.

Staged walks reject with `timeout` if a popup fails to appear within 1.5 s of the click that
should have opened it, and close whatever they did manage to open — draining the popup stack
with `close()` rather than hiding the recorded menus, since an application is free to show a
menu with `QMenu::exec()` and hiding such a menu from inside its own nested loop does not
dismiss it. So a failed walk does not leave a menu hanging over the next action.

**Following a link.** A hyperlink in a `QTextEdit` or `QTextBrowser` is a run of rich text, not
a widget, so nothing can resolve to it. `widget.links` reads the document and gives every link
in reading order -- consecutive fragments with one `href` are one link -- with the point a user
would click to follow it, in the view's own coordinates: the middle of the link's middle
character, so a one-letter link is not clicked on its boundary with the text before it.
`visible` says whether that point is scrolled into view. `"reveal": i` first scrolls link *i*
into view, as a user would, and the coordinates returned are the ones after scrolling. The
client then sends an ordinary `input.click` there. Anything else is `unsupported`; a `QLabel`'s
links are not reachable this way.

#### Addressing a row or a cell

Neither is a `QObject`, so it cannot hold a handle of its own. `widget.item_rect` returns the
view's, followed by what was asked for:

```
o17~4            view o17, the row at position 4
o17~0/4~2        column 2 of row 4 beneath row 0
o17~t3           the row that a search by text found (the agent remembers which text)
o17~t3/0~2       column 2 of the first row beneath that one
```

A client treats it as opaque, like any handle. With a column it is one cell, and without one the
whole row: `rect` and `geometry` then take in every column that shows, and so do `object.highlight`
and `screen.grab`. Input aims at one cell of a row: the one whose text matched, or column 0, or the
first that shows when that column is hidden.

The row part is a **path**, not a single number, because a tree keeps its children under their
parent — "row 4" is meaningless without knowing whose row 4 it is. A flat encoding silently
resolved nested items to the wrong top-level row. The path starts at what the view shows, its
`rootIndex()`, which need not be the top of its model: Qt's own file dialog shows one folder of the
disk, and row 0 is the first entry of that folder.

What it names is worked out by the agent **each time it is used**:

* A **position** is whichever row is there now.
* A row found by **text** is followed as the model inserts, removes and sorts rows, for as long as
  it reads that text. When it does not, or the model has dropped it — removed or filtered out, or
  the model was reset — it is looked for again, the way it was found.
* When there is no such row, the handle is `stale` and `object.exists` answers `false`. It is never
  taken for the view: a click would land on another row and succeed.
* A row or cell that is there but hidden has no place: `rect` is empty, `visible` is false, and
  input to it is `not_actionable`. One in a closed branch reads the same until something acts on it.

So two handles can name one row, if it was asked for in two ways.

Given such a handle as `handle`, `widget.item_rect`, `widget.select_item` and `widget.model_data`
work **beneath that row**: its children are the rows they count, search and read. That is how a
client walks down a tree. As the `root` of `object.find` or `object.tree` it stands for the widgets
the view shows in that row and in the rows beneath it. Keys go to the editor that is open in the row
or cell, or to the view when it is the view's current one. Any other is `not_actionable`: a view gives
its keys to the current row, so what was meant for one row opened or deleted another.

### Desktop

What the application hands to a browser, a PDF viewer or a mail client -- a Help menu entry, a
documentation link -- is out of every agent's reach once it has left, so the agent stands in for
the hand-off while a capture runs, and records it.

| Command | Params | Result |
| --- | --- | --- |
| `desktop.capture_urls` | `{"schemes"?: [..], "passthrough"?: bool}` | `{"schemes", "passthrough", "routes"}` |
| `desktop.opened_urls` | `{"clear"?: bool}` | `{"urls": [url...], "capturing": [scheme...]}` |
| `desktop.release_urls` | – | `{"released": [scheme...], "urls": [url...]}` |

Each `url` is `{"url", "scheme", "via", "passed_through", "opened_by_desktop"?, "local_file"?,
"sequence", "elapsed_ms"}`: `url` percent-encoded, as it would reach a browser; `local_file` the
path of a `file:` URL in the platform's own form; `via` the route it came by.

`schemes` defaults to `http`, `https` and `file`, lower-case and without the colon; `file` also
covers a document opened by path rather than by URL. Starting a capture replaces any earlier one
and what it recorded. Without `passthrough`, nothing opens: the application is told the open
succeeded. With it, each one is also opened exactly as it would have been, and
`opened_by_desktop` says whether that worked.

`routes` names what is intercepted:

* `QDesktopServices`, on every platform, through `QDesktopServices::setUrlHandler`. That replaces
  any handler the application registered for the same scheme, and Qt cannot read one back, so
  releasing leaves the scheme with none.
* On Windows, `ShellExecuteA`, `ShellExecuteW`, `ShellExecuteExA` and `ShellExecuteExW`: every
  loaded module's import table is pointed at a recorder for as long as the capture runs, and
  restored on release. Only an `open` (or verb-less) call on a URL of a captured scheme, or on a
  document that is not a program or a folder, is captured. A routine looked up with
  `GetProcAddress`, or a module loaded after the capture started, is not seen.

A browser started as a program -- `QProcess`, `CreateProcess`, `system("xdg-open ...")` -- is not
seen on any platform. A capture is released when the client disconnects, so a driver that dies
mid-capture does not leave the application's links going nowhere.

### Quick

**None of these are implemented yet** — they return `unsupported`.

Discovery, however, works throughout: ordinary locators reach QML objects through `object.find`,
and `object.tree` descends into a `QQuickWindow`'s `contentItem` as well, both by way of
`SelectorEngine::visualChildren`. `liberaqt inspect` therefore describes a Quick window like any
other. (`object.tree` used to have its own walk that stopped at the window and discarded
`QQuickItem`s besides, which is where the impression that QML was unsupported came from.)

Keys reach Qt Quick: `input.key`, `input.type_text`, and `input.press` and `input.release` of a
key, aimed at a `QQuickItem`, give it focus first and are delivered to it, natively through its
`QQuickWindow` or synthetically to the item and on up its parents; aimed at a `QQuickWindow`,
they go to its focused item. An item that does not take focus is `not_actionable`, and a scene
drawn inside a `QQuickWidget` is `unsupported`. `screen.grab` grabs Quick windows and items
(below).

What is genuinely missing is the **mouse**: every mouse command aimed at a `QQuickItem` or a
`QQuickWindow` — and `object.highlight` on an item — raises `unsupported`, before the input mode is
read.

These names are reserved and **not implemented yet**: every agent answers `unsupported`.

| Command | Purpose |
| --- | --- |
| `quick.find_by_id` | resolve a QML `id` inside its `QQmlContext` |
| `quick.list_view_item` | `ListView`/`GridView`/`Repeater` delegate at index (forces creation if virtualised) |
| `quick.wait_animations` | block until no running animations in the window |
| `quick.evaluate` | evaluate a JS expression in the item's QML context |

### Visual

| Command | Params | Result |
| --- | --- | --- |
| `screen.grab` | `{"handle"?}` | `{"png": "<base64>", "size": [w,h]}` |
| `object.highlight` | `{"handle", "duration_ms": int, "color": str, "width": int}` | `{"rect": [x,y,w,h]}` |

#### Screenshots

`screen.grab` with no handle grabs the active window, a Qt Quick one included, and answers
`unsupported` when none of the application's windows is active -- the normal state of one in the
background, which is why a client wanting a picture of every window asks for each by its handle.
A handle that has died is `stale`, never "no handle": that fallback once answered a screenshot of
a closed dialog with the main window's picture. A widget or a widget's window is grabbed with
`QWidget::grab`, and a Qt Quick window with `QQuickWindow::grabWindow()`. A Qt Quick item is the
part of its window's picture it covers, so whatever is drawn over it is in the picture, as on the
screen. A row or a cell is the part of its view's viewport it takes up, scrolled into view first.
The picture is in device pixels, and `size` is its size. An item in a scene drawn inside a
`QQuickWidget` is `unsupported`, since that scene's window is never shown; the `QQuickWidget` is a
widget, and its picture shows the scene. Anything else given is `unsupported`, with its class in the
message.

#### Highlighting

A debugging aid: it draws a coloured box over an object so you can see which one a selector
actually found. Nothing about the application changes, and the command returns as soon as the
marker is up rather than waiting for it to expire — a debug aid must not add its own duration to
a test's runtime.

Three properties it has to have, each of which is a way this feature is normally got wrong:

* **Invisible to the engine.** The overlay is a real `QWidget` parented into the application, so
  it carries a `__liberaqt_internal` dynamic property; `matchesStep` refuses anything holding it,
  and `dumpTree` skips it separately because it never consults the matcher. Without this, a tool
  for finding out the truth would change the answer.
* **Inert.** `WA_TransparentForMouseEvents` and `Qt::NoFocus`, because the marker sits directly
  over the thing you are about to click.
* **Actually painted.** `WA_StyledBackground` is required: a plain `QWidget`'s `paintEvent` draws
  nothing, so a stylesheet border on one is silently ignored. This is the easy way to ship a
  highlight that passes every behavioural test and shows nothing at all — assert on pixels.

The handle of a row or a cell highlights that, not the whole view, via `visualRect()` mapped out of
the viewport, once the view has been scrolled to it; when the view no longer has that row the
answer is `stale`, never a box around the view. Quick items are not supported and raise
`unsupported`.

The object has to be **in sight**, and nothing else is asked of it. Being disabled, blocked by a
modal dialog or covered by another widget is no obstacle, because the overlay goes on top of
everything in its window. An object no part of which shows is `not_actionable`, with the reason:
hidden, behind another dock's tab, scrolled out of view, or in a minimized window. The overlay
belongs to the window, so nothing else would stop it: a box for such an object would land outside
the window, or around whatever is in that place. `rect` is the part that shows, in the window's coordinates, so a widget partly
scrolled away is marked up to the edge of its scroll area and no further.

### Synchronisation

| Command | Params |
| --- | --- |
| `sync.wait_idle` | `{"quiet_ms": 50, "timeout_ms": 10000}` |
| `sync.wait_signal` | `{"handle", "signal", "timeout_ms"}` |

Idle means that the event loop has caught up and stayed quiet for `quiet_ms`; the answer has
`waited_ms`. Animations and network traffic are not seen. `animations` and `network` are reserved for
the day they are, and have no effect.

Both are asynchronous (§1). `signal` may be a full signature (`"valueChanged(int)"`) or the bare
name (`"valueChanged"`); an unknown one reports `unsupported` and lists the signals the class does
have. A signal that fires before the command is sent is missed — this waits, it does not look
back.

### Recorder

Reserved, and **not implemented yet**: every agent answers `unsupported`.

| Command | Params |
| --- | --- |
| `record.start` | `{"granularity": "semantic"\|"raw"}` |
| `record.stop` | – |

Emits `record.action` events: `{"action":"click","selector":"...","target_info":{...},"ts":...}`.

## 4. Events

| Event | Data |
| --- | --- |
| `window.opened` / `window.closed` | handle, title |
| `app.about_to_quit` | – |
| `record.action` | recorded semantic action (the recorder is not registered yet) |

`window.opened` and `window.closed` are sent when a top-level window is shown and hidden -- a
widget window, or a `QWindow` that backs no widget -- and carry the handle `window.list` gives
that window, so a callback can act on it. They used to come from a focus-change hook: the main
window getting focus back was reported as it opening, the handle named the `QWindow` behind a
widget (one nothing else hands out), and `window.closed` was never sent.

`app.about_to_quit` is the last message of an application that quits, and tells it from one that
crashed, whose connection ends without it. The agent answers the input it has performed first,
since that may be what made the application quit. It then ends its side of the connection, and
waits up to half a second for the client to close the other: with a request still unread in it, a
socket that is closed at once would reset the connection, and Windows takes back what the client
has not read when that happens.

`object.destroyed` and `app.message` are reserved names: no agent sends them yet.

## 5. Versioning

`protocol` is a single integer. The client refuses to run against a different major and prints the
exact `liberaqt agents install` command to fix it. Additive fields are allowed within a version;
removals and renames are not.

## 6. Worked example

```
C-> {"id":1,"cmd":"window.list","params":{}}
A<- {"id":1,"ok":true,"result":[{"handle":"w1","title":"Login","type":"widget","geometry":[100,100,400,300],"active":true}]}
C-> {"id":2,"cmd":"object.find","params":{"root":"w1","selector":{"steps":[{"type":"QLineEdit","objectName":"username"}],"source":"QLineEdit#username"},"limit":0}}
A<- {"id":2,"ok":true,"result":{"handles":["o17"]}}
C-> {"id":3,"cmd":"input.set_text","params":{"handle":"o17","text":"sargis"}}
A<- {"id":3,"ok":true,"result":{}}
C-> {"id":4,"cmd":"object.find","params":{"root":"w1","selector":{"steps":[{"type":"QPushButton","attrs":[{"key":"text","op":"=","value":"Log in"}]}],"source":"QPushButton[text='Log in']"},"limit":0}}
A<- {"id":4,"ok":true,"result":{"handles":["o22"]}}
C-> {"id":5,"cmd":"input.click","params":{"handle":"o22","button":"left"}}
A<- {"id":5,"ok":true,"result":{"pos":[45,12]}}
C-> {"id":6,"cmd":"sync.wait_idle","params":{"quiet_ms":50,"timeout_ms":10000}}
A<- {"id":6,"ok":true,"result":{"waited_ms":52}}
```
