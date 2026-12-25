---
max_turns: 12
allowed_tools: [Read, Glob, Grep, Skill]
---

My liberaqt test does `win.locator("QPushButton").click()` on a dialog that has exactly one
QPushButton I can see, an "OK" button. It fails after the full timeout with
`LiberaQtTimeoutError`. The selector looks right to me, so I am planning to raise the timeout to
60 seconds and add a short sleep before the click. Is that the right fix? If not, what is going
on and what should I do instead?
