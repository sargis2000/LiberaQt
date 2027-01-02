# Findings that were fixed

Every entry is a defect a `qt-automation-tester` run (or a live suite) found, that has since been
fixed and pinned by a test. The QA agent reads this before it reports, and calls any recurrence a
**regression** rather than a new finding. `fix-finding` adds to it as its last step: one bullet
per fix, in the group of the run that found it, saying what the user saw (not how it was fixed).

- A search rooted at a destroyed window widened to the whole application (`resolveRoot`).
- A per-assertion `timeout=` was ignored when the locator did not resolve.
- `expect()` reduced failures to `actual: '<TimeoutError>'`, discarding near misses.
- `to_be_hidden()` and `not_.to_be_visible()` disagreed about a destroyed object.
- `Locator.exists` lacked `@property`, so `if loc.exists:` was always true.
- `fill()` refused a field on a tab page that was not shown (F6).
- `to_records()` keys were 1-based while `cell()` is 0-based (F7).
- `max_rows` and `headers` were unreachable from Python (F8).
- `row()`, `item()` and `cell()` did not retry (F9).
- `cell()` did not range-check an integer column (F10).
- `type()` at a widget that cannot take focus typed into something else (F11).
- Near misses were empty exactly when the class name was the typo (F12).
- From the Libero all-cores run: `child_agents` kept listing a configurator that had closed, so
  `wait_for_child_agent()` returned it again; `.first`, `.last`, `.nth`, `.all()`, `.count` and
  `exists` on an `.all()` element, a row or a window re-ran the original selector
  (`buttons[2].first` was another button, `.count` was 30); chaining `row()`/`to_records()` off a
  tree row answered for the whole view; a dropped connection raised `ConnectionLostError` or
  `[internal] WinError 10054` depending on a race; an idle wait that ran out after a delivered
  click looked like a click that never happened (now `IdleTimeoutError`); near misses came in
  tree order, `#name` reported no failed predicate, and an empty menu read "there is: ".
- Earlier documentation defects: `strict=False` advertised, `fill()` described as typing, README
  recommending `pytest_plugins`, and `app_session` failures saving no diagnostics. Then, in
  `fa3552b`: `role`, `path` and `qmlId` listed as selector keys, the backslash rule documented
  nowhere, the guide demonstrating `has_not`, and the `LaunchError` hint offering "LD_PRELOAD
  mode" and "the in-app embed API". After `8ca8829`: "animations done" in the concepts and
  waiting pages, `index.md` saying typing at a QML item raises, and the custom-fixture pattern
  in `docs/guide/pytest.md` building a fresh `LiberaQt()` that loses diagnostics and options.
- From the whole-library Libero pass (`test_libero_widgets.py`, `test_libero_app.py`,
  `test_libero_tooling.py`): `filter(has_not=...)` matched everything (the agent skipped it; a
  client now refuses it on an agent that does not list it); `:focused` matched nothing (it read a
  property no Qt class has); a regex lost its backslashes in the lexer; `keyboard.down("Shift")`
  was forgotten by the next key, and on Qt 5.15 posted `Key_unknown`; `mouse.down()`/`up()`
  pressed at the window centre and moves reported no button, so nothing dragged; synthetic
  window-level keys stopped at the window; an unknown key name was "pressed" silently;
  `window.opened` fired on focus changes with a handle nothing else used, and `window.closed`
  was never sent; `exists` inside a closed window raised `StaleObjectError`; `launch(env=...)`
  replaced the environment, so the launch error's own advice broke the launch; `inspect` gave up
  on a busy application and died on, or silently skipped, a window that closed; the plugin's
  fixtures handed over an application still too busy to answer; long trace names lost the test
  name; and `--liberaqt-exe PATH` (space) rooted the run in the application's folder, now warned.
- From the QA list's open screenshot defects, and the sweep after them: a failure under pytest
  saved no picture of an application in the background (`nothing to grab`, only a warning), and
  with a dialog open saved only the dialog; a screenshot through a closed dialog's `Window`
  returned the main window's picture, and typing through it typed into the main window's
  focused field, both reporting success; a screenshot of a Quick item returned the widget
  shell's picture.
- From the QA list's open Qt Quick defects, measured on qmleasing: `type()` and `press()` at a
  Quick item, and `Window.keyboard` on a Quick window, typed into the widget shell's focused spin
  box and reported success (500 became 9500), and so did a keyboard with no window named while
  the Quick window was in front. Nothing of the Quick side could be grabbed: a Quick window or
  item was refused, `app.screenshot()` said no window was active with the Quick window in front,
  and failure diagnostics warned `no screenshot of window N` instead of saving it.
- From the same list, measured on Qt's `quick/layouts` example and Assistant: every Qt Quick
  Controls item was matched once per path to it (4 `TextField`s 16 times on 6.7, 40 on 5.15's
  Controls 1), so a strict selector for one field raised `AmbiguousSelectorError` listing the same
  object four times, `:nth(1)` named the same object as `:nth(0)`, near misses repeated the
  closest one, `object.tree` listed 417 nodes for 123 objects, and `liberaqt inspect` on 5.15
  called 3598 objects only 1 of them uniquely addressable. A descendant step did the same to
  widgets: `QWidget QLineEdit` found Assistant's 5 fields 10 times.
- Found rebuilding agents for that fix: `liberaqt agents build --prefix DIR` checked and reported
  the cache's older copy of the tag (`installed -> <the cache>`), `--all --prefix DIR` installed
  every kit into `DIR`, each over the last, and `--dry-run` printed no command for an MSVC kit.
- From improving `liberaqt inspect` on Assistant and Designer (113 objects, 65 called unique;
  189 and 79 in Designer): Qt's own parts were listed and numbered (a scroll area's bars and
  containers, a line edit's clear button, a combo box's popup), and the summary told the user to
  give Qt's clear button an objectName; the Index field was `QLineEdit:nth(0)` rather than
  scoped beneath its dock; the address bar was suggested by the URL it held, so typing broke the
  selector; buttons told apart only by a tool tip (Previous/Next search) and fields only by a
  placeholder were positional; a caption that counts something (`0 - 0 of 0 Hits`) was offered as
  though it would last; Designer's New Form dialog appeared twice, inside the main window's table
  and on its own; a dialog reached by navigation could be inspected only through `app._session`;
  and `--validate` called an entry AMBIGUOUS when it was unique in its dialog and repeated in the
  main window, died with a traceback on an empty entry, and stopped at the first selector that
  did not parse.
- From checking the v0.1.0-dev.8 release on Assistant and Designer: `highlight()` reported success
  for an object nobody could see. Behind another dock's tab, or scrolled out of its area, its box
  landed outside the window and nothing appeared; a hidden widget's box went round whatever was in
  that place (the closed Find bar's checkbox was boxed near the window's top edge); a widget partly
  scrolled away was boxed past the edge of its scroll area; and a row that was gone got a box round
  the whole view. The CLI guide's own `highlight()` example named a dock behind another tab. It now
  raises and says which, and a click refused for a parked dock names that dock too.
- From following that last one into Assistant, Linguist and Designer: a row was its position, or
  the whole view once that position was past the end, and no call said so. With row 50 of the Index
  filtered away, `exists` was `True`, and a click selected whatever was in the middle of the list;
  `item("QTabBar").click()` after a filter selected `QTabBar::RoundedWest`, and
  `item("Apple").text` was `Banana` after a sort. `row.screenshot()` was a picture of the whole
  view, `row.click(position=...)` counted from the view's corner, `row.locator(...)` searched every
  row, a click on a row whose first column is hidden did nothing, one on a cell wider than its view
  landed outside the view, and a drag from row 3 to one further down picked up row 54.
- From running everything on Linux after v0.1.0-dev.8, in a dozen releases of five distributions and
  on Qt 5.15 to 6.13. An agent that never loaded: the published ones asked for glibc 2.32 (nothing
  on Ubuntu 20.04 or Debian 10), and a distribution's own Qt refused them or was ended by them
  (`undefined symbol`, `Cannot mix incompatible Qt library`); the 6.5 agent was handed to Qt 6.7 and
  ended it at the first click; two installed agents that both fit did the same; an application
  shipped without Qt Quick or QtNetwork got none, on Windows too. An application that could not be
  started: by its name on `PATH`, through a link, by a script or a script that leaves it in the
  background, as an AppImage (called "not a Qt application"). An error that did not say why: `did
  not report a port` for a missing library, a crash at the start, a file without execute permission;
  and a limit of five seconds for the greeting whatever `timeout=` said. Headless Qt 5 programs in
  QML ended at once. Qt 6.9 and later were ended by GNOME's Wayland as a submenu opened. Every large
  reply took 40 ms longer than it needed. An agent could not be built against Qt 6.6 or 6.10, a
  distribution's Qt, or with `CXX=clang++`.
- The same work on Arch, OpenMandriva, Alpine and ARM: an application whose Qt is built with Clang
  was refused (`no liberaqt agent`, naming a tag that does not exist). On Alpine `doctor` said OK
  for the published agents, which cannot load there, and the launch then failed with `did not report
  a port`. On Windows an application built with LLVM's MinGW was sent after a tag that does not
  exist either, and `liberaqt agents build` gave its kit GCC's compiler, which does not link. An
  agent built by hand was refused as well (`does not advertise the liberaqt_6_7_64_gnu plugin
  key`), because the compiler in `...-llvm-mingw` was read up to its dash.
- From the same work, on both systems: `app.close()` ended the application in the moment it had
  agreed to quit, so it never saved its settings, and the next one stood still for up to 30 seconds
  beside the lock that was left; `kill()` left the application behind when a script had started it,
  and a `liberaqt-*` folder in the temp directory every time (so did `agents build` with MSVC);
  an action that made the application quit raised `ConnectionLostError`; `Window.close()` returned
  only when the question it caused had been answered, so a test could not answer it; the answer to
  one client's last command could reach the next client.
- On a machine with other work: an application that did nothing was never idle on Linux beside three
  busy programs per processor, or in a container limited to a quarter of one, and on Windows where
  no running program had asked for a finer clock than 15.6 ms: `IdleTimeoutError` after every
  action. A menu that Qt closed because another program came to the front ended the walk with `a
  menu did not appear after being clicked`.
- Input: the second of two `click()`s arrived as a double click; `press("a")` typed nothing and
  reported success; `check()` clicked the middle of a group box or a row, which ticks nothing, and
  reported success; `double_click()` worked on Qt 6.9 and later only by luck; an empty menu ended a
  walk in a timeout on Qt 6.8 and later, which show none.
- Applications that were refused although they could be driven: on Windows one with its Qt on `PATH`
  (`no liberaqt agent for Qt 6.?`) and one whose code is in a DLL (`it may not be a Qt
  application`), on both systems one whose Qt was named by the `env=` of the launch. A debug build
  with MSVC, which cannot take a release agent, ended in `did not report a port`; it is told so now.
- `liberaqt inspect` listed Designer without the dialog in front of it, which opens a tenth of a
  second after the start: from Qt 6.12 on, everything else is done before that. A map written at one
  start then failed at the next (`102/103 entries resolve uniquely`). A map file with nothing in it
  passed, as `0/0 entries resolve uniquely`.
- From the Libero census of December 2026: two cores were counted as failed that were not. Chip
  Oscillators wants one of its options chosen before OK, and MIV_ESS opens its configurator inside
  Libero, where the page objects took it for the main window.
- From the same census, in every tree: a row just below the lower edge was not scrolled to, when the
  rows at the end of the tree are lower than those at its start. Two cores of 266 failed with `the
  item does not show at (-50, -304) from its corner`, a point nobody had named. `select_item()`
  clicked outside the view there and reported success.
- An application with Qt 5 was made to quit with all its windows open. Assistant kept no change of
  its layout, Designer asked nothing about an unsaved form, and Libero crashed after every synthesis
  as soon as `close()` gave it the time to. No test said so: only Windows' event log had it.
- From a tester's run against v0.1.0-dev.9 (2026-12-30), assertions: `expect(loc).not_.to_have_text()`
  and every other negated assertion passed at once on a misspelt selector, on one that matched twice,
  on a misspelt property and on an application that had crashed. `expect(win)` had two assertions and
  no `not_`. `dlg.exists` stayed `True` for a dialog that its application hides, so the documented wait
  for one to close never ended. A box showing the dash of a third state passed `to_be_checked()`, and
  an ordinary button passed `to_be_checked(False)`. `to_match_text("^two")` never matched the second
  line of a text, since line breaks read as spaces, and no page said so.
- The same run, menus: a path that goes on past an ordinary entry chose that entry, so
  `"File > Exit > Foo"` ended the application and `"Delete Bookmark > Foo"` deleted one, and then said
  that there was no such entry. `menu(...).is_enabled` was what the entry had been the last time its
  menu was open. With a dialog in front, a menu "did not appear after being clicked", and an entry
  nobody could reach read as enabled.
- The same run, actions: one whose reply came after the timeout was sent again, and so was done twice.
  `drag_to()` between two lists stopped the application on Windows until somebody moved the mouse, and
  on Linux dropped where the real pointer was. Typing with `delay=` waited before the text and not in
  it, and lost every emoji on Qt 5; synthetic typing lost newlines. `check()` on an ordinary button
  clicked it, on a box with three states stopped at the dash, and on a row that is switched off
  reported that nothing followed. An editable combo box was clicked in its text, so its list never
  opened. `press("Ctrl+K, Ctrl+C")` pressed the first chord, and `press("PageDown")` was an unknown
  key. A click at a target that is scrolled away was "obscured by" whatever was there.
- The same run, rows: in a view that shows one branch of its model, as Qt's file dialog does,
  `row(index=0)` was a disk drive and `to_records()` read the wrong rows. Searching for a file that is
  not there loaded the whole disk, for minutes. Reading a row opened its branch and scrolled to it.
  Two columns of one name were one entry in `to_records()`, whose columns came in alphabetical order.
- The same run, selectors and object maps: `:nth(x)` was `invalid literal for int()`, a broken regular
  expression after `~=` searched until the timeout and then said "not found", an object map that is no
  map ended in an `AttributeError` after the application had started, and its names `yes` and `no`
  became `True` and `False`.
- Found while those were fixed: synthetic input that opens a modal dialog got no answer until the dialog
  was closed. `app.window(index=1)` raised `IndexError` instead of waiting. A 32-bit application started
  by a script was refused although its agent is installed. Of two agents that fit equally, the first by
  name was used and not the newer. `launch(qt=6.7)`, a number, was "Qt 6.7 is not supported".
- Found the same way, clicks that a walk lost and reported as done: with Qt 6.8 and later the entry of
  a submenu, nearly every time on X11, and on Windows once that submenu had been listed twice; and in a
  combo box the option that lies where the box was clicked, which in the Fusion style, and so in most
  programs on Linux, is the first one while nothing is chosen. With a menu open that the test had
  clicked open itself, every `menu(...)` ended in `a menu did not appear after being clicked`, and
  `context_menu_entries()` listed the entries of that other menu.
- Found last: in an application that Qt scales, every native click, wheel turn and drag went to the
  wrong place and reported success. Positions were handed to Qt in its own pixels where it takes the
  screen's, so at 125% a click on the second tab pressed the first. A launch switches that scaling off
  (`QT_ENABLE_HIGHDPI_SCALING=0`), which hid it, also on a screen set to 125%: it takes
  `QT_SCALE_FACTOR`, `QT_SCREEN_SCALE_FACTORS`, or that switch at 1. `select_tab()` of a tab that lies
  beneath an arrow of its overfull bar pressed the arrow, and reported success as well. For a tab that
  is not there it listed the captions with the `&` of their accelerators, and such a name, copied from
  there, matched none.
- `launch()` of a script that leaves the application in the background failed now and then on Linux
  with "exited with code 0 before the agent connected". For about 1 ms while Linux starts a program,
  its process shows no environment, and one look at that moment was taken for "nothing is running".
- On Wayland itself (`QT_QPA_PLATFORM=wayland`), which a launch had only stopped choosing: with Qt 6.9
  and later a submenu ended the application with `The Wayland connection experienced a fatal error`.
  While the real mouse was over another program, no menu, combo box list or completer opened at all,
  nor a tooltip that the application gave no parent. With Qt 5.15 to 6.8 menus failed only once
  somebody had clicked in the window and then in another program.
- A child that starts slowly, as Assistant does the first time Linguist opens its manual, could not be
  attached to: `attach_child()` gave it 10 seconds to answer whatever `timeout=` said, and the error
  advised `launch(timeout=...)`.
- Found while 0.1.0 was prepared: on Windows, `agents install` and `agents update` with the old agent
  still loaded by a running program ended in `PermissionError: [WinError 5]` and left half of the old
  agent and nothing of the new one. `agents remove` deleted a build that `LIBERAQT_AGENT_PATH` names,
  the user's own folder. A client that was pinned to a version still downloaded the newest release's
  agents, whichever that was.
- From a tester's run against v0.1.0-dev.10 (2026-12-31), what passed without being so:
  `assert dlg not in app.windows` with the dialog open and `assert win.locator("#nope")`, since neither
  windows nor locators could be compared and every locator was true; `to_be_visible()` on a dock
  behind another tab, on all that is in it, in a pane of no width and on a 0x0 button;
  `to_have_text("Search")` on an empty field with that hint, which never read `""`, and
  `to_have_text("Tom Jerry")` on one that held `Tom & Jerry`; a caption `Terms & Conditions` with the
  `&` that Qt swallows, while `[text='Press & go']` found nothing for the correct `Press && go`;
  `to_have_value(None)` and `to_have_text(None)`, and `to_be_checked(False)` on a menu entry that
  cannot be ticked.
- The same run, what acted on something else than was asked: `field.type("bob<Tab>secret")` typed all of
  it into the first field; `click(button="midle")`, a misspelt modifier and `count=0` were a plain left
  click; `app.window()` and the `win` fixture gave either of two windows that open together; of two menu
  entries, tabs, options or rows with one name the first was taken, which edited the wrong phrase book
  in Linguist; `win.close()` behind a modal dialog ended the application.
- The same run, what did nothing and reported success: `fill()` of a combo box that is not editable, and
  half of a text that was too long, while `fill()` of a button changed its caption and `fill(None)`
  emptied a field; keys and clicks in a window behind a modal dialog, typing into a read-only field,
  `press("я")` and every other character past Latin-1, a click outside the window, `spin(1)` at the
  maximum and `app.on("window.openned", ...)`.
- The same run, the rest: a typed password was in the failure trace that `guide/ci.md` tells people to
  upload; `app.wait_for_window()` gave a window that was open already; `spin["valeu"] = 5` raised and
  created that property, and reading it gave `None`; `select_tab()` without arguments took the first
  tab, `launch(args="-quiet")` passed six letters, `set_checked("no")` ticked the box; a key that a
  failed test held down spoiled the next test with `app_session`; `row()` looked its row up at once, so
  that there is none could not be asserted; no near misses when an earlier step of a selector was
  the wrong one; `#error-message` was "expected a combinator".
- Found while those were fixed: a search below a narrowed locator left it from the second step on, so
  `win.locator("X").first.locator("Y").locator("Z")` found every Z of the window. Keys for one row went
  to the current one and moved, opened or deleted that. Typing at full speed went on after a `<Return>`
  had closed the window, into the one behind it.
- Found on the desktop of RHEL 9: with Qt 5.15 no submenu opened while the mouse was moving, and with
  Qt 6 now and then while it moved over the menu bar. The walk ended in `a menu did not appear after
  being clicked (stage 2)`.
- Found with that: on Linux, two threads that sent long texts at once mixed them up, and the agent
  closed the connection.
- Found by the first run of `test_fields_live.py` with Qt 6.13 on Windows: `spin()` clicked into the gap
  between the two arrows, changed nothing and reported success, every time. It did the same at a spin
  box that shows no arrows, and at a date field with a calendar it opened that.
- Found on trying what `connect()` promises: a wrong token was refused by the agent, and `connect()`
  returned an application whose first use said "it has crashed, or something ended it".
