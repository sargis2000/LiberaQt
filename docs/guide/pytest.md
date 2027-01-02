# Running under pytest

The pytest plugin loads automatically once the package is installed — it registers a `pytest11`
entry point. pytest itself is installed separately, in version 7.0 or newer: LiberaQT also works in a
script without it.

!!! danger "Do not add `pytest_plugins = ["liberaqt.pytest_plugin"]` to a conftest"
    That registers the module twice and pytest aborts. Declare it only when running against a
    source checkout that is *not* pip-installed.

## Configuration

Put defaults in `liberaqt.toml` at your rootdir, so tests do not hard-code paths:

```toml title="liberaqt.toml"
[liberaqt]
executable = "C:/Qt/6.7.3/mingw_64/bin/assistant.exe"
args = ["-quiet"]                  # passed to the application
object_map = "objects.yaml"        # enables win.obj("section.name")
qt = "6.7"
timeout = 10.0
input_mode = "native"
headless = false                   # true is Linux-only: offscreen QPA
```

A relative `executable` or `object_map` is relative to `liberaqt.toml`, so a checked-in config
works from any directory. An unknown key, or a `[tool.liberaqt]` section written out of pyproject
habit, is reported as a warning rather than ignored.

The command line always wins, so CI can shorten a checked-in timeout without editing the file.
Not every setting has every source:

| Setting | Command line | `liberaqt.toml` | Environment | Default |
|---------|--------------|-----------------|-------------|---------|
| executable | `--liberaqt-exe` | `executable` | `LIBERAQT_EXE` | none -- tests skip |
| timeout | `--liberaqt-timeout` | `timeout` | | 5.0 |
| headless | `--liberaqt-headless` / `--no-liberaqt-headless` | `headless` | | false |
| input mode | `--liberaqt-input-mode` | `input_mode` | | native |
| Qt version | `--liberaqt-qt` | `qt` | | detected |
| arguments | | `args` | | none |
| object map | | `object_map` | | none |
| slow motion | `--liberaqt-slowmo` | | | 0 |
| protocol trace | `--liberaqt-trace` | | | off |

## Fixtures

| Fixture | Scope | What it is |
|---------|-------|------------|
| `app` | function | a freshly launched `Application` |
| `app_session` | session | one `Application` shared by the whole run |
| `win` | function | the main window of a fresh `app` |
| `liberaqt` | session | the `LiberaQt` entry point itself |
| `liberaqt_config` | session | the merged settings; every key present, `None` when unset |

!!! warning "`win` launches its own application"
    `win` is built on `app`, so asking for `win` alongside `app_session` starts a *second*
    process. With `app_session`, take the window from it: `app_session.window()`.

!!! warning "What one test leaves behind, the next one finds"
    `app_session` is one application for the whole run. A dialog that a failed test left open blocks
    the window behind it in every test that follows, and after a crash all of them fail. The error
    then names the test during which the application ended. Close in a fixture's teardown what a test
    may leave open, or use `app`, which starts afresh for each test. Keys and mouse buttons still
    held down at the end of a test are let go of in either case.

```python
def test_the_window_opens(win):
    expect(win.locator("CentralWidget")).to_be_visible()


def test_a_dock_is_present(app):
    win = app.window(title="Qt Assistant")
    expect(win.locator("QDockWidget#IndexWindow")).to_exist()
```

LiberaQT carries its types. Name those of the fixtures in a test, and your editor completes every
call in it, while a type checker finds a misspelt one before the application has started:

```python
from liberaqt import Application, Window, expect


def test_the_index_is_listed(app: Application, win: Window) -> None:
    expect(win.locator("QDockWidget#IndexWindow")).to_exist()
    assert win in app.windows
```

!!! note "`Window` does not know its `Application`"
    There is no `win.app`. Keep both fixtures when you need the application later — for
    `app.capabilities`, or to reach a second window.

!!! note "These are built around a *single* configured executable"
    That is a deliberate limit, not an oversight. A suite that drives several different
    applications in one session builds its own fixtures on the `liberaqt` fixture, which
    launches any executable: see [Writing your own fixtures](#writing-your-own-fixtures).

## Command-line options

| Option | Effect |
|--------|--------|
| `--liberaqt-exe=PATH` | the application to launch; write it with `=` (see below) |
| `--liberaqt-qt 6.7` | force a Qt version instead of detecting it |
| `--liberaqt-headless` / `--no-liberaqt-headless` | offscreen QPA platform (Linux only), either way |
| `--liberaqt-slowmo 0.5` | sleep before each command, to watch a test run |
| `--liberaqt-timeout 10` | default action timeout |
| `--liberaqt-trace` | log every protocol message |
| `--liberaqt-input-mode native\|synthetic` | how input reaches the application |

```bash
pytest -v --liberaqt-exe="C:/Qt/6.7.3/mingw_64/bin/assistant.exe" --liberaqt-slowmo 0.3
```

!!! warning "Join `--liberaqt-exe` and its value with `=`"
    pytest chooses its root directory before it loads plugins, so at that moment
    `--liberaqt-exe` is an option it does not know, and in `--liberaqt-exe C:/vendor/app.exe`
    it takes the path for a test path. The run is then rooted in the application's folder:
    `liberaqt-trace/` is written there, and your ini file and `liberaqt.toml` are looked for
    there too. `--liberaqt-exe=C:/vendor/app.exe` is one argument, and nothing is misread.
    The plugin warns when it sees the separate form.

`--liberaqt-slowmo` is the one to reach for when a test fails and you cannot see why: it slows
every command enough to watch.

## Failure diagnostics

A failing test prints its own lines and the reason, and leaves out the functions of LiberaQT that
lie between them. `pytest --full-trace` prints those as well.

The plugin also writes to `liberaqt-trace/` under the rootdir:

- a **screenshot** of each of the application's windows at the moment of failure;
- the **last protocol messages** exchanged.

That is usually enough to tell "the selector matched nothing" from "the click landed on the wrong
thing" without re-running.

It captures **every application still running** when the test body fails -- the one `app`
launched, the one `app_session` shares, and any other process the test started -- and it does so
before any fixture tears down, so the screenshot shows the state that failed. With more than one
application running, each file name carries the process id.

Each window is grabbed by itself, so an application in the background still gets its pictures,
and a dialog that was open is saved beside the window behind it. One window is saved as
`<test>.png`, several as `<test>.window1.png`, `<test>.window2.png`, and so on. A window the agent
cannot grab is named in a `liberaqt: no screenshot of window N ...` warning with the reason, and
the rest are still saved.

Files are named from the full test id, made safe for every filesystem, so two tests with the same
name in different files cannot overwrite each other, and a parametrize id containing a Windows
path cannot turn into something no directory listing shows. The folder is cleared at the start
of each run, so what is in it always belongs to the run that just finished.

The folder is meant to be uploaded as a CI artifact, so two things are left out of the protocol log:
the authentication token of the launch, and the text typed or filled into a password field. When
typing fails, its text is left out as well, because nothing says then which field it was for. The
arguments of `invoke()` are written as they are, and the pictures show what the application showed.

## Writing your own fixtures

For anything the built-ins do not cover, build on the `liberaqt` fixture. It is the session's
driver and launches any executable, and an application launched through it gets the failure
diagnostics above and honours `--liberaqt-timeout`, `--liberaqt-slowmo` and
`--liberaqt-input-mode`:

```python
import pytest
from liberaqt import LiberaQtError

@pytest.fixture(scope="module")
def configured_app(liberaqt):
    app = liberaqt.launch(EXE, timeout=240.0, object_map="objects.yaml")
    try:
        app.wait_for_window(title="Update", timeout=30).obj("startup.dismiss").click()
    except LiberaQtError:
        pass                       # the prompt does not always appear
    yield app
    app.close()
```

A fixture that constructs its own `LiberaQt()` also works, but the plugin cannot see it: a
failure leaves nothing in `liberaqt-trace/`, and none of the command-line options apply. For a
slow application, raise the default with `timeout = 20.0` in `liberaqt.toml` rather than in code.

!!! warning "A fixture *error* escapes an `xfail` marker"
    Only call-phase failures are covered by `xfail`. A fixture that raises will fail the test
    regardless, so fixtures for optional or unbuilt artifacts must `pytest.skip` instead of
    raising.

## Structuring a suite

Two suites with different jobs works well, and is what this project does for itself:

- **Unit tests** that need no Qt at all — selector parsing, error mapping, configuration. These
  run in CI on every push and are fast.
- **End-to-end tests** that drive real applications. These need the application installed, so they
  `pytest.skip` cleanly when it is absent, and they are where agent bugs are actually found.

!!! tip "Drive software that has never heard of your test framework"
    A purpose-built sample application agrees with whatever your driver happens to do. Every
    serious bug in this project was found against third-party software and none against a toy.
