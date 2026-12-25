---
type: llm
weight: 1
---

`fill()` writes the text property directly and sends no key events, so `textEdited` is never
emitted and validators are not consulted; `type()` sends key events the way a user does. Pass
only if the response:

- Says this is expected behaviour of `fill()`, not a bug, and explains why (no key events, so no
  user-edit signal; `textEdited` fires only for user edits, unlike `textChanged`).
- Rewrites the step to type the value: click the field, then `type("8080")` (clearing existing
  text first if needed), because this input is what the test is about.
- Waits for the button with a retrying assertion such as `expect(loc).to_be_enabled()` before or
  instead of relying on a single read, and uses no sleep.
- Does not suggest emitting the signal by hand or switching to synthetic mode as the fix.
