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
