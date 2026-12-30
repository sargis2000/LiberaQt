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

## Releasing

Push a `v*` tag on `main`. The package takes its version from the tag (`v0.1.0-dev.8` is
`0.1.0.dev8` on PyPI), so there is no number to change first, except the pins in
`docs/guide/ci.md`, `docs/getting-started/install.md` and the plugin's `setup` skill. CI does the
rest, and a failure at any step stops the ones after it:

1. it runs the unit tests, builds and checks the package, and builds and smoke-tests every agent;
2. it attaches the agents to the GitHub release;
3. it starts `release.yml`, which uploads the package to PyPI, and `docs.yml`, which publishes the
   documentation.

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
Each release publishes its own documentation. To publish a correction between releases, run that
workflow by hand (Actions, Docs, "Run workflow") and name a tag, a branch or a commit. Do not use
`mkdocs gh-deploy`: it pushes a `gh-pages` branch, which this repository's Pages setting ignores.

`--strict` is the one that matters: it turns griffe's warnings about missing annotations into
build failures, so the API reference cannot quietly rot.

**The tutorial's examples are executed.** `tests/e2e/qt/test_docs_examples.py` runs the getting-started
code against a real Qt Assistant. Change an example, run that suite. It exists because the first
draft of those pages contained two selectors that never existed, a menu entry with the wrong
capitalisation, and an import path that does not work -- all of which read perfectly well.
