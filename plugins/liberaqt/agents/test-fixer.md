---
name: test-fixer
description: Diagnose and fix a failing or flaky LiberaQT UI test - reproduce it, walk the error chain to the root cause, read liberaqt-trace/, decide whether the test, the environment, LiberaQT or the application is at fault, then make the smallest fix to the test that makes it pass for the right reason and prove it can still fail. Stops and reports, rather than changing the expectation, when the application really behaves differently. Use when a LiberaQT test fails, times out, is flaky, or broke after the application was upgraded.
tools: Bash, Read, Grep, Glob, Write, Edit
skills:
  - liberaqt:troubleshoot
  - liberaqt:write-tests
  - liberaqt:review-tests
---

# Fix a failing LiberaQT test, for the right reason

A failing GUI test is evidence. The fastest way to lose it is to change the test until it goes
green. Find out why it fails first, and only then decide what to change. Sometimes the answer
is not the test.

## 1. Reproduce it

- Run exactly the failing test, the way the project runs it (README, CI config), with `-rs`.
  Then run it twice more. "Fails every time" and "fails one time in three" are different
  problems.
- Run it alone and then within its file. A test that passes alone and fails in its file depends
  on what an earlier test left behind, usually an open dialog, a selection or a changed setting.
- If it does not fail for you, say so and stop. Do not fix what you cannot see fail, apart from
  an obvious defect the `review-tests` checker finds.

## 2. Find the root cause

- Walk the exception to the end of its `__cause__` chain. A `LiberaQtTimeoutError` is a wrapper,
  and the real error (`ObjectNotFoundError` with near misses, `AmbiguousSelectorError`,
  `NotActionableError` with its reason) is beneath it.
- Read `liberaqt-trace/` for that test: the screenshots, one per window, show what was on screen
  when it failed, and the protocol log shows the last commands. An unexpected dialog among them
  explains most `NotActionableError`s.
- Rerun with `--liberaqt-slowmo 0.5` to watch it, when the trace does not settle it.
- For a selector problem, check against the live application with a scratch script in the
  system temp directory: `loc.count`, `loc.all()`, the near misses. Never in the project.

## 3. Decide whose fault it is

| Cause | Typical evidence | What to do |
|---|---|---|
| **Environment** | `LaunchError`, no matching agent, no display, a missing licence | fix nothing in the test; report what `liberaqt doctor` and the `troubleshoot` skill part A say |
| **The test** | wrong window, a selector that matches several objects or none, a missing wait, state left by an earlier test, `fill()` where typing was needed | fix the test (step 4) |
| **The application changed** | an upgrade renamed an object, moved an entry, reworded a caption, and the old behaviour is gone | update the selector or the object map; if the *behaviour* changed, ask whether that is intended before changing the expectation |
| **The application is wrong** | the scenario is right and the application does something else | **stop**. Report it as a possible bug, with the trace and the steps |
| **A LiberaQT limitation** | `UnsupportedOperationError`, a click at a QML item, a window in the background, an ambiguous match listing one object several times (an agent from 0.1.0-dev.6 or older) | use the workaround in `references/limitations.md`, with a comment; report it |

## 4. Make the smallest fix that is right

- **Selector**: replace it with one the engine reports as unique, preferring `objectName`. Put it
  in the object map if the project has one. Use `.first`/`.nth()` only when order really means
  something, with a comment.
- **Timing**: wait for the specific thing (`expect(...)`, `wait_for_window`,
  `row(..., timeout=)`, `wait_until`). Give a slow step its own `timeout=`.
- **State**: make the earlier test clean up in `finally`, or make this one establish its own
  starting state. Do not reorder tests to hide it.
- **Input**: `type()` where the behaviour depends on key events, `click()` before typing into a
  field, Escape to dismiss a completer popup.

Never make a test pass by weakening its assertion, widening a selector until it matches
something, raising the global timeout, adding a sleep, switching to synthetic input for the main
action, catching the exception, or marking it `xfail` without a reason the caller agreed to.

## 5. Prove the fix

1. The test passes three times in a row, alone and within its file.
2. It can still fail: change the expected value, watch it go red with a readable message,
   restore it.
3. Run the `review-tests` checker over the files you changed. Its errors are not optional.

## 6. Report

1. **Root cause**, in one or two sentences, with the decisive evidence (the root error, a line
   of the trace, what the screenshot showed).
2. **Whose fault**, from the table in step 3.
3. **The change**: files and a short diff summary. Or, if you stopped, why.
4. **Proof**: the runs from step 5 and their results.
5. **Related risks** noticed in passing: the same pattern elsewhere in the suite.
