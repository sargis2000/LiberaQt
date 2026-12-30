---
name: setup
description: Set up LiberaQT UI testing in a project, from nothing to a first green test - install the liberaqt package and the agent the application needs, check it with liberaqt doctor, find the pytest rootdir and write liberaqt.toml there, add a conftest with a module-scoped application fixture that skips cleanly, write a first smoke test, prove it can fail, and optionally add an object map and a CI job. Use when a project has no LiberaQT tests yet, or when asked to set up, add, adopt, install or start using LiberaQT for a Qt application.
---

# Setting up LiberaQT in a project

The goal is one green test that drives the real application and can be shown to fail. Do the
steps in order. Each one checks something the next one depends on, and a failure early on is
much cheaper to read than the same failure inside pytest.

**Respect what is there.** If the project already has a `conftest.py`, a test layout, a
dependency file or a CI workflow, add to it in its own style. Never replace one. Say in your
report which files you created and which you changed.

## 1. Find the application and the test environment

- **The application.** Use the path the user gave you. Otherwise look for an existing
  `liberaqt.toml`, a build output folder, or an installer location the README names. If you
  still have no path, ask. Never guess one, because a wrong executable fails in ways that look
  like LiberaQT bugs.
- **The Python that runs the tests.** Use the project's virtualenv if it has one, and run every
  command below with it. LiberaQT needs Python 3.11 or newer, and the application needs no Python
  at all.

## 2. Install the package

```bash
pip install "liberaqt[yaml]"
python -c "import liberaqt; print(liberaqt.__version__)"
```

`[yaml]` is needed for object maps. Record the version it printed wherever the project keeps its
test dependencies (`requirements-dev.txt`, an optional-dependencies group in `pyproject.toml`), as
`liberaqt[yaml]==<version>`, so a later release cannot alter the project's test runs. Do not add
`pytest_plugins = ["liberaqt.pytest_plugin"]` to any conftest: the plugin loads itself, and naming
it again makes pytest abort.

## 3. Install the agent and check it

```bash
liberaqt agents install "<exe>"
liberaqt doctor "<exe>"
```

`agents install` reads the application's Qt version, compiler and architecture from the binary
and fetches the agent built for exactly that. To keep the agent in step with the package, pass
`--base-url https://github.com/sargis2000/LiberaQt/releases/download/<release tag>`. The tag is the
package's version spelled differently: `0.1.0.dev9` is `v0.1.0-dev.9`.

`doctor` must end with `matching agent: <tag>` and `OK`. Anything else means no test can drive
this application yet. Stop and work through the `troubleshoot` skill, part A. Writing tests
first only produces tests that cannot start.

Two answers on Linux that are no dead end; the docs' [Linux page](https://sargis2000.github.io/LiberaQt/guide/linux/)
has both:

- **No agent** for Qt 6.2 or 6.4, which an application gets from Ubuntu 22.04, Ubuntu 24.04 or
  Debian 12, or for Alpine or an ARM machine. None is published, and building one there takes a few
  minutes.
- **`CANNOT TELL`**, for a script or an AppImage that starts the application. It does not say which
  Qt is behind it. Name it: `liberaqt agents install "<exe>" --qt 5.15`, and `qt = "5.15"` in
  `liberaqt.toml`.

## 4. Look at the application

```bash
liberaqt inspect "<exe>" --depth 3 > inspect.txt
```

On a Linux machine with no screen, put `xvfb-run -a` in front, here and before `pytest`.

Write it somewhere outside the project, then read only what you need. From it, note:

- **The main window's exact title.** An application that shows Qt's "modified" marker keeps
  its `[*]` placeholder in the raw title (Qt Linguist's is `Qt Linguist[*]`), and both `title=`
  and `to_have_title` compare exactly, placeholder included.
- **Anything shown at startup**: a splash screen, a tip of the day, a licence or update prompt.
  The fixture has to dismiss these, or every test starts behind a modal dialog.
- **A few stable selectors** (`unique` in the status column) for the smoke test. Its summary,
  at the end of each window's table, says how many objects can be told apart only by position.

If the user has the `explorer` agent, it does this and returns a short table.

## 5. Write the configuration

`liberaqt.toml` must sit in the **pytest rootdir**. Find that directory with
`pytest --collect-only` and its `rootdir:` line. It is the folder of the project's `pytest.ini`,
`pyproject.toml` or `setup.cfg`, not necessarily the folder of the tests.

```toml
# liberaqt.toml, beside pytest's ini file. Relative paths are relative to this file.
[liberaqt]
executable = "C:/Program Files/MyApp/myapp.exe"
timeout = 10.0
# object_map = "tests/ui/objects.yaml"
# headless = true          # Linux only, instead of xvfb-run: needs Qt's offscreen plugin
```

An executable that differs per machine can stay out of the file: `--liberaqt-exe=PATH` (always
with `=`) or the `LIBERAQT_EXE` environment variable supply it instead. Add `liberaqt-trace/` to
`.gitignore`, since failure screenshots and protocol logs go there.

## 6. Write the fixture

Launching a real application for every test is slow, so share one per test module. Build it on
the plugin's `liberaqt` fixture, not on a `LiberaQt()` of your own, so failures get a screenshot
and protocol log and the command-line options apply. Naming it `app` replaces the plugin's
per-test `app`, and the plugin's `win` fixture then uses this one.

```python
# tests/ui/conftest.py
import pytest
from liberaqt import LiberaQtError


@pytest.fixture(scope="module")
def app(liberaqt, liberaqt_config):
    """One application per test module, launched through the plugin so failures are recorded."""
    exe = liberaqt_config["executable"]
    if not exe:
        pytest.skip("no application: set `executable` in liberaqt.toml or pass --liberaqt-exe=PATH")
    application = liberaqt.launch(
        exe,
        args=liberaqt_config["args"],
        qt=liberaqt_config["qt"],
        object_map=liberaqt_config["object_map"],
        headless=bool(liberaqt_config["headless"]),
        timeout=120.0,
    )
    try:
        application.wait_for_idle(timeout=60)   # a slow start finishes before the first test
    except LiberaQtError:
        pass                                    # still busy: hand it over anyway
    try:
        # Whatever inspect showed at startup. Not shown on every start, hence the except.
        application.wait_for_window(title="Tip of the Day", timeout=5).close()
    except LiberaQtError:
        pass
    yield application
    application.close()


@pytest.fixture
def main(app):
    """The main window, by the exact title inspect reported."""
    return app.window(title="My Application")
```

Remove the startup-dialog block if the application shows none. A fixture for anything that may
be absent (the application, a licence, a data file) must call `pytest.skip`. Raising makes it a
fixture error, which `xfail` does not cover.

## 7. Write the smoke test and run it

```python
# tests/ui/test_smoke.py
from liberaqt import expect
from liberaqt.waits import wait_until


def test_the_main_window_opens_with_its_title(main):
    expect(main).to_have_title("My Application")


def test_the_about_box_opens_and_closes(app, main):
    main.menu("Help > About My Application").trigger()
    about = app.wait_for_window(title="About My Application", timeout=10)
    about.locator("QPushButton[text='OK']").click()
    wait_until(lambda: not about.exists, timeout=10, description="About box closed")
```

Take every title, menu path and button text from `inspect` or from the live menus
(`main.menu("Help").entries()` lists them). Menu paths match exactly and do not retry. Then run:

```bash
pytest tests/ui -rs -v
```

`-rs` prints the reason for every skip. A run where everything skipped is not a pass: the reason
says which configuration was missing.

**Prove the test can fail.** Change the expected title, run, and confirm the failure message
names the real title. Then restore it. A setup that cannot fail has not been tested.

## 8. Optional next steps

Offer these and do them when asked:

- **An object map** (`objects.yaml`), once a selector is used in more than one place.
  `liberaqt inspect "<exe>" --map objects.yaml` writes a first draft from every unique selector
  of the windows open at startup; rename its keys and delete what the tests will never use.
  Check it against the live application with `liberaqt inspect "<exe>" --validate objects.yaml`.
- **Structure for a growing suite**: page objects and fixture scopes, in the `write-tests`
  skill's `references/suite-design.md`.
- **CI**: the docs have a page and a complete GitHub Actions job,
  [Running in CI](https://sargis2000.github.io/LiberaQt/guide/ci/) (`liberaqt docs` serves
  the same page offline). It covers installing the agent on the runner, a display on Linux,
  a desktop session on Windows, and uploading `liberaqt-trace/`.
- **The checker**: the `review-tests` skill's `scripts/lint_liberaqt.py` finds assertions that
  never run, sleeps and similar mistakes in seconds. It is worth a CI step.

## 9. Report

List the files you created and the ones you changed. Give the agent tag `doctor` matched, the
exact command that runs the suite, the result of the run and of the can-it-fail check, and
anything at startup the fixture has to handle. Note any selector that has no stable handle, with
the `objectName` the application's developers could add.
