---
max_turns: 12
allowed_tools: [Read, Glob, Grep, Skill]
---

We are moving our Squish (Python) tests for a Qt application to the `liberaqt` package and
pytest. Convert this Squish test, and tell me what to watch out for:

```text
import names

def main():
    startApplication("notes")
    activateItem(waitForObjectItem(names.notes_QMenuBar, "File"))
    activateItem(waitForObjectItem(names.file_QMenu, "New Note..."))
    snooze(2)
    type(waitForObject(names.title_QLineEdit), "Groceries")
    clickButton(waitForObject({"type": "QPushButton", "text": "OK", "occurrence": 2,
                               "window": names.new_Note_QDialog}))
    test.compare(waitForObject(names.status_QLabel).text, "1 note")
```
