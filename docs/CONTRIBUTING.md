# Contributing

## Layout

```
liberaqt/
├── src/liberaqt/        Python client (pure Python, no Qt dependency)
├── agent/               C++ Qt agent (CMake)
├── docs/                Documentation, and the mkdocs source for the published site
└── tests/
    ├── unit/            Client tests. No Qt, no agent. What CI runs.
    └── e2e/
        ├── qt/          Drives Qt's own shipped tools
        └── libero/      Drives Microchip Libero SoC
```

Tests are split by **what has to be installed** to run them, because that is the axis you point
pytest at. Everything else -- `writes_disk`, `slow` -- is a marker, so it can cut across the
tree instead of fragmenting it.

## Building the agent

```bash
cmake -S agent -B build/agent -DCMAKE_PREFIX_PATH=$QTDIR -DCMAKE_BUILD_TYPE=Release
cmake --build build/agent --parallel
cmake --install build/agent --prefix ~/.cache/liberaqt/agents/qt6.7-linux-x86_64-gcc
```

The install layout must be `<prefix>/plugins/generic/libliberaqt.so` — that is what
`QT_PLUGIN_PATH` expects.

## Running the client tests

```bash
pip install -e ".[dev]"
pytest tests/unit        # unit tests of the client, no Qt required
```

That is what CI runs, and it exercises **no** agent code. Nothing there starts a Qt application.

Agent changes are covered by `tests/e2e/`, which drives real programs and is *not* run by CI:

```bash
pytest tests/e2e/qt/test_actions_live.py tests/e2e/qt/test_selectors_live.py   # Qt Assistant
pytest tests/e2e/libero/test_libero_selectors.py                          # Libero SoC, read-only
pytest tests/e2e/libero/test_libero_synthesis.py                          # Libero SoC, writes a project
```

Each skips when its application is absent. `pytest` alone collects `tests/unit` only, because
pyproject pins `testpaths` -- and `pytest tests/` deselects the live suites rather than running
them. They are opted into **by path**; a marker alone will not reach them, so `-m "not slow"`
cannot start Libero by accident.

There is deliberately no purpose-built sample application: a toy agrees with whatever the driver
happens to do, and three bugs that made LiberaQT unusable on real software once sat undetected
behind a green sample suite. Prefer adding to `tests/e2e/` over inventing a fixture app.

An older suite covering Designer, Linguist, qdbusviewer and qmleasing lived in `integration/`
until 2026-08-17; take what is useful from `git show b51cfa0:integration/...` rather than
rewriting it.

## Rules of thumb

* Any logic that can live in Python lives in Python. The C++ agent stays small and boring: it is
  the hardest thing to debug, the slowest to build, and the part that can crash the user's app.
* Never let an agent handler throw across the Qt event loop boundary. Catch, convert to a protocol
  error, return.
* Every new command needs: a `PROTOCOL.md` entry, a dispatcher handler, a client method, and a
  test in `tests/e2e/` that drives it against a real application. There is no sample app and no
  conformance suite; earlier revisions of this file asked for both.
* Guard Qt 5/6 differences in `compat.h`, never inline `#if QT_VERSION` in feature code.

## Branches

| Branch | What it holds |
| --- | --- |
| `main` | the last final version. It is what visitors of the repository read and what Claude Code's `/plugin marketplace add` fetches, so nothing is there that `pip install liberaqt` does not give |
| `dev` | the work on the next version. Pull requests go here, and development versions are tagged here |

A correction that cannot wait for the next version starts from `main`, is released from there as
`v0.2.1`, and is merged into `dev` after that, or the next version would bring the mistake back.
Neither branch is ever rewritten by a forced push: a version that is out was built from its commits.

## Before a pull request

```bash
ruff check .github src tests
mypy
mypy --platform linux    # on Windows; --platform win32 on Linux
pytest tests/unit
```

CI runs them on Linux and on Windows, and `mypy` skips what is meant for the other system: a call that
only Windows has passes there and fails on Linux. What a user will notice belongs in `docs/CHANGELOG.md`, under the version
that is not released yet.

## Releasing

A release is a tag, and the package takes its version from it. There are two kinds. A final version
is tagged on `main`, a development version on `dev`:

| Tag | On PyPI | Who gets it |
| --- | --- | --- |
| `v0.2.0` | `0.2.0` | everybody: `pip install`, the newest release on GitHub, the published documentation |
| `v0.2.0-rc.1`, `v0.2.0-dev.1` | `0.2.0rc1`, `0.2.0.dev1` | only who asks for it, by its number or with `--pre`. GitHub marks it as a pre-release, and the published documentation stays |

Each client downloads the agents of its own release, so a development version changes nothing for
the others.

Before the tag of a final version:

1. give its section in `docs/CHANGELOG.md` the version and the day: `## 0.2.0 (2027-03-01)`;
2. write the version wherever a page pins it: `docs/guide/ci.md`, `docs/getting-started/install.md`
   and the plugin's `setup` skill. The agent has it too, in `agent/CMakeLists.txt`;
3. run `python .github/scripts/release_notes.py v0.2.0`. It prints the text of the release, and
   refuses while one of these is missing. CI asks the same before it builds anything;
4. commit that on `dev` and bring `main` to it: `git switch main`, then `git merge --ff-only dev`.
   What is released is then what was tested, to the commit. Where git refuses, `main` has a
   correction that `dev` lacks: merge `main` into `dev` first.

Then push `main` and the tag. CI does the rest, and a failure at any step stops the ones after it:

1. it runs the unit tests, builds and checks the package, and builds and smoke-tests every agent;
2. it attaches the agents to the GitHub release;
3. it starts `release.yml`, which uploads the package to PyPI, and for a final version `docs.yml`,
   which publishes the documentation.

**PyPI takes each version once.** While a tag's CI has failed, nothing was uploaded and the tag can
be moved to the fix. After the upload it cannot: release the next number instead. If only the
upload failed, start `release.yml` again by hand (Actions, Release, "Run workflow") and choose the
tag.

## Documentation

The site is MkDocs Material, built from `docs/` and configured in `mkdocs.yml`.

```bash
pip install -e ".[docs]"
mkdocs serve          # http://127.0.0.1:8000, live reload
mkdocs build --strict # fails on a broken reference or an undocumented parameter
```

The site at <https://sargis2000.github.io/LiberaQt/> is published by `.github/workflows/docs.yml`.
Each final release publishes its own documentation. To publish a correction between releases, run
that workflow by hand (Actions, Docs, "Run workflow") and name a tag, a branch or a commit. Do not use
`mkdocs gh-deploy`: it pushes a `gh-pages` branch, which this repository's Pages setting ignores.

`--strict` is the one that matters: it turns griffe's warnings about missing annotations into
build failures, so the API reference cannot quietly rot.

**The tutorial's examples are executed.** `tests/e2e/qt/test_docs_examples.py` runs the getting-started
code against a real Qt Assistant. Change an example, run that suite. It exists because the first
draft of those pages contained two selectors that never existed, a menu entry with the wrong
capitalisation, and an import path that does not work -- all of which read perfectly well.
