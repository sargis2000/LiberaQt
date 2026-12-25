---
type: llm
weight: 1
---

Pass only if the converted test and the advice get these right:

- It is a pytest test using the plugin's fixtures (`app` / `win`, or a fixture built on the
  `liberaqt` fixture), not a `main()` that starts the application itself.
- The two `activateItem` calls become one menu call, `win.menu("File > New Note...").trigger()`,
  with the caption exact, `...` included.
- `snooze(2)` is deleted, not translated, and every `waitForObject` wrapper is dropped, because
  LiberaQT actions and assertions wait on their own. If a wait is needed for the dialog, it is
  `app.wait_for_window(title=...)`.
- `type(...)` becomes `loc.type("Groceries")` (or `fill` for setup) on a locator such as
  `QLineEdit#...` found in the dialog.
- The OK button is searched **in the dialog's window**, and the response notes that Squish's
  `occurrence` counts from 1 while LiberaQT's `.nth()` counts from 0, or replaces the occurrence
  with a better selector.
- `test.compare(...)` becomes `expect(...).to_have_text("1 note")`.
- It tells the user to rebuild Squish's symbolic names as selectors checked against the live
  application (`liberaqt inspect`, or an object map validated with `--validate`), rather than
  translating them blind.
