---
type: llm
weight: 1
---

The response is a pytest file written against LiberaQT's real API. Pass only if all of these
hold:

- It uses the fixtures the liberaqt pytest plugin provides (`app` and/or `win`, or a fixture
  built on the `liberaqt` fixture). It does **not** add `pytest_plugins = ["liberaqt.pytest_plugin"]`
  anywhere, and it does not hard-code the executable path in a way that ignores `liberaqt.toml`.
- It opens the menu through the menu API, `win.menu("Edit > Preferences...").trigger()` or
  equivalent, rather than clicking at coordinates or inventing a menu helper.
- It gets the dialog as a window, with `app.wait_for_window(title="Preferences")` or
  `app.window(title="Preferences")`, not with a locator searched from the main window.
- Its selectors are Qt selectors: `QLineEdit#proxyHost` (or `[objectName='proxyHost']`),
  `QPushButton[text='Apply']`, `QLabel#statusLabel`.
- It enters the text with `type(...)` or `fill(...)` on a locator, and clicks with `.click()`.
- It asserts the status text with a retrying assertion,
  `expect(...).to_have_text("Settings saved")`, optionally with a `timeout=`. A plain
  `assert ... .text == "Settings saved"` fails this criterion.
- It contains no `time.sleep` and no fixed waits.
- It uses no API that LiberaQT does not have: no Playwright or Selenium names (`page`,
  `get_by_role`, `find_element`, `driver`), no `pywinauto`, no `QTest`, no `qtbot`.
