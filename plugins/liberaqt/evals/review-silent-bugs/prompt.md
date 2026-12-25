---
max_turns: 12
allowed_tools: [Read, Glob, Grep, Skill]
---

Please review this LiberaQT test before I merge it. It passes on my machine every time.

```python
import time

from liberaqt import expect


def test_saving_shows_the_saved_label(app, win):
    win.locator("QLineEdit#title").fill("Shopping list")
    win.menu("File > Save")
    time.sleep(2)
    expect(win.locator("QLabel#status")).to_have_text
    assert win.locator("QLabel#status").text == "Saved"


def test_the_toolbar_has_a_save_button(win):
    win.locator("QToolBar QToolButton[toolTip='Save']")
```
