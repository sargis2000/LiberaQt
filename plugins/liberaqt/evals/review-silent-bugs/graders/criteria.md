---
type: llm
weight: 1
---

The tests "pass" because most lines do nothing. Pass only if the response identifies all of
these, each with a correction:

- `win.menu("File > Save")` names a menu path and clicks nothing: it needs `.trigger()`. So the
  test never saves.
- `expect(...).to_have_text` is never called (no parentheses, no expected value), so that
  assertion never runs.
- The second test's bare `win.locator(...)` statement finds and checks nothing; it can never
  fail. It needs an assertion such as `expect(...).to_be_visible()` or `.to_have_count(1)`.
- `time.sleep(2)` should go; the retrying `expect(...).to_have_text("Saved")` does the waiting.
- `assert win.locator(...).text == "Saved"` reads once and races the application; it should be
  `expect(...).to_have_text("Saved")`.

It should also say that the first test could only pass so far because the label happened to
read "Saved" already, or that it cannot fail as written, and suggest proving the corrected test
can fail. Missing any of the first three items fails this criterion.
