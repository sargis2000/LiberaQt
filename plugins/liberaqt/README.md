# LiberaQT for Claude Code

A [Claude Code](https://claude.com/claude-code) plugin that teaches Claude to write, run and
debug [LiberaQT](https://github.com/sargis2000/LiberaQt) UI tests for your Qt application.

## Install

```text
/plugin marketplace add sargis2000/LiberaQt
/plugin install liberaqt@liberaqt
```

The plugin teaches Claude to use LiberaQT; it does not install it. You still need the package in the
environment your tests run in (`pip install "liberaqt[yaml]" pytest`), and an agent that fits your
application (`liberaqt agents install "<your app>"`). Run `liberaqt doctor "<your app>"` to check.

## What it adds

Skills load on their own when the work calls for them. You can also start one by name, such as
`/liberaqt:setup`. Agents work in a context of their own, so a 30 KB object tree or a long test
log never fills your conversation.

| Component | Kind | What it does |
|---|---|---|
| `liberaqt:setup` | skill | Takes a project from no LiberaQT tests to a first green one: package, agent, `doctor`, `liberaqt.toml` at the right rootdir, a module-scoped fixture that skips cleanly, a smoke test proved able to fail, then an object map and CI if wanted |
| `liberaqt:write-tests` | skill | How to write reliable tests: the look, write, run, read-the-failure loop, selector choice, `expect` instead of `assert`, fixtures, native versus synthetic input. Its references list every public call, the measured limitations of 0.1.x, **recipes** for message boxes, file dialogs, menus, item views, wizards, tooltips, child processes and help links, and **suite design** (page objects, fixture scopes, shared-application hygiene) |
| `liberaqt:review-tests` | skill | Reviews a suite for tests that cannot fail, flakiness and fragile selectors, and ships a static checker, `scripts/lint_liberaqt.py`: assertions missing their `()`, menu paths never triggered, unused locators, `sleep`, single-read `assert`s, `--liberaqt-exe` split from its value, and more. Exits non-zero on errors, and prints GitHub annotations with `--github` |
| `liberaqt:migrate-tests` | skill | Ports a Squish, pytest-qt or pywinauto suite: call-by-call tables, object names rebuilt as verified selectors, and what has no equivalent |
| `liberaqt:troubleshoot` | skill | Diagnoses an agent that never attaches, and every LiberaQT error type, in order |
| `liberaqt:explorer` | agent | Launches your application, explores it, and returns verified selectors or a measured answer |
| `liberaqt:test-author` | agent | Turns a plain-language scenario into tests that follow your project's conventions, runs them until they are green, proves each can fail, and runs the checker |
| `liberaqt:test-fixer` | agent | Reproduces a failing or flaky test, finds the root cause, decides whether the test, the environment or the application is at fault, and makes the smallest fix that is right. Stops and reports instead of changing an expectation to match a bug |
| `liberaqt:test-reviewer` | agent | Reviews a suite or a change without editing it, and reports defects, flakiness risks and fragile selectors with `file:line` and the corrected code |

Things to ask for:

- "Set up LiberaQT tests for `C:/Program Files/MyApp/myapp.exe`."
- "Get me selectors for the fields in the Preferences dialog."
- "Write a test that switching units to metric changes the ruler to mm."
- "`test_export` fails about one run in three. Fix it."
- "Review the tests in `tests/ui` before I merge them."
- "Port our Squish suite in `squish/suite_main` to LiberaQT."
- "`launch()` says the agent did not report a port."

The checker runs with any Python 3.11 or newer, in a terminal or in CI:

```bash
python <plugin>/skills/review-tests/scripts/lint_liberaqt.py tests/ --github
```

## Versions

The plugin describes one LiberaQT release line, and its version follows the library's. If you
pin LiberaQT to an older version, Claude is told to treat the installed package as the authority
whenever the two disagree.

Every API name in the plugin is checked against the library by
`tests/unit/test_claude_plugin.py`, so a renamed method fails LiberaQT's own CI.
