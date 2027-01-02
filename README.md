# LiberaQT

[![PyPI](https://img.shields.io/pypi/v/liberaqt)](https://pypi.org/project/liberaqt/)
[![Python](https://img.shields.io/pypi/pyversions/liberaqt)](https://pypi.org/project/liberaqt/)
[![CI](https://github.com/sargis2000/LiberaQt/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/sargis2000/LiberaQt/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](https://github.com/sargis2000/LiberaQt/blob/main/LICENSE)

Test Qt desktop applications from Python. A test finds real objects instead of pixels, works them
as a user does, and waits by itself until the application is ready.

**[Documentation](https://sargis2000.github.io/LiberaQt/)** ·
**[Your first test](https://sargis2000.github.io/LiberaQt/getting-started/first-test/)** ·
**[Changelog](https://sargis2000.github.io/LiberaQt/CHANGELOG/)**

```python
from liberaqt import liberaqt, expect

with liberaqt() as lq:
    app = lq.launch("./build/myapp")
    win = app.window(title="Login")

    win.locator("QLineEdit#usernameField").fill("sargis")
    win.locator("QLineEdit#passwordField").fill("hunter2")
    win.locator("QPushButton[text='Log in']").click()

    expect(win.locator("QLabel#statusLabel")).to_have_text("Welcome, sargis")
```

No `sleep()`. Every action waits for the object to exist, become visible and become enabled, then
waits for the UI to settle afterwards.

## What it supports

| | |
| --- | --- |
| **Qt** | 5.15, and 6.5 and later, tried up to 6.13 |
| **Systems** | Windows, and Linux on X11, on Wayland desktops and without a screen |
| **Compilers** | MSVC and MinGW on Windows, for 32-bit applications too with Qt 5.15; GCC and Clang on Linux |
| **Python** | 3.11 and later. The client has no dependencies, and needs no Qt |
| **Widgets** | all of them, with menus, tabs, dialogs, rows and cells, drag and drop, and the programs that the application starts |
| **QML** | finding and reading items, typing, screenshots. **No mouse yet** |

It is tested against applications that were written without it in mind: Qt's own tools on
[both systems](https://sargis2000.github.io/LiberaQt/guide/linux/), and Libero SoC, a large
commercial application. The source code of the application is not needed, and nothing in it has to
change. An application that is linked statically with Qt cannot be tested this way.
[What is proven, and what is not](https://sargis2000.github.io/LiberaQt/#what-is-proven-and-what-is-not)
has the details.

## How it works

A small C++ agent is loaded into the application under test through Qt's **generic plugin**
mechanism — a few environment variables, no source changes, no debugger, no elevated privileges.
The agent exposes the live `QObject` tree over a loopback JSON socket; the Python package turns
that into locators, assertions and a pytest plugin.

```
pytest  ──►  liberaqt (Python)  ──JSON/TCP──►  liberaqt agent (in your app)  ──►  QObject tree
```

Because the agent lives inside the process, it can read and write any `Q_PROPERTY`, call any slot,
and deliver real `QEvent`s — none of which accessibility-based tools can do reliably on Qt.

## Install

```bash
pip install "liberaqt[yaml]" pytest      # Python 3.11 or newer; [yaml] is for object maps
liberaqt agents install ./build/myapp    # download the agent this application needs
liberaqt doctor ./build/myapp            # verify the pieces line up
```

The agent is a Qt plugin, so it must match your application's Qt minor version, compiler and
architecture. `agents install` reads all three from the application. Each release carries agents
that serve Qt 5.15 and Qt 6.5 and later, on Linux (gcc) and Windows (MSVC and MinGW). When none of
them fits, `liberaqt agents build` compiles one from a checkout of this repository.

Working on LiberaQT itself instead? `pip install -e ".[dev]"` from a checkout. The
[install guide](https://sargis2000.github.io/LiberaQt/getting-started/install/) covers every form,
including offline installs.

## Selectors

```python
win.locator("QPushButton#okButton")                  # type + objectName
win.locator("QDialog#settings > QPushButton[text='Apply']")
win.locator("QTableView QLineEdit:visible:nth(1)")
win.locator("*[accessibleName^='Volume']:enabled")
win.locator("QListView:has(QLabel[text='Inbox'])")
win.locator("Button[text='Save']")                   # a QML Button, in a Qt Quick window
```

### Finding out what to write

`liberaqt inspect ./app` launches the application and prints a selector for every object in it,
ranked by how well it will age: objectName first, then the caption, then a placeholder, accessible
name or tool tip, then the type, each looked for beneath the nearest ancestor that has a unique
selector before anything is numbered. It never builds one from what a field holds, and leaves out
the scroll bars and buttons Qt builds inside its own widgets. From Qt Assistant:

```
SELECTOR                                TEXT                  STATUS
QDockWidget#IndexWindow                 Index                 unique
IndexWindow QLineEdit                                         unique
QToolButton[toolTip='Previous search']                        unique, hidden
QToolBar#AddressToolBar QLineEdit       qthelp://org.qt-p...  unique, hidden
QHelpSearchResultWidget QLabel          0 - 0 of 0 Hits       unique
QStatusBar QWidget:nth(1)                                     positional (4 of this type)
```

Uniqueness is answered by the same selector engine your tests use, not guessed from the tree, so
`unique` means it; `hidden` marks what is not shown right now, such as a closed menu. Add `-i` to
keep the app open in a REPL, where `print(win.inspect())` lists them again, and a dialog you have
opened is `app.wait_for_window(title=...).inspect()`.

For larger suites, keep selectors in an object map so a UI change is a one-line fix
(`liberaqt inspect ./app --map objects.yaml` writes a first draft to rename):

```yaml
# objects.yaml
login:
  submit: "QPushButton[text='Log in']"
```

```python
win.obj("login.submit").click()
```

Full grammar: [`docs/SELECTORS.md`](https://sargis2000.github.io/LiberaQt/SELECTORS/).

## pytest

The plugin loads itself once the package is installed -- there is nothing to add to a conftest,
and adding `pytest_plugins = ["liberaqt.pytest_plugin"]` registers it twice and aborts pytest.

```python
# test_login.py
def test_login(app):
    win = app.window(title="Login")
    win.obj("login.submit").click()
```

```toml
# liberaqt.toml
[liberaqt]
executable = "build/myapp"        # relative to this file
object_map = "objects.yaml"
headless = true                   # Linux only; --no-liberaqt-headless turns it off
```

On failure the plugin writes a screenshot of every running application and the last protocol
messages to `liberaqt-trace/`, so a red CI run is debuggable without reproducing it locally.

## CLI

```
liberaqt doctor [exe]        environment and ABI check
liberaqt agents list|install|update   the agents on this computer
liberaqt inspect ./app       suggest a selector for every object, and say which are unique
liberaqt inspect ./app -i    same, then drop into a REPL with `app` and `win` bound
liberaqt inspect ./app --map objects.yaml        write an object map of every unique selector
liberaqt inspect ./app --validate objects.yaml   check an object map still resolves
liberaqt docs                serve the documentation locally (needs the [docs] extra)
liberaqt docs build          build it into ./site
liberaqt run tests/          run pytest, with the application to test
```

## Using it with Claude Code

This repository is also a Claude Code plugin marketplace. The plugin teaches Claude to set up,
write, review, fix and migrate LiberaQT tests for your application:

```text
/plugin marketplace add sargis2000/LiberaQt
/plugin install liberaqt@liberaqt
```

It adds five skills: `setup`, `write-tests` (with measured recipes for common Qt widgets and
dialogs), `review-tests` (with a static checker for tests that silently test nothing),
`migrate-tests` (from Squish, pytest-qt or pywinauto) and `troubleshoot`. It also adds four
agents: `explorer`, which returns verified selectors from your running application;
`test-author`, which turns a scenario into tests and proves each one can fail; `test-fixer`,
which diagnoses and repairs a failing or flaky test; and `test-reviewer`, which audits a suite
without changing it. See
[`plugins/liberaqt/README.md`](https://github.com/sargis2000/LiberaQt/blob/main/plugins/liberaqt/README.md).

## Security

The agent is a remote-code-execution surface by design. It binds `127.0.0.1` only, requires a
per-launch token, accepts one client, and stays completely dormant unless `LIBERAQT_TOKEN` is set.
**Never ship the agent plugin in a production build.**
[Security](https://sargis2000.github.io/LiberaQt/SECURITY/) says what else to mind, and how to
report a problem privately.

## Documentation

The [guide](https://sargis2000.github.io/LiberaQt/) is the place to start: installing, a first test,
selectors, actions, waiting, pytest, CI, Linux, and what to do when something fails. It also comes
with the package: `liberaqt docs` shows the pages of the version you have. For how it works inside:

| Document | Contents |
| --- | --- |
| [`docs/ARCHITECTURE.md`](https://sargis2000.github.io/LiberaQt/ARCHITECTURE/) | How the pieces fit together and why |
| [`docs/PROTOCOL.md`](https://sargis2000.github.io/LiberaQt/PROTOCOL/) | Wire protocol v1, full command surface |
| [`docs/SELECTORS.md`](https://sargis2000.github.io/LiberaQt/SELECTORS/) | Selector grammar, matching rules, object maps |
| [`docs/API.md`](https://sargis2000.github.io/LiberaQt/API/) | Python API design |
| [`docs/INJECTION.md`](https://sargis2000.github.io/LiberaQt/INJECTION/) | Ways to get the agent into a process; only the generic plugin is implemented |
| [`docs/ROADMAP.md`](https://sargis2000.github.io/LiberaQt/ROADMAP/) | What comes next, and what 1.0 means |
| [`docs/OPEN_QUESTIONS.md`](https://sargis2000.github.io/LiberaQt/OPEN_QUESTIONS/) | What was decided and why, and what is open |
| [`docs/CONTRIBUTING.md`](https://sargis2000.github.io/LiberaQt/CONTRIBUTING/) | Repo layout, build instructions, house rules |

## Building from source

```bash
pip install -e ".[dev]"
cmake -S agent -B build/agent -DCMAKE_PREFIX_PATH=$QTDIR -DCMAKE_BUILD_TYPE=Release
cmake --build build/agent --parallel
cmake --install build/agent --prefix ~/.cache/liberaqt/agents/qt6.7-linux-x86_64-gcc

pytest tests/unit      # unit tests of the client, no Qt needed
```

## Testing

Tests live in one tree, split by what has to be installed to run them:

```bash
pytest tests/unit          # pure Python -- no Qt, no agent. This is what CI runs.
pytest tests/e2e/qt        # drives Qt's own shipped tools; needs a Qt installation
pytest tests/e2e/libero    # drives Microchip Libero SoC; needs Libero and a 32-bit agent
```

The live suites are opted into **by path**, because they launch real applications and some of
them write projects to disk. `pytest` alone runs only the unit tests; `pytest tests/` collects
the live ones too and deselects them, saying which command would ask for each. A marker is
never consent -- `-m "not slow"` cannot start Libero -- but inside the live tree markers cut
across it: `pytest tests/e2e -m "libero and not writes_disk"`.

A green `tests/unit` says the client's parsing, selectors and error handling are sound. It says
nothing about whether the agent works: that is what `tests/e2e` is for, and it is not run by CI.

There is no sample application here, and deliberately so: a purpose-built sample agrees
with whatever the driver happens to do, while a real application does not. Verify agent changes by
driving a real Qt program yourself, which needs nothing but a matching agent installed:

```python
from liberaqt import liberaqt

with liberaqt() as lq:
    app = lq.launch("/path/to/Qt/6.7.3/gcc_64/bin/assistant")
    win = app.window(title="Qt Assistant")
    print(win.locator("*").count)
```

`liberaqt doctor <exe>` first, to check the binary is injectable and an agent matches its ABI.

## Licence

[Apache-2.0](https://github.com/sargis2000/LiberaQt/blob/main/LICENSE). The published agents use the
open source edition of Qt under the LGPLv3, and
[NOTICE](https://github.com/sargis2000/LiberaQt/blob/main/NOTICE) says what that means for whoever
passes one on. LiberaQT is not made by, nor connected with, The Qt Company. Qt is its trademark.
