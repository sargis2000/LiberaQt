---
name: review-tests
description: Review LiberaQT UI tests for the mistakes that make a GUI suite pass without testing anything, flake, or fail slowly - assertions that never run, locators and menu paths that are never acted on, sleep, assert on a single read, fill() where the input is the behaviour under test, positional selectors, synthetic input without a reason, state leaking between tests that share an application, fixtures that error instead of skip, and the plugin registered twice. Ships a static checker (scripts/lint_liberaqt.py) that finds the mechanical ones in seconds. Use when asked to review, audit, clean up or harden LiberaQT tests, before merging new ones, or when a suite is flaky and nobody knows why.
---

# Reviewing LiberaQT tests

A GUI test can be wrong in a way no run reveals: it passes whatever the application does. Most of
this review is about that. Work in two passes, mechanical first.

## 1. Run the checker

The checker is `scripts/lint_liberaqt.py` in this skill's base directory. It needs only Python
3.11 or newer, not the project's environment:

```bash
python "<this skill's base directory>/scripts/lint_liberaqt.py" tests/
python "<this skill's base directory>/scripts/lint_liberaqt.py" tests/ --strict   # warnings fail too
python "<this skill's base directory>/scripts/lint_liberaqt.py" tests/ --github   # CI annotations
```

It also reads `pytest.ini`, `pyproject.toml`, CI workflow files and object maps (`*.yaml`), so
point it at the project root when those live outside `tests/`. It skips virtualenvs and build
output.

| Code | Severity | Finds |
|---|---|---|
| LQ001 | error | `pytest_plugins = ["liberaqt.pytest_plugin"]`: pytest aborts with the plugin registered twice |
| LQ002 | error | `expect(loc).to_be_visible` with no `()`, a bare `expect(loc)`, a bare `.not_`: the assertion never runs |
| LQ003 | error | `win.menu("File > Save")` with no `.trigger()`: nothing is clicked |
| LQ004 | error | a locator built and never used: it finds and checks nothing |
| LQ005 | error | `app.windows()`: it is a property |
| LQ014 | error | `assert win.locator(...)`, `if loc:`: a locator is no yes or no, and raises `TypeError` |
| LQ006 | warning | `time.sleep` |
| LQ007 | warning | `assert loc.text == ...` and other single reads of `text`, `is_visible`, `is_enabled`, `is_checked`, `value`, `count`, `title`, `is_active`, and of `dlg in app.windows` |
| LQ008 | warning | `LiberaQt()` built inside a test module or conftest, so its applications get no failure diagnostics and ignore the plugin's options |
| LQ011 | warning | an action expected to fail with no `timeout=0`, so the test waits out the whole timeout |
| LQ015 | warning | `loc.click()` and then `loc.wait_for_signal("clicked")`: the signal has come and gone |
| LQ012 | warning | `[qmlId=...]`, `[role=...]`, `[path=...]` in a selector or map: not Qt properties, they match nothing |
| LQ013 | error | `--liberaqt-exe PATH` as two arguments, in config, CI or code |
| LQ009 | note | `mode="synthetic"` or `set_input_mode("synthetic")` with no comment saying why |
| LQ010 | note | `.nth()`, `.first`, `.last` or `:nth()` with no comment saying why the position means something |

Treat the errors as defects, since each one is a line that does not do what it reads as. Fix
warnings unless there is a reason, and a reason gets a comment. A note is satisfied by a comment
on the line or the line above it.

The checker knows nothing about the application, so a clean run is where the review starts.

## 2. Read for what no checker can see

Read each test against these questions. They are in order of how much damage they do.

**Can this test fail?** For each assertion, ask what the application would have to do wrong for
it to go red. Watch for:

- An assertion on something the test itself just wrote: `fill("x")` then `to_have_text("x")`
  proves only that `fill` works.
- A negative assertion that is true before the action as well: "the error label is hidden"
  passes if the action never ran.
- An assertion that is weaker than the scenario, such as `to_contain_text("Saved")` where the
  scenario says "Saved 3 files".
- A test that catches `LiberaQtError` around its own steps.

If you can run the suite, prove it: change one expected value, run, watch it fail, restore.

**Does the action go through the user's path?** `fill()` writes the property: no key events, no
`textEdited`, no validator. When typing *is* the behaviour under test, it must be `type()`. Every
`mode="synthetic"` reaches widgets a user could not (covered, off-screen, hidden tab), so a test
that needs it for its main action no longer proves a user can do it.

**Is every wait waiting for the right thing?** `app.wait_for_idle()` returns when the event
queue is empty, which says nothing about a worker thread, a model filled later, or an animation.
A model filled in the background needs `expect(...)` on the row that the test is about, with a
`timeout=` long enough for it. A file written by the application needs `wait_until(...)`. An action
followed by a read of geometry needs the end state asserted first, because animations are not waited
for. `wait_for_signal()` hears nothing that was sent before it was called.

**Will the selectors survive?** Rank each one: `objectName` is stable; visible text breaks on
translation or rewording; structure breaks on layout; position breaks on anything. List the
fragile ones with the `objectName` the application's developers could add. `.first` and `.nth()`
used to silence an `AmbiguousSelectorError` hide a selector, or a text of a row, that matches more
than intended.

**Do tests that share an application leave it as they found it?** With `app_session` or a
module-scoped fixture, every test inherits the previous test's dialogs, selections, typed text
and preferences. Look for a dialog opened and not closed on failure (use `try`/`finally`), a
setting changed and not restored, and order dependence. Running one test alone and then the whole
file shows it.

**Do the fixtures skip when something is missing?** A fixture that *raises* for a missing
application, licence or file is an error, and `xfail` does not cover it. It must call
`pytest.skip(reason)`. The opposite matters in CI: a whole suite of skips exits 0. Check that CI
passes `--liberaqt-exe=...` explicitly and prints skips with `-rs`.

**Is a known limitation encoded as a pass?** In 0.1.x, mouse input at a QML item and
`app.screenshot()` of an application in the background raise (see the `write-tests` skill's
`references/limitations.md`). A test that asserts such behaviour as expected should say so in its
name or a comment.

**Is the test readable as a scenario?** The name says what the user sees. Repeated selectors
belong in an object map or a page object (`write-tests` → `references/suite-design.md`).

## 3. Report

Lead with the defects (tests that cannot fail, errors from the checker), then flakiness risks,
then maintainability. For each finding give `file:line`, what is wrong, why it matters in one
sentence, and the corrected code. Group repeated findings ("`sleep` in 14 places; the three in
`test_export.py` wait for a file, use `wait_until`"). Say what you did not check, for example
"did not run the suite: no application configured".
