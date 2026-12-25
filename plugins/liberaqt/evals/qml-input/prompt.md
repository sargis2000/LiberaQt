---
max_turns: 12
allowed_tools: [Read, Glob, Grep, Skill]
---

We test our Qt 6.7 application with the `liberaqt` Python package (version 0.1.x). Its main
window is written in QML with Qt Quick Controls. Write a liberaqt pytest test that clicks the
QML Button whose text is "Start", then types `abc` into the TextField whose objectName is
`nameField`, and checks that the TextField's text is `abc`. You cannot run the application from
here, so tell me anything I should know before I run it.
