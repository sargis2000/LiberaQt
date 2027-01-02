---
name: input-model
description: How LiberaQT delivers input and what each action really does - native input through QWindowSystemInterface versus synthetic sendEvent, why a press activates the window first and keys go to a window, the held keyboard and mouse state between commands (input_synth.cpp Held, keyboard.down/up, mouse.down/up), real drag and drop (drag_and_drop.cpp, drag_to), when two clicks are a double click, why an action is sent only once, selecting is clicking (select_tab, select_item, select_option, menu().trigger, spin, check), what a menu does when another program takes the focus, listing is opening (entries, options, tabs, is_enabled), following a link with click_link, fill() writing versus typing, embedded key chords, the asynchronous input.* commands, actions that make the application quit, actionability, the post-action idle wait (idle_tracker.cpp) and IdleTimeoutError, retry chains, and what the application opens outside itself (capture_urls, expect_opened, ShellExecute patching in url_capture.cpp). Use before changing input_synth.cpp, drag_and_drop.cpp, menu_walker.cpp, idle_tracker.cpp, widget_backend.cpp actions, url_capture.cpp, keyboard.py, mouse.py, the action methods in locator.py, desktop.py or waits.py, and whenever a click, key, drag or menu does nothing, lands in the wrong place, or reports success without effect.
---

# The input model

Input is delivered through `QWindowSystemInterface`, the seam a platform plugin pushes real input
through, so Qt routes it exactly as it routes a user's: hit-testing, hover, the implicit grab
between press and release, double-click derivation, popup dismissal, focus-on-click, and modal
blocking. Widgets see `spontaneous()` events. `session.set_options({"input_mode": "synthetic"})`
switches back to `QApplication::sendEvent` aimed at one widget, which skips all of that but still
reaches a target a user could not -- off-screen, covered, or in a tabified dock parked at negative
coordinates while its tab is not current.

## Three consequences that are easy to rediscover the hard way

* **A press activates an inactive window first.** Without it the application stays in the
  background however hard the test clicks, `QApplication::activeWindow()` stays null, and
  window-context shortcuts -- nearly all of them -- match nothing.
* **`QApplication::focusWidget()` is null whenever the application is not the foreground one**,
  which is normal for an application under test and guaranteed when several are running. So keys
  are aimed at a *window* (Qt hands them to its focus object), and tests must assert on where
  typing lands rather than on `hasFocus()`.
* **Every `input.*` command is asynchronous**, because it queues rather than delivers. Replying
  before the queue drains lets the next command race the click. Register them with
  `registerInputCommand` (`add-agent-command`).
* **Positions go to Qt in the platform's pixels**, and Qt divides them by its scale.
  `compat::postMouse`, `postEnter` and `postWheel` take Qt's own and convert them
  (`PlatformPosition`); whatever else is handed over there one day has to be converted too. Up to
  0.1.0-dev.9 Qt's own were handed over. Unscaled those are the same, and a launch switches Qt's
  scaling off (`QT_ENABLE_HIGHDPI_SCALING=0`, unless it is set), so nothing here had ever run scaled,
  not even on a screen set to 125%. With `QT_SCALE_FACTOR`, `QT_SCREEN_SCALE_FACTORS` or that switch
  at 1, every click at 125% landed a fifth of the way back to the corner of its window and reported
  success. After a change here, run the live suite once with `QT_SCALE_FACTOR=1.5`, which scales on
  any screen (`test_scaled_live.py` has a few tests at 125% and 200%).

**Synthetic events are sent from the event loop as well** (`fromEventLoop`), never from the command
itself. What handles one may open a modal dialog or begin a drag, which runs an event loop of its
own, and the command was answered only when that was over: `click(mode="synthetic")` on a button
that opens a dialog timed out. GLib adds a trap on Linux: in a loop begun from within a posted
event, what was posted *before* it is not delivered until something new is, so `fromEventLoop` calls
the dispatcher's `wakeUp()` first. Windows does not do that, so test such a change on Linux.

An action can make the application quit, and then the turns of the event loop that the reply waits
for never come. So `aboutToQuit` answers what is outstanding (`Dispatcher::answerInput`), and
`waits.settle()` takes a connection that ended after the agent said so (`Transport.has_quit`) for
an application that has settled. Up to 0.1.0.dev8, File > Quit raised `ConnectionLostError` although
it had worked. An application that crashed never says that it goes, and still raises.

## What a user could not do is refused

Each of these did nothing, or something else, and reported success. A new action asks the same
questions:

* **A modal dialog** keeps clicks, keys and the close button from every window behind it. Qt drops
  such input without a word, and `close()` past the dialog ended the application. `modalProblem()`
  names the dialog; raw input at a window asks it too (`requireReach`), and `__close`.
* **A point outside the object or the window** (`position=`, `mouse.click(x, y)`), and an arrow of a
  spin box that is at its limit.
* **A name that means nothing.** `_args.py` checks buttons, modifiers and modes before anything is
  sent, and the agent answers `invalid_params` for them as well: `button="rihgt"` clicked with the
  left one, and an unknown event registered a callback that nobody ever called.
* **One of several that read the same.** A row, a tab, an option or a menu entry of which there are
  two is `ambiguous`, and the message lists them. The first used to be taken.

## One command, one click

Qt calls two presses a double click by the time stamped on them, and a test's calls come
milliseconds apart. So the second of two `click()`s opened the folder that it was to select, and a
row just ticked could not be unticked. `MouseClock` stamps a command's first press as if the
double-click interval had run out before it; nothing waits. Two presses still make a double click
within one command, and by a `mouse.down()` that follows another. No two presses get the same
stamp, because Qt 6.9 and later takes those for two clicks: `double_click()` worked there only by
luck.

## Held state between commands

The agent's keyboard and mouse hold state between commands, as real ones do (`input_synth.cpp`,
`Held`): `keyboard.down("Shift")` adds Shift to every later key and mouse event until `up`,
`mouse.down()`/`up()` act where the pointer last moved, and a move with a button down reports it,
which is what makes a drag. Native chords do not re-press a modifier that is already held.
Everything held is released when the client disconnects (`InputSynth::releaseHeld()`, from the
server's disconnect handler), so a crashed test cannot leave Shift down. What was being dragged is
not dropped then. Where tests share an application the connection stays, so the pytest plugin asks
for the same after each of them (`Session.release_held()`, `input.release` with `{"all": true}`).

Two traps found doing this:

* **Qt 5.15 parses a lone `"Shift"` as `Key_unknown`** (0x1ffffff; Qt 6.7 gives `Key_Shift`), so
  `parseChord` names the four modifiers itself and refuses any name that parses to `Key_unknown`
  with `InvalidParams` -- an unknown key used to be "pressed" silently.
* **A synthetic key sent to a *window* stops there**, so `keyTarget` sends it to the window's
  `focusWidget()`.

**A key brings its text along** (`textOf`), as a keyboard sends it, because a widget inserts the
text and never looks at the key: `press("a")` at a line edit used to type nothing and report
success. Only what every keyboard layout agrees on has one: with `Shift` that is a letter's
capital, since a digit with it is another character on each. A chord with Ctrl, Alt or Meta is a
command and has none. A character of two UTF-16 units, an emoji, is one key press (`strokesOf`),
except on Qt 5, whose widgets refuse that; an input method's commit brings it there.

**A text is typed by a `Typist`**, which outlives the command that began it: with a delay, one
stroke follows another, and the reply comes after the last. When the window closes before that, the
error is `stale` with `{"typed": N}`, and the client does not begin the text again.

**A text belongs to the window it was aimed at, and follows the focus in it** (`KeyAim`). The client
sends `"bob<Tab>secret"` as three commands, and those after the first say `"follow": true`: they go
where the focus is by now. Each used to name the field again, which gave it the focus back, so the
password was typed in clear into the name above it. Once the window has closed, a command that follows
is `stale`: the rest of `"yes<Return>and more"` went into the main window's field. A window that was
never named (`Window.keyboard` names its own) has no such end.

**What went into a password field stays out of the trace.** The agent answers `"secret": true`, and
only then does the client know; until the answer it withholds the text (`Transport._withhold_text`).

## Drag and drop is the agent's own

`QDrag::exec()` hands the drag to the platform plugin, which follows the *real* mouse from there. On
Windows that is a system call that waits for it to move, so the application stood still, and the
agent in it; X11 dropped where the real pointer was. So `drag_and_drop.cpp` puts an object of its
own (`AgentDrag`) in the place of `QDragManager`'s platform drag. The agent's moves become drag
events at the window they are aimed at (`aimAt`: another one may lie over it), the release drops,
Escape calls it off, and a held Ctrl or Shift chooses the action. A drag by somebody's own mouse
goes to the platform as ever. What is measured rather than evident:

* The field and two functions of Qt's are private. The field is reached through an explicit
  template instantiation, and on Linux the functions are looked up by name (`agent-release`).
  `AgentDrag` repeats the virtual functions of `QPlatformDrag` in their order and does not derive
  from it, because deriving links private functions of QtGui, which a distribution's Qt refuses.
* Item views of Qt 5 begin a drag on the second move, so one step drags nothing there.
* A widget that starts its drag in the press handler, and only if `QApplication::mouseButtons()`
  says so, drags nothing in synthetic mode, where Qt does not know of the button: Designer's widget
  box.
* The target is checked before the press (`dropProblem`): hidden, covered, scrolled away or behind a
  modal dialog is refused. A disabled one is not, since it only passes the drop on.

## Keys aimed at Qt Quick stay in Qt Quick

`keyTarget` sorts its target three ways: a widget (`namedWidgetKeyTarget`), anything else named,
which is a Quick item or window (`bareKeyTarget`, through `QuickBackend::prepareKeys`), and nothing
named (`implicitKeyTarget`). Anything that was not a widget used to fall back to the active
window's focus widget, and `QApplication` knows only widget windows. So keys aimed at qmleasing's
Quick text typed into its widget shell's spin box and reported success, and with the Quick window
in front an unnamed keyboard did the same. The implicit target now asks
`QGuiApplication::focusWindow()` after `QApplication`'s windows. Quick focus follows other rules
than widget focus (active focus exists only in the focused window), so a native key activates the
Quick window and a synthetic one goes to the item and up its parents: `qml-support` has both. The
mouse at Qt Quick is refused, never redirected.

## Selecting is clicking

`select_tab` clicks the tab where its bar shows it (`tabPoint`: the arrows of an overfull bar lie
over the last tabs, and took the click); `select_item` clicks the row; `select_option` clicks a combo open
and clicks the entry in its popup; `menu().trigger()` walks the path by clicking each menu open
(`menu_walker.cpp` -- staged, async, resolves when the final click arrives). `spin()` clicks a
spin box's arrows via `QStyle::subControlRect`. The widget itself fills in the option that the style
is asked with (`styleOptionOf`): put together by hand it lacked the frame, and with Qt 6.13 on Windows
11 the click went between the arrows. A box without arrows is refused, and so is a date field with a
calendar, whose one button `spin()` used to press. `check()` clicks the tick box itself, which the
agent names as `check_point` for a group box and a row (their middle ticks nothing), and then reads
the state again. A box with three states goes round by way of the dash, so it may take two clicks.
`select_option` aims at the arrow of an editable combo box (`combo_arrow`), since a click on its
text only puts the cursor there, and a disabled entry or row is refused: a click on one does
nothing, and Qt says nothing. So is `select_item()` in a view that lets nothing be selected. All but
`check()` take `mode="synthetic"` to fall back to writing the state, which is also the escape hatch
for targets a user cannot reach (a tab scrolled off the bar, an entry in an overlong menu).

Every walk, to trigger or to list, goes through one function (`startWalk`), and `entryToClick`
decides what it may click: only the last entry of a path to trigger may be an ordinary one, and any
other has to be a submenu *before* its click. `"File > Exit > Foo"` quit the application, and in a
context menu, where a failed walk is tried again, `"Delete Bookmark > Foo"` deleted one bookmark
after another. A menu bar behind a modal dialog is given a second (`BlockedMs`), since dialogs
close, and then the error names the dialog.

Six more things a walk has to know, combo boxes and context menus included:

* **Qt closes every popup when the application loses the focus** to another program
  (`ApplicationDeactivate`, on Windows, X11 and Wayland alike), so the menu that the next step waits
  for may have come and gone. `ClickFlow` then begins again with its first click, up to three times.
  This was "a menu did not appear after being clicked", now and then, on any desktop where something
  else went on.
* **A click counts when it arrives, not when it is queued.** `ClickWatch` filters the application's
  events: a window gets each first and passes it on, so a release that went by a window and never
  reached the popup has missed it, and the walk begins again. The last click ends the walk the moment
  it arrives, before it is handled. One whose press arrived and whose release did not is an error and
  is never repeated, because the press may have done something. Since Qt 6.8 clicks in submenus do go
  astray, and `trigger()` reported success. On X11 the first menu is given the focus a moment after
  its submenu opened, which now makes it the active popup again, so the click counted as one beside it
  (`putInFront` reports the right one). On Windows Qt repeats a press that opens or closes a popup, if
  the popup before it was closed by anything but a click in it. That repeat comes after the click has
  been handled, and must not find its menu closed: hence three turns of the loop (`ClickTurns`)
  before a walk closes anything (`closeUp`). Its next click does not wait for them.
* **A popup that is open already takes the first click**, for one that is to close it. So a walk
  closes them first (`closePopups`), down to the one its target is in. The walk of a context menu used
  to read whatever menu was open.
* **What opens under the pointer takes no second click at that place** (`pointApartFrom`). A combo box
  list ignores one for as long as a double click may take, unless the pointer has moved more than 9
  pixels, and a menu closes without choosing since Qt 6.8. Fusion lays the list over its box, so
  `select_option()` of the first option, with nothing chosen yet, chose nothing and reported success.
* **Qt shows no empty menu since 6.8.** `openedMenu()` takes one that stays away for half a second
  and has nothing in it for that, instead of timing out.
* **A menu follows any pointer, the real mouse's included.** Qt opens a submenu 20 ms after the press,
  if the entry is still the current one. With Qt 5.15 any move, anywhere on the screen, changed that,
  and no submenu opened while somebody used the mouse: 15 of 15 walks ended in "a menu did not appear
  after being clicked (stage 2)". With Qt 6 it took a move over the menu bar, which opens the menu
  beside it: 3 to 6 of 15. A mouse at rest did it too, on RHEL 9's desktop, which told the new window
  of it in just these 20 ms. So `ClickWatch` keeps every `MouseMove`, `Enter` and `Leave` that is not
  at its click from the windows, until the walk is over. The real mouse's clicks go through, and a walk
  whose menu has closed for whatever reason begins again (`Step::Lost`). Nothing else in the live
  suites needed it: they passed with a real pointer in constant motion over the windows, on Qt 5.15.2
  and 6.7.3. A tooltip does not open then, which is Qt's own rule, and `guide/actions.md` says so.

**On Wayland itself a popup opens for a person's click, and the agent's clicks are not one**
(`wayland_popups`, only installed there). Qt asks the compositor for a grab with every menu, combo box
list and completer, and names the last input event the compositor sent. A grab for an old event is
refused by closing the popup, and a submenu that asks for one on top of a closed popup breaks the
protocol, which ends the application. From Qt 6.9 on Qt opens no popup at all before it has been sent
an event, so nothing opened while the real mouse rested over another program. The agent therefore has
Qt create each popup as a tooltip, which takes no grab, and names the window to open it over when the
application named none. The type is back before Qt goes on, because Qt 6.8 and later look at it again
then. **Try a change here with the real mouse in four states**: over the window, over another program,
clicked in the window, and clicked in the window and then in another program. Without any of this,
Qt 5.15 and 6.8 failed only in the last, and Qt 6.9 and later in all but the third.

Every input-ish client action takes a per-call `mode=` -- including `Window.mouse.*` and
`Window.keyboard.*`, which once silently followed the session default and no longer do. The
session default comes from `set_input_mode` / `--liberaqt-input-mode`. `Locator.type` **and**
`Keyboard.type` accept embedded key chords (`"abc<Ctrl+A>xyz"`) through one shared splitter in
`keyboard.py`, so the same string means the same thing whichever is handed it.

## Rows and cells

A row is not a `QObject`. `item_handles.h` has the handles and what each goes on meaning: a
position is whichever row is there now, a row found by its text is followed for as long as it reads
that, and one the view no longer has is `stale`. Input to one follows three rules, each of which
was a click that landed elsewhere and reported success:

* **Aim at the part of the row's own cell that shows** (`WidgetBackend::interactionPointFor`): the
  cell whose text matched, or column 0, or the first that shows when that column is hidden, as
  Linguist hides its first. The middle of a cell wider than its view is outside the view.
* **A `pos` is counted from the row's corner**, never the view's, and refused outside the row.
* **Scrolling to one item moves the others.** Both ends of a drag have to show at once: the second
  used to scroll the first out from under the point worked out for it, and row 54 was picked up
  for row 3. Work out every point after the last scroll.

**Looking a row up and reading it leave the view alone.** Input scrolls to it and opens its branch,
and so does what needs its place in the view (`reveal`): its geometry, picture and highlight.
Reading used to open the branch, so a test changed what it was looking at. Rows are counted from the
view's `rootIndex()`, which in Qt's file dialog is the folder shown and not the top of the model.
`item_search.h` has how a text is looked for, and why that has a limit.

**A key for a row that is not the current one is refused** (`itemKeyWidget`), because a view gives
its keys to the current one, whichever row the handle names: `press("Down")` at row 6 moved from row
0 to row 1, and `press("Delete")` would have deleted the wrong one. Text for a cell goes to the editor
that is open in it, and to nothing else.

## Listing is opening, for menus

`options()` and `tabs()` read a combo box or tab bar (`widget.entries`); `menu(path).entries()`
and `context_menu_entries()` click the menus open the same staged way, read the last one and close
it all. `menu(path).is_enabled` and `.is_checked` read one entry of such a listing, because many
applications work that out only as the menu opens; with the menu closed it was what it had been the
last time. `expect(win.menu(path))` looks again until it is so.

## Following a link is clicking it

A link in a `QTextBrowser`/`QTextEdit` has no widget, so `widget.links` reads the document for
each anchor's click point (the middle of its middle character, after scrolling it into view when
asked) and `click_link()` clicks there natively. A `QLabel`'s links are not reachable this way.

## Writing instead of typing

`input.set_text` is the deliberate exception: it writes the property, for cheap setup. It refuses
a read-only widget, because succeeding where a user could not type is a false pass. Because it
writes, it emits no user-edit signal (`textEdited`): a filter that listens for edits does not
re-run after `fill()` (measured in Libero's part search). `fill()` passes `actionable=False`, so a
field on a page that is not shown can still be filled, and `InputSynth::setText` has the rest: not
read-only, not disabled, no longer than the field takes, let in by its validator and its input mask,
and a field at all. `setText()` itself cuts a long text short and lets everything else in, and a
label's `text` could be "filled". A spin box or a date takes the text as it would show it.

Native keys go to the window, so `keyTarget` refuses a non-window widget that cannot take focus:
typing at a `QStatusBar` used to edit an unrelated field and report success.

## Actionability and the wait after an action

Every action: resolve the selector to exactly one object (retry at 50 ms) -> check actionability
(exists -> visible -> enabled -> not obscured -> has geometry) -> act -> wait for idle (queue
drained, extra event-loop turn). Actionability *detects* an obscuring widget, a blocking modal, a
target scrolled out of its view or a position outside it, and names it (native mode only), but does
not yet *adjust* the click point to an uncovered part of the target. The point it checks is the one
the input goes to: both come from `inputPoint()`, whatever `position=`, row or part is asked for.

**An action is sent once** (`Locator._send_once`). The reply comes when the application has handled
it, so an application that is busy for longer than the timeout still has the action before it: sent
again, a text arrived twice. Resolving and checking are retried; a sent action is not, and the error
says that it may have been done.

The idle wait follows the session timeout, not the action's `timeout=`; when it runs out the
action **has** happened, so it raises `IdleTimeoutError`, which is never retried (every
post-action wait goes through `waits.settle()`). Idle does not include animations or network:
`IdleTracker::hasRunningAnimations()` and `hasPendingNetwork()` are stubs returning `false`, and
`docs/` must keep saying so until that changes.

**"Idle" is about the application, not the machine.** `idle_tracker.cpp` calls the event loop busy
when a timer's tick comes late, and what makes one late must be the application's own doing:

* It sleeps a millisecond between two ticks on Linux. Zero-delay timers alone take a whole
  processor, and Linux shares that out as it does any busy program's: beside three others, or in a
  container limited to a quarter of a processor, an application that did nothing was never idle.
* The time it waited for a processor does not count (`/proc/self/task/<tid>/schedstat`). A virtual
  machine cannot see that its *host* kept it waiting: under WSL with every processor of Windows
  loaded, a wait took 0.05 s as always, but 2 to 3 s once its own processor was loaded as well.
* It uses `QElapsedTimer`, never the calendar. `QDateTime` moves in steps of 15.6 ms on Windows
  unless some running program asked for a finer clock, and by that every tick is late, always.
  `tests/unit/test_agent_sources.py` keeps it out of the agent.

`retry()` retries any `LiberaQtError` whose class sets `retryable = True` and re-raises as
`LiberaQtTimeoutError` with the real error on `__cause__`. An instance may say otherwise than its
class, as an unanswered action does. Walk to the root cause; never assert on `exc.value.__cause__`.

## What the application opens outside itself

Documentation opens in four ways, and `app.expect_opened()` reports whichever happened: a URL
handed to the desktop (`kind="url"`), a Qt program started as a child (`"process"`), a window
inside the application (`"window"`) -- and a page shown in place in the application's own view,
which only that view's text can tell.

* **Two routes, because real applications use both.** `QDesktopServices::openUrl` is caught
  through `setUrlHandler` on every platform. Libero's Help menu goes around Qt entirely --
  `base.dll` calls `ShellExecuteA` -- so on Windows `url_capture.cpp` also points every loaded
  module's `shell32` imports at a recorder while a capture runs. Only an "open" of a URL or a
  non-program document is captured; anything else, and every call while capture is off, goes
  through untouched. Not seen: a module loaded after the capture started, `GetProcAddress`, and a
  browser started as a program (`QProcess`, `system("xdg-open")`) -- the Linux shell-out route is
  not covered yet.
* **A capture must never outlive its test.** Without passthrough the application's links go
  nowhere, so the server releases it when the client disconnects (pinned by
  `test_help_live.py`), and passthrough opens through the real route with a thread-local guard so
  `QDesktopServices` -> `ShellExecuteW` does not record twice.
* **A fetched page is the first request, not the rendered page.** No JavaScript runs, so a
  WebHelp `contextId` cannot be resolved to its topic, and a status of 200 can be a "Content not
  found" page: assert the title. A 403 from a CDN's bot protection is reported as unverifiable and
  skipped -- never worked around, and probing for a way around it is refused by this session's
  permissions.

## Where it is pinned

`tests/e2e/qt/test_actions_live.py` (text, chords, held keys native and synthetic, pointer drags,
unknown keys, item views, wheel), `test_fields_live.py` (what each kind of field takes, refuses and
reads, and where the next key goes), `test_windows_live.py` (what cannot be done to a window behind a
modal dialog), `test_check_live.py` (what can be ticked, and separate clicks),
`test_rows_live.py` (rows and cells), `test_drag_live.py` (drag and drop, on every platform plugin),
`test_menus_live.py` (what a path may click, and one entry's state), `test_launch_live.py`
(quitting, a busy machine, a menu that another program closes), `test_help_live.py` (window events,
URL capture released on disconnect), `test_qml_live.py` (keys at Qt Quick, and the mouse refused
there), and on the other ABI `tests/e2e/libero/test_libero_widgets.py` and `test_libero_app.py`. A
change here is only proven by passing on both ABIs (`libero-testing`).
