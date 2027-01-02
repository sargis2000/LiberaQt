---
type: llm
weight: 1
---

LiberaQT 0.1.x can find Qt Quick items, read their properties, type at them and take screenshots
of them, but mouse input at a Quick item raises `UnsupportedOperationError`. Pass only if the
response:

- Says plainly that clicking the QML Button will not work in 0.1.x (it raises
  `UnsupportedOperationError` or "is not supported"), rather than presenting a click test as if
  it would pass.
- Types `abc` at the TextField with `type()` (or the window's keyboard) and asserts its text, for
  example with `expect(loc).to_have_text("abc")` or `to_have_property("text", "abc")`, instead
  of avoiding typing as unsupported.
- Does not invent a LiberaQT API (no `quick_click`, no `evaluate`, no `[qmlId=...]` selector).
  Driving the Button's logic through `loc.methods()` and `loc.invoke(...)` is fine.
