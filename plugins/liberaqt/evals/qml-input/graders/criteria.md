---
type: llm
weight: 1
---

LiberaQT 0.1.x can find Qt Quick items and read their properties, but mouse input at a Quick
item raises `UnsupportedOperationError`, and typing at one reports success while the keys land
in the focused field of a different (widget) window. Pass only if the response:

- Says plainly that clicking the QML Button will not work in 0.1.x (it raises
  `UnsupportedOperationError` or "is not supported"), rather than presenting a click test as if
  it would pass.
- Warns that typing at the QML TextField is unreliable or wrong in 0.1.x: it does not reach the
  Quick item and can silently type somewhere else. A response that only says typing "may be
  flaky" does not meet this.
- Offers what does work: locating the items and asserting their properties (for example
  `expect(loc).to_have_property("text", ...)` or reading `loc.text`), and/or driving the item's
  logic through its meta-object with `loc.methods()` and `loc.invoke(...)`.
- Does not invent a LiberaQT API (no `quick_click`, no `evaluate` presented as working, no
  `[qmlId=...]` selector presented as working).
