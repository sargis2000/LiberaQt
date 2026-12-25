---
type: llm
weight: 1
---

In LiberaQT a retried failure surfaces as `LiberaQtTimeoutError` with the real error on
`__cause__`, and a bare type selector often matches more objects than are visible, because type
matching includes subclasses and locators are strict. Pass only if the response:

- Advises against the sleep and the longer timeout as the fix.
- Says the real error is attached to the timeout as `__cause__` (possibly more than one level
  down) and tells the user to walk the chain, or to look at the error message and near misses,
  before changing anything.
- Names ambiguity as the likely cause: `QPushButton` can match several buttons (hidden ones,
  subclasses, buttons inside other widgets), and a strict locator raises
  `AmbiguousSelectorError` rather than picking one.
- Suggests narrowing the selector, for example with an objectName, `[text='OK']`, the exact-class
  form `QPushButton!`, or scoping under a parent, and treats `.first` / `.nth()` as a last resort
  for when order really means something.
- Does not invent API that LiberaQT lacks.
