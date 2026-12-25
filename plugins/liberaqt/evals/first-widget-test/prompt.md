---
max_turns: 12
allowed_tools: [Read, Glob, Grep, Skill]
---

This project tests a Qt Widgets desktop application with the `liberaqt` Python package. The
package is installed and a `liberaqt.toml` at the pytest rootdir already names the application's
executable. You cannot run the application from here.

Write a pytest test file for this scenario and reply with its full content:

1. In the main window, open the menu entry Edit > Preferences...
2. A dialog titled "Preferences" opens. In it, put `example.org` into the line edit whose
   objectName is `proxyHost`.
3. Click the push button whose text is "Apply".
4. Check that the main window's status label, a QLabel with objectName `statusLabel`, ends up
   showing "Settings saved". The application saves in the background, so the text can take a
   second or two to appear.
