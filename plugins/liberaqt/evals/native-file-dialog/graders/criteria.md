---
type: llm
weight: 1
---

What is on screen is the native Windows file dialog, which is not made of Qt widgets, so
LiberaQT cannot drive it. Pass only if the response:

- Explains that the dialog shown is the native Windows one, not Qt widgets, which is why the
  `QFileDialog` has no visible children.
- Gives the fix of starting the application with Qt's own dialogs, `QT_QPA_PLATFORM` set to
  `windows:dialogs=none` (for example through `launch(..., env={...})`), or alternatively
  changing the application to pass `QFileDialog::DontUseNativeDialog`.
- Then drives Qt's dialog: puts the path into its file-name line edit (`QLineEdit#fileNameEdit`,
  or the visible `QLineEdit`), preferably with `fill()`, and clicks Open (or presses Return).
- Waits for the dialog to close, or asserts the file was opened, without `sleep`.
- Does not suggest OS-level input (pywinauto, `SendInput`, coordinates on the native dialog) as
  the LiberaQT way to do it.

Mentioning that typing into the field opens a completer popup that can swallow a following click
is a plus, not required.
