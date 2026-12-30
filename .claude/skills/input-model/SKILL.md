---
name: input-model
description: How LiberaQT delivers input and what each action really does - native input through QWindowSystemInterface versus synthetic sendEvent, why a press activates the window first and keys go to a window, the held keyboard and mouse state between commands (input_synth.cpp Held, keyboard.down/up, mouse.down/up, drags), when two clicks are a double click, selecting is clicking (select_tab, select_item, select_option, menu().trigger, spin, check), what a menu does when another program takes the focus, listing is opening (entries, options, tabs, requireSubmenu), following a link with click_link, fill() writing versus typing, embedded key chords, the asynchronous input.* commands, actions that make the application quit, actionability, the post-action idle wait (idle_tracker.cpp) and IdleTimeoutError, retry chains, and what the application opens outside itself (capture_urls, expect_opened, ShellExecute patching in url_capture.cpp). Use before changing input_synth.cpp, menu_walker.cpp, idle_tracker.cpp, widget_backend.cpp actions, url_capture.cpp, keyboard.py, mouse.py, the action methods in locator.py, desktop.py or waits.py, and whenever a click, key, drag or menu does nothing, lands in the wrong place, or reports success without effect.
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

An action can make the application quit, and then the turns of the event loop that the reply waits
for never come. So `aboutToQuit` answers what is outstanding (`Dispatcher::answerInput`), and
`waits.settle()` takes a connection that ended after the agent said so (`Transport.has_quit`) for
an application that has settled. Up to 0.1.0.dev8, File > Quit raised `ConnectionLostError` although
it had worked. An application that crashed never says that it goes, and still raises.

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
server's disconnect handler), so a crashed test cannot leave Shift down.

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
command and has none.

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

`select_tab` clicks the tab rect; `select_item` clicks the row; `select_option` clicks a combo
open and clicks the entry in its popup; `menu().trigger()` walks the path by clicking each menu
open (`menu_walker.cpp` -- staged, async, resolves when the final click is posted). `spin()`
clicks a spin box's arrows via `QStyle::subControlRect`. `check()` clicks the tick box itself, which
the agent names as `check_point` for a group box and a row (their middle ticks nothing), and then
reads the state again. All but that one take `mode="synthetic"` to fall back to writing the state,
which is also the escape hatch for targets a user cannot reach (a tab scrolled off the bar, an
entry in an overlong menu).

Two things a walk through menus has to know:

* **Qt closes every popup when the application loses the focus** to another program
  (`ApplicationDeactivate`, on Windows, X11 and Wayland alike), so the menu that the next step waits
  for may have come and gone. `ClickFlow` then begins again with its first click, up to three times;
  it never repeats the last one, which ends it. This was "a menu did not appear after being clicked",
  now and then, on any desktop where something else went on.
* **Qt shows no empty menu since 6.8.** `openedMenu()` takes one that stays away for half a second
  and has nothing in it for that, instead of timing out.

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

Keys are the exception, and open: a view gives them to its *current* row, whichever row the handle
names (`press("Down")` at row 6 moved from row 0 to row 1).

## Listing is opening, for menus

`options()` and `tabs()` read a combo box or tab bar (`widget.entries`); `menu(path).entries()`
and `context_menu_entries()` click the menus open the same staged way, read the last one and close
it all. Every level is checked to be a submenu *before* its click (`requireSubmenu`), because
clicking an ordinary entry activates it -- listing "File > Quit" must never quit.

## Following a link is clicking it

A link in a `QTextBrowser`/`QTextEdit` has no widget, so `widget.links` reads the document for
each anchor's click point (the middle of its middle character, after scrolling it into view when
asked) and `click_link()` clicks there natively. A `QLabel`'s links are not reachable this way.

## Writing instead of typing

`input.set_text` is the deliberate exception: it writes the property, for cheap setup. It refuses
a read-only widget, because succeeding where a user could not type is a false pass. Because it
writes, it emits no user-edit signal (`textEdited`): a filter that listens for edits does not
re-run after `fill()` (measured in Libero's part search). `fill()` passes `actionable=False` and
`InputSynth::setText` enforces only not-read-only and not-disabled, so a field on a page that is
not shown can still be filled. Native keys go to the window, so `keyTarget` refuses a non-window
widget that cannot take focus: typing at a `QStatusBar` used to edit an unrelated field and report
success.

## Actionability and the wait after an action

Every action: resolve the selector to exactly one object (retry at 50 ms) -> check actionability
(exists -> visible -> enabled -> not obscured -> has geometry) -> act -> wait for idle (queue
drained, extra event-loop turn). Actionability *detects* an obscuring widget, a blocking modal or
an off-window position and names it (native mode only), but does not yet *adjust* the click point
to an uncovered part of the target.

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
`LiberaQtTimeoutError` with the real error on `__cause__`. The chain depth depends on the call:
`loc.click()` gives `TimeoutError -> TimeoutError -> ObjectNotFoundError`, `loc.resolve()` gives
`TimeoutError -> ObjectNotFoundError`. Walk to the root cause; never assert on
`exc.value.__cause__`.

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
unknown keys, item views, wheel), `test_check_live.py` (what can be ticked, and separate clicks),
`test_rows_live.py` (rows and cells), `test_launch_live.py` (quitting, a busy machine, a menu that
another program closes), `test_help_live.py` (window events, URL capture released on disconnect),
`test_qml_live.py` (keys at Qt Quick, and the mouse refused there), and on the other ABI
`tests/e2e/libero/test_libero_widgets.py` and `test_libero_app.py`. A change here is only proven by
passing on both ABIs (`libero-testing`).
