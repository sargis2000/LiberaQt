# Structuring a LiberaQT suite

A handful of tests can call `win.locator(...)` inline. Past that, the same selectors and the same
five-step navigations repeat in every file, and one renamed button breaks thirty tests. This
page covers the structure that keeps a GUI suite cheap to change.

## Choose the fixture scope deliberately

| Scope | How | Use when |
|---|---|---|
| per test | the plugin's `app` and `win` | tests change state you cannot reliably undo, and the application starts in a few seconds |
| per module | your own `@pytest.fixture(scope="module")` named `app`, built on `liberaqt` | the default for a real suite: one launch per file, tests restore what they change |
| per session | the plugin's `app_session` | read-only tests: inspecting, reading, opening and cancelling |

Whatever the scope, build it on the plugin's `liberaqt` fixture (the `setup` skill has the
template). An application launched any other way gets no failure screenshot or protocol log,
and ignores `--liberaqt-timeout` and `--liberaqt-slowmo`.

pytest runs a module's tests in file order. A test that quits, kills or reconnects to a shared
application must be the last in its module, or take an application of its own.

## Tests that share an application restore what they change

With a shared application, each test starts where the previous one stopped, failures included.

- **Close what you open, in `finally`.** A dialog left open by a failed test turns every later
  test in the module into a `NotActionableError` ("blocked by a modal dialog").
- **Undo settings.** Read the old value, change it, and put it back in `finally`, or use a
  fixture that does it on teardown.
- **New documents go in `tmp_path`.** Never save over a file that exists outside the test.
- **The user's profile is real.** An application that keeps settings in the user profile changes
  them for the person running the suite, and for the next test: `app.close()` lets it save them, as
  quitting does, so it starts next time with the docks and columns this test left. If it accepts a
  settings location (a command-line option or an environment variable; Qt's own `QSettings` honours
  `XDG_CONFIG_HOME` on Linux), point it at a temporary directory in the fixture. On Windows,
  `QSettings` defaults to the registry, which cannot be redirected this way: there, end an
  application whose layout a test changed with `app.kill()`, which leaves it no time to save.
- **Find order dependence early.** Run one test on its own, then its whole file. A test that
  passes only in one of the two depends on its neighbours.
- **After a crash, every later test fails too.** Their `ConnectionLostError` names the test during
  which the application ended, so start with that one. Keys and mouse buttons that a failed test held
  down are let go of by the plugin.

## Page objects: one class per window or dialog

A page object wraps one window and offers what a *user* does there. The tests then read as
scenarios, and a renamed widget is a one-line fix.

```python
from liberaqt import expect
from liberaqt.waits import wait_until


class PreferencesDialog:
    """Edit > Preferences. Each method is one thing a user does in the dialog."""

    TITLE = "Preferences"

    def __init__(self, window):
        self.window = window

    @classmethod
    def open(cls, app, main):
        main.menu("Edit > Preferences...").trigger()
        return cls(app.wait_for_window(title=cls.TITLE, timeout=10))

    @property
    def units(self):
        return self.window.locator("QComboBox#units")

    def choose_units(self, name):
        self.units.select_option(text=name)
        return self

    def apply(self):
        self.window.locator("QPushButton[text='Apply']").click()
        return self

    def close(self):
        self.window.locator("QPushButton[text='Close']").click()
        expect(self.window).to_be_hidden()


def test_metric_units_show_mm_on_the_ruler(app, main):
    prefs = PreferencesDialog.open(app, main)
    try:
        prefs.choose_units("Metric").apply()
    finally:
        prefs.close()
    expect(main.locator("Ruler#horizontal")).to_have_property("unit", "mm")
```

The rules that make page objects hold up:

- **Expose locators, not resolved objects.** A locator is lazy and resolves afresh on every use,
  so a property that returns one is always current. A stored `resolve()` handle, or a `Window`
  kept after its dialog closed, raises `StaleObjectError`.
- **Methods are user intentions** (`choose_units`, `apply`), not widget operations
  (`click_combo`). Return `self`, or the page the action leads to.
- **Assertions stay in the tests.** A page may wait for its own window to be ready. Whether the
  outcome is right is the test's decision.
- **Opening is a class method**, so a test cannot hold a page for a dialog that is not open.
- **Name failures in the user's terms.** When a step's own error would be cryptic ("not found:
  QPushButton#apply"), catch the LiberaQT error in the page and raise one that names the step
  ("Preferences: the Apply button never appeared"), chained with `from exc`.

## Object maps and page objects together

An object map (`objects.yaml`) gives selectors names. Page objects give flows names. Use both
when a suite is large: the page object's locators come from the map, `win.obj("prefs.units")`,
so a selector change is an edit to the YAML. `liberaqt inspect "<exe>" --map objects.yaml`
writes a first draft, and `liberaqt inspect "<exe>" --validate objects.yaml` checks every entry
against the live application, which makes a good CI step after the application is upgraded.
It checks the windows open once the application has started, so an entry for a dialog you have
to open first is reported as `MISSING`; the tests that open that dialog are its check.

## Markers, data and names

- **Register markers** for what cuts across files, such as `slow` or `writes_disk`, in the
  project's pytest configuration. `-m "not slow"` is then the quick run.
- **Parametrize over data, not over navigation.** Ten unit names through one dialog is a
  parametrized test. Ten different dialogs are ten tests.
- **Name a test after what the user sees**: `test_metric_units_show_mm_on_the_ruler`, not
  `test_prefs_2`.
- **Skip with a reason** when something optional is absent (a licence, a plugin, a data file).
  The reason is what `-rs` prints in CI.

## While developing a test

```bash
pytest tests/ui/test_prefs.py::test_metric_units_show_mm_on_the_ruler -v --liberaqt-slowmo 0.5
```

`--liberaqt-slowmo` pauses before every command, so you can watch the test drive the
application. `liberaqt-trace/` holds a screenshot and the last protocol messages of the run that
failed.
