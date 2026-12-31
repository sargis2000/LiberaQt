# Waiting and assertions

GUI tests fail intermittently for one reason above all others: they check something before the
application is ready. LiberaQT's answer is that **everything retries by default**, so you should
almost never write a sleep.

Item views retry too, which matters because a view filling from a worker thread is the commonest
asynchronous thing a desktop application does -- and `wait_for_idle()` does *not* cover it, since
the event queue drains while the model is still empty:

```python
tree.row(index=0, timeout=30)          # waits for the model to populate
tree.item("Synthesize", timeout=30)
tree.cell(0, "Status", timeout=30)
```

The one deliberate exception is `Window.menu(path)`, which takes no `timeout=` and does not
retry: a menu is built before it is shown, so a missing entry is a mistake rather than something
to wait for, and failing at once turns a wrong path into a 0.02s error instead of a spent
timeout.

What was done is not done again. When the application does not answer in time, a click has most
likely arrived all the same, so it is not sent a second time: the call raises `TimeoutError`, and
says that the application did not answer.

## `expect` — assertions that retry

```python
from liberaqt import expect

expect(win.locator("QLabel#status")).to_have_text("Ready")
```

That polls until the label says `Ready` or the timeout expires. A plain `assert` reads the value
once, which is a race you will eventually lose.

### Available assertions

| Assertion | Passes when |
|-----------|-------------|
| `to_exist()` | the object resolves |
| `to_be_visible()` | it is visible |
| `to_be_hidden()` | it is not visible, or not there |
| `to_be_enabled()` | it accepts input |
| `to_be_disabled()` | it does not |
| `to_be_checked(checked=True)` | it is ticked, or with `False` it is not |
| `to_be_partially_checked()` | it shows the dash of a third state, which is neither of those |
| `to_have_text("...")` | its text equals exactly |
| `to_contain_text("...")` | its text contains |
| `to_match_text(r"...")` | its text matches a regular expression |
| `to_have_value(v)` | its value equals -- a slider or spin box, **not** a text field |
| `to_have_property("name", v)` | that `Q_PROPERTY` equals |
| `to_have_count(n)` | the selector matches exactly `n` objects |
| `to_have_title("...")` | (windows) the title equals |
| `to_be_active()` | (windows) it is the active window |

A window takes the first ones as well. `expect(dialog).to_be_hidden()` waits for a dialog to close.
A menu entry, `expect(win.menu("Edit > Paste"))`, takes those from `to_exist()` to
`to_be_checked()`; its menu is opened for each look.

### Negation

```python
expect(win.locator("QLabel#status")).not_.to_have_text("Loading")
```

`not_` inverts the assertion **and keeps the retrying**: it waits for the condition to stop being
true, rather than checking once that it is already false.

The object still has to be there. A label that does not exist has no text, so it passes neither
`to_have_text(...)` nor `not_.to_have_text(...)`, and the failure says that nothing was found: a
misspelt selector never passes. For something that should not be there, say so, with
`not_.to_exist()`, `to_be_hidden()` or `to_have_count(0)`.

### Per-assertion timeouts

```python
expect(win.locator("QLabel#status")).to_have_text("Done", timeout=60)
```

Useful when one step is legitimately slow — a build, an export — and you do not want to raise the
timeout for the whole suite.

## Timeouts

```python
with liberaqt(default_timeout=15.0) as lq:      # for everything
    ...

loc.click(timeout=30)                            # for one call
loc.click(timeout=0)                             # exactly one attempt, no retry
```

`timeout=0` is the right choice when you *expect* a failure — probing whether something exists,
or asserting that an action is refused. Without it you wait out the full timeout for a result you
already predicted.

## How a failure surfaces

`retry()` retries any error whose class sets `retryable = True`, and re-raises the last one as
`LiberaQtTimeoutError` with the original on `__cause__`.

!!! warning "A not-found locator surfaces as a *timeout*"
    This is the single most confusing thing for newcomers. To assert on the real problem, look at
    the cause:

    ```python
    import pytest
    from liberaqt import LiberaQtTimeoutError            # (1)!
    from liberaqt.errors import ObjectNotFoundError

    def root_cause(exc):
        while exc.__cause__ is not None:
            exc = exc.__cause__
        return exc

    with pytest.raises(LiberaQtTimeoutError) as excinfo:
        win.locator("QPushButton#nope").click(timeout=1)
    assert isinstance(root_cause(excinfo.value), ObjectNotFoundError)
    ```

    1.  `LiberaQtTimeoutError` is exported from the package root, **not** from `liberaqt.errors`
        -- where the class is named `TimeoutError`, shadowing the builtin.

    Walk the chain to its end, as here, rather than counting its levels.

Errors carry context so you can debug without re-running: the selector, the resolved handle if
there was one, near-miss suggestions, and a one-line remediation hint.

| Exception | Retryable | Means |
|-----------|-----------|-------|
| `ObjectNotFoundError` | yes | nothing matched |
| `AmbiguousSelectorError` | yes | several matched a strict locator |
| `NotActionableError` | yes | found, but not clickable yet |
| `StaleObjectError` | yes | the object was destroyed, or the row is no longer in its view |
| `UnsupportedOperationError` | **no** | the agent does not implement it |
| `InvalidSelectorError` | **no** | the selector does not parse, or its regular expression does not |
| `IdleTimeoutError` | **no** | the action **was performed**, and the application was still busy afterwards |

A non-retryable error fails immediately rather than burning the timeout, which is why an
unimplemented command reports in milliseconds instead of thirty seconds.

!!! note "An action's `timeout=` bounds finding its target, not the wait afterwards"
    The wait for idle after an action follows the session timeout. An action that leaves the
    application busy on purpose -- a click that opens a long-running tool -- raises
    `IdleTimeoutError` when that wait runs out, which is a `LiberaQtTimeoutError` but never
    retried, since the action already happened. Shorten it with `with lq.timeout(3):` around the
    call, and catch `IdleTimeoutError` if busy is what you expect.

## Explicit waits, when you need them

```python
app.wait_for_idle(timeout=30)                    # queue drained; not animations, in 0.1.x
app.wait_for_window(title="Export", timeout=60)
win.wait_for_signal("clicked", timeout=5)
```

`wait_for_idle` is the one to reach for after triggering something long-running. It is what every
action already does internally. Only the application's own work counts: other programs that keep
the machine busy make the wait a little longer, not endless.

## The lower-level helpers

```python
from liberaqt.waits import retry, wait_until

wait_until(lambda: some_condition(), timeout=10)
```

Use these when you are waiting on something LiberaQT cannot see — a file appearing on disk, an
external process finishing.

!!! tip "Watch a directory rather than guessing a duration"
    When driving a tool that writes output, waiting for its output directory to stop changing is
    far more robust than a fixed sleep, and adapts to a slow machine.
