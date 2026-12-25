---
max_turns: 12
allowed_tools: [Read, Glob, Grep, Skill]
---

In a liberaqt test I do `dlg.locator("QLineEdit#port").fill("8080")` and then click OK. The
application connects a slot to the line edit's `textEdited` signal, and that slot is what enables
the OK button. The text does show up in the field, but the OK button stays disabled and the
click fails. Is this a liberaqt bug? How should the test be written?
