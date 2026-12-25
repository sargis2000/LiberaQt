---
max_turns: 12
allowed_tools: [Read, Glob, Grep, Skill]
---

On Windows, my liberaqt test triggers File > Open... in our Qt 6 application. A file dialog
appears on screen, and `app.windows` lists a window of class `QFileDialog` titled "Open File".
But `dlg.locator("QLineEdit")` finds nothing visible, and no buttons either, so I cannot type the
path or click Open. How do I open a file from the test?
