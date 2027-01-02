# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What is LiberaQT?

A modern UI automation library for Qt desktop applications, scoped narrowly: Python as the
only test language, Qt 5.15 and 6.5 to 6.13, Windows and Linux,
QWidget and QML. A C++ agent (Qt generic plugin) is injected into the application under test and
exposes the live `QObject` tree over JSON/TCP to a pure-Python client.

```
pytest/script (Python) ──JSON/TCP──► liberaqt agent (C++ Qt plugin) ──► QObject tree
```

The GitHub remote is `sargis2000/LiberaQt`; everything inside the repo is `liberaqt`. Naming
convention: `liberaqt` lowercase for the package, C++ namespace, CMake target, plugin key, CLI,
config section and trace dir; `LiberaQT` in prose; `LiberaQt` in Python class names
(`LiberaQtError`); `LIBERAQT_*` for env vars and C++ macros.

## Topic skills — load the one for the area you are changing

This file holds the rules every session needs. The depth an area needs, and the measured bug
behind each of its rules, live in skills under `.claude/skills/`. **Load the skill before changing
its area, or before answering a question about it**: most rules here exist because a change that
looked right silently broke something, and only the skill says how.

| Skill | Load it for |
|---|---|
| `input-model` | clicks, keys, drags, menus, held keys, `fill()` vs typing, the wait after an action, URL capture |
| `selector-engine` | parsing and matching selectors, pseudo-classes, `has_not`, `ancestor()`, chaining, bound locators |
| `qml-support` | Qt Quick / QML: what works, what fails silently, `quick_backend.cpp`, qmleasing |
| `libero-testing` | the Libero SoC suites: page objects, what writes to disk, startup, child processes, the census, what to do with a defect of Libero's own |
| `pytest-internals` | `tests/conftest.py`, `tests/e2e/conftest.py`, `pytest_plugin.py`, options, markers, live modules; live tests collected or skipped unexpectedly |
| `agent-loading` | an agent that never attaches; `launcher.py`, `agent_registry.py`, plugin keys, child processes, a new Qt version, compiler or architecture |
| `agent-release` | building, installing, updating or publishing agent binaries; the Windows build recipes; `agent_build.py`, `agent_install.py`, the CI agent matrix; making a release, the package version and the PyPI upload |
| `docs-site` | the `liberaqt docs` command, `docs/` in the wheel, `mkdocs.yml`, the published site, pages that run as tests |
| `add-agent-command` | adding or finishing a protocol command, end to end |
| `fix-finding` | fixing any defect, QA finding or bug report |
| `verify-release` | after a `v*` tag is pushed: CI, the release's zips, the PyPI package, and its agents run from a clean cache |

## Project state — read this before planning work

`protocol.Cmd` lists **50** commands; `agent/src/dispatcher.cpp` registers **44**. An unregistered
command returns `code: "unsupported"`, which maps to `UnsupportedOperationError` (`retryable =
False`). **The public API offers nothing that no agent can do**: `evaluate()`, `launch(record=)` and
`liberaqt record` rested on such commands, and were taken out for 0.1.0.

**Do not count these by hand — ask the agent.** It reports every command it registered in the
hello banner, so `app.capabilities["commands"]`, `app.supports(Cmd.X)` and `session.commands`
answer this against the binary actually loaded, which is the only answer that is true for a given
build. The counts above are a snapshot and will drift; the handshake will not.

Consequence when adding a feature: look for both halves before writing either. The name may be in
`protocol.Cmd`, C++ may be written and not registered, and the client half of what was taken out is
at `baf91ac`.

Known gaps, in the order they unblock the most client surface:

* `quick.evaluate`, `quick.find_by_id`, `quick.list_view_item`, `quick.wait_animations` — all QML
* `record.start` / `record.stop` — the recorder, which comes after 0.1.0. Closer than
  "unregistered" suggests: `spy.py`, `codegen.py` and the agent's `Recorder` event filter are
  written; the wiring, typing capture (`FocusOut` is empty) and selector verification are not, and
  `docs/ROADMAP.md` has the steps. It records *semantic* actions ("clicked this button"), not raw
  events or video.
* `session.set_options` honours `input_mode` and nothing else; `idle_poll_ms`, `animation_wait`
  and `network_wait` are accepted and dropped
* actionability *detects* an obscuring widget, a blocking modal, or a target that is scrolled away
  or outside its window, and names it (native mode only), but does not yet *adjust* the click point
  to an uncovered part of the target

Item views, menus, tabs, the remaining input events, property enumeration and `sync.wait_signal`
are all implemented; a row or a cell, which is no object, is addressed by a handle of its own
kind, described in `docs/PROTOCOL.md`.

**QML discovery, keys and screenshots work; QML *mouse* input does not.** Measured on qmleasing
and on Qt's own `quick/layouts` example under `qml` (Qt 6.7.3, 6.5.3 and 5.15.0 MSVC x86), and
pinned by `tests/e2e/qt/test_qml_live.py` and `test_qml_controls_live.py`; `qml-support` has the
detail and where to start on the mouse.

Locators and tree walks reach Quick objects through `SelectorEngine::visualChildren`, which any
new walk must use. **Every walk over it keeps a set of what it has seen**, because a Qt Quick
Controls item whose visual parent is not its QObject parent is a child of both, and a descendant
step searched beneath nested scopes reaches an object once from each: before that, the layouts
example matched 4 TextFields 16 times and `QWidget QLineEdit` found Assistant's 5 fields 10
times. A key aimed at a Quick item gives it focus as a click would and goes through its window,
or straight to the item in synthetic mode; a Quick window is grabbed with
`QQuickWindow::grabWindow()`, and an item is the part of that picture it covers. Mouse input at
Qt Quick raises `unsupported`. Every agent is two plugins, and the second has no Quick
(`LIBERAQT_HAVE_QUICK`), for an application that ships none. Object counts in a Quick scene track
the window size, so never assert an exact one.

## Two suites: `tests/unit` proves the client, `tests/e2e` proves the agent

Both live under `tests/`, split by **what has to be installed** for a test to do anything:
`tests/unit` needs nothing, `tests/e2e/qt` needs a Qt installation, `tests/e2e/libero` needs
Libero SoC and a 32-bit MSVC agent. Orthogonal properties are markers: `live`, `qt_app` and
`libero` come from the directory (so a new live test cannot forget one), `writes_disk` and `slow`
are declared per file.

**CI runs `tests/unit` only**, on Linux and on Windows, with no Qt and no agent. A green run says
the client parses selectors and maps errors correctly and says *nothing* about whether a click
lands. CI also builds the agent on
eleven ABIs and smoke-tests each one (`.github/scripts/agent_smoke.py`: both its plugins must attach
to the kit's own Assistant under the right key, resolve selectors, open a menu and type, and a Linux
one may ask of the system only what Qt itself does), and builds the PyPI package and checks what is
in it (`.github/scripts/check_dist.py`). That proves an agent *loads*; only `tests/e2e/` proves
input, waits and selectors.

**The live suites are opted into by path, and only by path.** `pytest` and `pytest tests/unit`
never collect them; `pytest tests/` collects and deselects all 439, and says which command asks
for each part. A marker is never consent, and neither is an option's value (`--ignore
tests/e2e/qt` once opted a run into all of Libero). `tests/conftest.py` enforces this and
`tests/unit/test_live_gate.py` pins it; load `pytest-internals` before touching either.

**`tests/e2e/` drives real applications**, is not run by CI, skips cleanly when its application
is absent, and is where every agent bug this project has had was found.

| File | Target | What it is for |
|------|--------|----------------|
| `tests/e2e/qt/test_actions_live.py` | Qt Assistant, Qt Designer | Text input, chords, held keys, delays, emoji, drags, checkboxes, combo boxes, tabs, item views, wheel, highlighting, an action done only once |
| `tests/e2e/qt/test_fields_live.py` | Qt Designer | What each kind of field takes, refuses and reads: a text that goes on in the next field, a password kept out of the trace, spin boxes, dates, validators and masks, held keys, a text that closes its own window |
| `tests/e2e/qt/test_windows_live.py` | Qt Assistant, Designer | Which window is meant, two of one title, which came first, and what cannot be done to the one behind a modal dialog |
| `tests/e2e/qt/test_scaled_live.py` | Qt Designer | Clicks, the wheel, drags and a menu in an application that Qt scales to 125% and 200% |
| `tests/e2e/qt/test_launch_live.py` | Qt Assistant, Linguist, Designer | Starting and ending an application: which of two agents loads, what it may lack, its Qt found through a variable, a script that starts it, one that something else started and `connect()`, quitting and what it saves then, crashes, idle beside other work, a menu another program closes |
| `tests/e2e/qt/test_check_live.py` | Qt Assistant, Qt Designer | Ticking a row and a group box where the tick box is, three states, what is switched off, and two clicks that must not become a double click |
| `tests/e2e/qt/test_drag_live.py` | Qt Designer | Real drag and drop, by the agent's mouse alone: between lists, with a held key, called off, refused, by hand, a client that goes away in the middle |
| `tests/e2e/qt/test_menus_live.py` | Qt Assistant, Linguist, Designer | What a menu path may click, how one entry stands, a menu behind a dialog; clicks that went astray in a submenu, with another menu open, or in a list that lies over its combo box; a menu walked while the mouse moves; menus on Wayland itself |
| `tests/e2e/qt/test_rows_live.py` | Qt Assistant, Linguist, Designer | Rows and cells: gone, moved by a filter or a sort, rewritten in place, hidden columns, a cell wider than its view, a row just below the edge, pictures, widgets in a row, a drag from one row to another; a view that shows one branch of its model, a search that has to end, reading that changes nothing |
| `tests/e2e/qt/test_selectors_live.py` | Qt Assistant | Every selector rule, operator, pseudo-class, strictness, scoped chaining |
| `tests/e2e/qt/test_qml_live.py` | qmleasing | The Quick tree, `Window.kind`, rootless searches across both trees, keys and screenshots at Quick items, the mouse refused there |
| `tests/e2e/qt/test_qml_controls_live.py` | Qt's `quick/layouts` example under `qml` | Qt Quick Controls: each item matched and listed once, strict selectors and `:nth()`, typing into a field |
| `tests/e2e/qt/test_docs_examples.py` | Qt Assistant, Linguist | The getting-started page's code, the CLI guide's prompt session and the file dialog of the actions guide, run so they cannot rot |
| `tests/e2e/qt/test_help_live.py` | Qt Linguist | Help that starts Assistant as a child, window events, a URL capture released on disconnect |
| `tests/e2e/qt/test_inspect_live.py` | Qt Assistant, Qt Designer | What `inspect` suggests: each selector finds its own object, scoped rather than numbered, never built from typed text; a dialog inspected on its own; `--map` then `--validate` |
| `tests/e2e/libero/test_libero_widgets.py` | Libero SoC | The widget-level library through three dialogs, each cancelled. Read-only |
| `tests/e2e/libero/test_libero_app.py` | Libero SoC | Handshake, events, input modes, screenshots, docks, reconnect, `kill()` last. Read-only |
| `tests/e2e/libero/test_libero_tooling.py` | Libero SoC | `doctor`, `inspect`, and the pytest plugin in an inner session. Read-only |
| `tests/e2e/libero/test_libero_selectors.py` | Libero SoC | `:has`, `:parent`, `ancestor()` on the other ABI. Read-only |
| `tests/e2e/libero/test_libero_docs.py` | Libero SoC | Help, Start Page links, local pages and About, each URL held to what Libero promises. Read-only |
| `tests/e2e/libero/test_libero_smartdesign.py` | Libero SoC | A self-painting widget read and written through its slots |
| `tests/e2e/libero/test_libero_nlview.py` | Libero SoC | A schematic read out of NLview through `call_native` |
| `tests/e2e/libero/test_libero_configurator.py` | Libero SoC | An out-of-process dialog driven through a child agent |
| `tests/e2e/libero/test_libero_smarttime.py` | Libero SoC | SmartTime, a **64-bit** child of a 32-bit parent |
| `tests/e2e/libero/test_libero_synthesis.py` | Libero SoC | New project → SmartDesign → import HDL → synthesise, and close without a crash, ~85 s |
| `tests/e2e/libero/test_libero_cores.py` | Libero SoC | The census: every Catalog core instantiated, promoted, generated and deleted. Long |

**New Libero tests build on the page objects in `tests/e2e/libero/libero_ui.py`**, and what looks
like Libero's own defect goes in `LIBERO_DEFECTS.md` beside it, recorded rather than worked
around. That file is local: git ignores it, since it is about another company's product.
`libero-testing` has both, and every Libero quirk already measured.

There is deliberately **no purpose-built sample application**, and there should never be one. A
toy agrees with whatever the driver happens to do: three bugs that made LiberaQT unusable on real
software sat behind a green sample suite (`sync.wait_idle`, namespaced class names, objectNames
that are not identifiers). Every suite here drives software written with no knowledge of this
project, and that keeps paying. `form.ui` and `fields.ui` in `tests/e2e/qt/` are no exception: they
hold a few of Qt's own widgets that no program of Qt's shows, such as a box with three states or a
password field, and Designer previews them.

**Two ABIs matter, not one.** Assistant is Qt 6.7 / MinGW / x86_64 and ships inside the Qt the
agent is built from. Libero is Qt 5.15 / MSVC / **x86**, from a vendor who has never heard of
this project. A selector engine shipping as a Qt plugin is only proven by passing on both, and the
two have disagreed (`ancestor("QDockWidget")` is `Aqwidget::AQDockWidget` in Libero). **Compare
handles, not class names.**

The Qt suites are green on Qt 5.15 and on every minor version from 6.5 to 6.13. **A failure on a
new version may be its tool's**: Linguist has a second, hidden list of contexts since 6.11, and
Designer is idle before its first dialog opens since 6.12. A deleted older suite (Designer,
Linguist, qdbusviewer, qmleasing) is at `b51cfa0:integration/`; take from it rather than rewriting.

## Commands

```bash
pip install -e ".[dev]"        # re-run after renaming or moving anything under src/

# What CI runs, verbatim:
ruff check .github src tests   # not agent/ (that is C++)
mypy                           # src/liberaqt, which is typed (py.typed), and a user's typed test
mypy --platform linux          # CI checks on Linux too, where windll and the like do not exist
pytest tests/unit -q           # unit tests, no Qt needed
# In a session, spell these `python -m ruff`, `python -m mypy` and `python -m pytest`:
# .claude/settings.json allowlists only that form, so the bare commands prompt every time.

pytest tests/unit/test_selectors.py::test_parse_type_with_nth -v   # single test
ruff format src tests
python .github/scripts/release_notes.py v0.1.0   # the text of a release, or what it still lacks

# The live suites. Not in CI. They skip when the application is missing.
pytest tests/e2e/qt/test_actions_live.py tests/e2e/qt/test_selectors_live.py   # needs Qt's assistant

# Every Qt-based suite resolves its application through conftest's `qt_tool`, so one flag
# points the whole set at a particular Qt -- which is how you verify a new Qt version:
pytest tests/e2e/qt --liberaqt-qt-bin "C:/Qt/6.5.3/mingw_64/bin"   # every Qt suite
# The choice is exclusive: a path with no Qt in it skips rather than falling back to another
# installation, because silently testing 6.7 while believing you tested 6.5 is worse than a skip.
pytest tests/e2e/libero/test_libero_selectors.py                          # read-only, ~10s
pytest tests/e2e/libero/test_libero_synthesis.py                          # writes a project, ~85s

# Or by category, once inside the live tree. Measured counts:
pytest tests/e2e             # 439   everything live
pytest tests/e2e/qt          # 314   Qt's own tools
pytest tests/e2e/libero      # 125   Libero SoC
pytest tests/e2e -m "libero and not writes_disk"   # 94, the read-only Libero suite
pytest tests/e2e -m "live and not slow"            # 437, all but the synthesis and cores runs

liberaqt doctor <exe>          # first thing to run against any new target
liberaqt agents list           # installed agents: tag, revision, provenance
liberaqt agents install <exe>  # the agent that application needs, read from its binary
liberaqt agents update --check # which are behind a published release; downloads nothing
```

`pytest` on its own collects `tests/unit` only: pyproject pins `testpaths`. The live suites have
to be asked for **by path** — a marker alone will not reach them, on purpose.

**A broken editable install takes pytest down at startup, not at collection.** The package
registers a `pytest11` entry point, so if the metadata is installed but the module is not
importable, `pytest` dies during config parse with `ModuleNotFoundError: No module named
'liberaqt'` and no test ever runs. It looks nothing like an install problem. Fix with
`pip install -e ".[dev]"`.

The client finds the agent via `LIBERAQT_AGENT_PATH` (a directory of `<tag>/` install
prefixes, which shadows the download cache), else the cache: `%LOCALAPPDATA%\liberaqt\agents\`
on Windows, `$XDG_CACHE_HOME/liberaqt/agents/` elsewhere. Tag format is
`qt<minor>-<platform>-<arch>-<compiler>`, e.g. `qt6.7-linux-x86_64-gcc`,
`qt6.7-windows-x86_64-mingw`. Install layout must be `<prefix>/plugins/generic/liberaqt.{dll,so}`
— `QT_PLUGIN_PATH` is pointed at `<prefix>/plugins`.

### Building the agent

```bash
liberaqt agents kits                 # Qt kits on this machine an agent can be built from
liberaqt agents build --tag <tag>    # configure, build, install, and check the plugin key
```

By hand: a separate build directory per ABI, and always `-G Ninja` on Windows; the recipes for
this machine (MinGW for Qt 6.x, MSVC 32-bit for Libero, which needs `vcvarsall x86` from `cmd`)
are in `agent-release`. **An installed agent is a binary in the cache, so a checkout never updates
it: after changing `agent/`, rebuild every ABI you will verify against**, and the live suites warn
when an installed agent was built from other `agent/` sources. Driving an application does not
need Qt on `PATH`; it loads its own DLLs from its own directory.

## Python client (`src/liberaqt/`)

| Module | Purpose |
|--------|---------|
| `__init__.py` | `LiberaQt` / `liberaqt()` entry point: `launch()`, `connect()`, timeout scope, cleanup |
| `session.py` | `Session` — the one object that talks to the wire; also `ObjectMap` (YAML → dotted names) |
| `transport.py` | Framed JSON over TCP, request/response correlation, event demux, timeouts |
| `protocol.py` | `Cmd` / `Event` name tables, `decode_value`, `OpaqueValue` |
| `errors.py` | Exception hierarchy, agent-code → class map, the `retryable` flag |
| `launcher.py` | Spawn AUT with injection env, port-file handshake, output capture, cleanup, why a launch failed |
| `agent_registry.py` | Find the application's Qt; resolve an agent binary by Qt version / platform / compiler ABI; derive its plugin keys |
| `agent_build.py` | Discover installed Qt kits and build an agent from one (`liberaqt agents kits` / `build`) |
| `agent_install.py` | Fetch, verify and unpack an agent archive (`liberaqt agents install`) |
| `nlview.py` | Drive an embedded NLview schematic canvas through its own command language |
| `desktop.py` | What the application hands to a browser or viewer (`capture_urls`, `expect_opened`), and reading that page from Python (`fetch`, `Page`) |
| `application.py` / `window.py` | Windows, screenshots, geometry, activate, close, event callbacks |
| `locator.py` | Lazy resolution, chaining, actions, auto-wait retry (by far the biggest module) |
| `selectors.py` | Parse the selector mini-language into a JSON query |
| `expect.py` | Retrying assertions with human-friendly failure text |
| `_args.py` | What a caller passed, checked before anything is sent: a misspelt name is an error |
| `waits.py` | `retry()` loop and `TimeoutPolicy` |
| `mouse.py` / `keyboard.py` | Low-level input for interactions locators do not cover |
| `spy.py` / `codegen.py` | Groundwork for the recorder, used by nothing yet |
| `suggest.py` | What `inspect` and `Window.inspect()` print: selectors ranked per object, scoped beneath a unique ancestor before any position, uniqueness answered by the agent; object-map skeletons |
| `cli.py` | `doctor`, `agents list\|install\|update\|kits\|build\|remove`, `inspect`, `docs`, `run`; `python -m liberaqt` is the same |
| `pytest_plugin.py` | Fixtures, CLI options, `liberaqt.toml`, failure diagnostics |

Design rules: synchronous API only; locators do no I/O until action time; **no Qt dependency in
the client** (that is what keeps `pytest tests/unit` runnable with no Qt at all).

## C++ agent (`agent/src/`)

| Unit | Purpose |
|------|---------|
| `agent_plugin` | Generic-plugin entry point; stays dormant unless `LIBERAQT_TOKEN` is set |
| `agent` | Reads the env vars, starts the server, writes the port file |
| `server` | Listens on 127.0.0.1, NDJSON, token auth, single client |
| `loopback` | The sockets under it, since linking QtNetwork kept the agent out of applications without it |
| `dispatcher` | Command table, param validation, GUI-thread dispatch, error mapping |
| `object_registry` | Stable string handles for `QObject*`, invalidated on `destroyed()` |
| `item_handles` | Handles for rows and cells: which one each names, worked out at every use |
| `item_search` | Finding a row by its text: what the view has open first, then closed branches, up to a limit |
| `value_codec` | QVariant ⇄ JSON, tagged encoding for enums and opaque types |
| `meta_invoke` | Calls slots / `Q_INVOKABLE` by name; diagnoses methods moc cannot reach |
| `selector_engine` | Tree walk, predicate evaluation, deterministic ordering |
| `widget_backend` | QWidget geometry, actionability, item views, menus, model data |
| `quick_backend` | QML item tree, keyboard focus and delivery, grabbing, attached properties, JS eval |
| `input_synth` | Mouse, keys, wheel, drags, typing with a delay |
| `drag_and_drop` | Carries out what the application drags with `QDrag`, which the platform does by the real mouse |
| `menu_walker` | Staged, async walk of a menu path, or into a combo box — one click per level, begun again if one does not arrive |
| `wayland_popups` | Lets menus, lists and tooltips open on Wayland, where that takes a person's click |
| `signal_waiter` | One-shot runtime-named signal connection behind `sync.wait_signal` |
| `url_capture` | Records URLs the application opens: `QDesktopServices` everywhere, the Windows shell's `ShellExecute*` by patching import tables |
| `screenshot` | `QWidget::grab` of a widget or widget window, `QQuickWindow::grabWindow` of a Quick window (an item is cut from it), PNG encode |
| `recorder` | Global event filter for the recorder; nothing starts it |
| `idle_tracker` | "UI settled" heuristic: queue drained, by the application's own time |
| `compat.h` | **Every** `#if QT_VERSION` in the agent. Header only, no `.cpp` |

Guidelines: anything that can live in Python does; never throw across the Qt event loop boundary
(catch, convert to a protocol error, return); guard Qt 5/6 differences in `compat.h`, never inline
`#if QT_VERSION` in feature code.

Three compile-time constraints the build imposes, each of which turns ordinary-looking C++ into an
error:

* **`QT_NO_CAST_FROM_ASCII` is on.** A bare `"string"` will not convert to a `QString`, so every
  literal needs `QStringLiteral(...)` or `QLatin1String(...)` — which is why `dispatcher.cpp`
  registers command names as `QStringLiteral`, and why a grep for `registerCommand("` finds
  nothing.
* **Warnings are turned up** (`-Wall -Wextra -Wpedantic -fvisibility=hidden`, `/W4 /permissive-`),
  not to errors — but a new warning in a file that had none is worth reading.
* **The agent uses `Qt::GuiPrivate`** for `QWindowSystemInterface` and `QDragManager`. A Qt
  installation without private headers cannot build it, and the private API moves within a major
  release (6.7 renamed `handleWindowActivated`). On Linux those functions are looked up by name as
  the agent loads (`PlatformInput` and `privateGuiSymbol()` in `compat.h`), because each
  distribution versions them its own way: never call a new one directly (`agent-release`).

`agent/CMakeLists.txt` compiles a fixed source list, so **a new `.cpp` has to be added to
`LIBERAQT_SOURCES`** — there is no glob.

Five rules for agent C++, each of which closed a bug that produced a wrong answer, not an error:

* **A dead handle must never become `nullptr`**, because `nullptr` where a handle is optional
  means "the whole application" or "whatever is active". `ObjectRegistry::resolveOrNull` answers
  `nullptr` both for "no handle given" and "object gone", so use `resolveRoot()` for any optional
  handle: empty stays `nullptr`, dead throws `Stale`. Reusing a `Window` after its dialog closed
  used to search the main window instead, resolving real foreign objects and offering their near
  misses; its screenshot returned the main window's picture, and typing through it typed into the
  main window's focused field. `exists` is the one caller where `resolveOrNull` is right.
* **A row's handle resolves to its view, and a handler that stops there acts on the view.** Ask
  `ObjectRegistry::item(handle)` which row it names *now* (it throws `Stale` when there is none),
  and `WidgetBackend` where that is; never keep a position. A row used to be its position, or the
  whole view once that was past the end, so clicks landed on other rows and reported success.
* **Two commands own preconditions the generic actionability probe gets wrong.** `fill()` skips
  the visibility probe (a field on a page not shown can be filled), and `InputSynth::setText`
  refuses what a user could not have entered: a read-only or disabled field, a text too long for it
  or against its validator or mask, and anything that is no field. `keyTarget` refuses a non-window
  widget that cannot take focus, because native keys go to the window — typing at a `QStatusBar` once
  edited an unrelated field and reported success.
* **`headerData`'s default is the 1-based section number as an int**, never empty. Detect "no
  header" by that int type, not `isEmpty()`, or `to_records()` keys become `"1", "2"` while
  `cell(row, column)` stays 0-based.
* **A widget that paints its own contents has nothing in the object tree** (Libero's SmartDesign
  canvas, wrapping NLview): `object.list_methods` discovers its slots and `object.invoke` calls
  them, `std::string` parameters included, which the agent materialises itself — legitimate only
  because the plugin matches the application's compiler and stdlib.

**Adding a command** follows `add-agent-command`, end to end. Pick the registration helper by what
the handler does — `registerCommand` answers immediately, `registerAsyncCommand` lets the event
loop turn, `registerInputCommand` (every `input.*`) replies once its events drain — and never
block or pump `processEvents` inside a handler: the reply is stranded the moment the application
enters a nested loop of its own. Nothing in the repository exercises a handler, so drive it against
a real application before believing it works.

## Injection

The launcher sets, on a copy of the environment (existing values are prepended to, not replaced):

```
QT_PLUGIN_PATH=<agent prefix>/plugins       # then every other installed agent's plugins dir
QT_QPA_GENERIC_PLUGINS=<two keys per installed agent>,liberaqt   # e.g. liberaqt_6_7_64_gnu,liberaqt_6_7_64_gnu_widgets,liberaqt
LIBERAQT_TOKEN=<per-launch random token>
LIBERAQT_PORT=0                 # 0 => bind an ephemeral port
LIBERAQT_PORT_DIR=<temp dir>    # each agent writes <pid>.port here; the launcher polls the dir
QT_ENABLE_HIGHDPI_SCALING=0     # unless it is set: Qt does not scale the application to the screen
LD_LIBRARY_PATH=<app's Qt lib dir>   # Linux only, from ldd: see below
QT_QPA_PLATFORM=xcb;wayland     # Linux only, on a Wayland desktop; offscreen with headless=True
```

**On Linux the agent's own Qt dependencies need `LD_LIBRARY_PATH`**: a `dlopen`'d plugin does
not inherit the executable's `RUNPATH`, so `launch()` prepends the directory `ldd` resolves the
application's QtCore from (`agent_registry.qt_library_dir`), and the Qt version is read from the
file the soname resolves to. `launch(env=...)` lays its variables over the current environment, and
the application's Qt is looked for in that one: its folder may be on `PATH` or `LD_LIBRARY_PATH`.

Getting injection wrong fails silently — no agent, no port file, no error — so these rules are
enforced in code rather than left to the user. `agent-loading` has why each exists and how to
diagnose an agent that never attaches.

* **An agent must match the application's Qt version, pointer size and compiler family** (MSVC
  2015–2022 are one family, MinGW another, and on Linux GCC and Clang are one), and an MSVC debug
  build needs a debug agent, built by hand. `resolve()` reads all of it from the binary's Qt build
  stamp, so none of it is guessed. Alpine (musl) and ARM have no published agent: one is built there.
* **The version fallback only looks downwards, and not past Qt 6.7** (`loads_into`): Qt refuses a
  plugin built against a newer minor version, and 6.7 renamed a function the agent calls. So the 6.5
  agent serves 6.5 and 6.6, and the 6.7 one serves 6.7 and later, measured up to 6.13.
* **Every build is two plugins**, `liberaqt` and `liberaqt_widgets`, the same code without Qt Quick:
  the system refuses a plugin whose libraries the application does not ship. Link nothing else of
  Qt's for the same reason. Of several that fit one process, the first runs and the rest stay
  dormant.
* **The plugin key carries all three** (`liberaqt_5_15_32_msvc`, `liberaqt_6_7_64_gnu`, and the same
  with `_widgets`), because Qt binds a key to the first library on the path that claims it.
  `agent/CMakeLists.txt` generates it into `liberaqt_plugin.json` and `plugin_key_for()` derives it
  from a tag; **the two must stay in step**. After changing either, `liberaqt doctor` must not
  report `STALE`.
* **Every Qt child the application spawns loads an agent too.** That is how out-of-process windows
  are reached (`app.child_agents`, `app.attach_child()`); port files are keyed by pid, each child
  runs its own server, and a child may outlive the parent. A port file also outlives its process,
  so `child_agents` lists only children still running.
* **A statically linked Qt is never injectable, and neither is a process that never constructs a
  `QGuiApplication`** — `liberaqt doctor` sees the first, not the second. Of a script or an AppImage
  it says `CANNOT TELL`: those are driven with `qt=` given.
* **`app.close()` asks the application to quit and lets it**, for its settings and its own exit code;
  one that asks something first is ended. Its windows are closed first, which Qt 5 leaves to the
  agent: without that, Libero crashed after each synthesis. An action that makes it quit returns
  normally, because the agent says goodbye, and `ConnectionLostError` means a crash.

Exercised: the live Qt suites on Windows with Qt 5.15, 6.5, 6.7 (LLVM's MinGW too), 6.8, 6.10 and
6.13, on Linux with 5.15 and all of 6.5 to 6.13, on X11, with and without a window manager,
offscreen, and on Wayland itself; on the GNOME desktops of RHEL 9, Ubuntu 24.04 and Ubuntu 26.04 and
with KDE's compositor; and at a scale of 150% on both systems.
`docs/guide/linux.md` lists the distributions. Generic-plugin injection is the only mode that
works: the fallbacks that `docs/INJECTION.md` describes are plans, with no source in the repository.

**Distributing agents.** Each installed agent carries a `liberaqt-agent.json` manifest (revision,
`source_hash`, Qt, plugin key, compiler, bitness, protocol); the source hash is what tells two
`-dirty` builds apart, and the live suites name every installed agent whose hash is not the
checkout's. The revision is fixed at **configure** time, so a
bare `cmake --build` after new commits keeps the old one; `liberaqt agents build` reconfigures
every time. A fix reaches other machines by release: pushing a `v*` tag runs CI's `publish` job, and
**a client downloads the agents of its own release** (`agent_install.default_base_url`), so whoever
upgrades the package gets them with `liberaqt agents update`. A launch with one of another release
warns, and `liberaqt doctor` marks it. `agent-release` has the update states, the staged install and
the release procedure.

**`main` is the last final version and `dev` the work on the next one**, from 0.1.0 on. Work goes to
`dev`; a release brings `main` to it with `git merge --ff-only dev`, and a correction made on `main`
is merged back. Visitors and the plugin marketplace read `main`, so nothing unreleased goes there.
**A tag with a hyphen (`v0.2.0-dev.1`, `v0.2.0-rc.1`) is a development version**: a pre-release on
GitHub and PyPI that nobody gets unasked, and the published site stays. A final version (`v0.2.0`)
moves all three, and CI refuses it until `docs/CHANGELOG.md` has its section with the day and every
page that pins a version names it (`.github/scripts/release_notes.py`). What a user will notice goes
into the changelog with the change itself.

**The package on PyPI** follows the agents: once they are on the release, CI starts `release.yml`,
which uploads the client. Its version is the tag's (`v0.1.0-dev.8` is `0.1.0.dev8`, read by
hatch-vcs), so no file holds a version to edit. `__version__` comes from the installed metadata,
so an editable install names the commit it was installed at. **PyPI takes a version once**: never
move a tag whose upload has happened, release the next number.

The agent is an RCE surface by design: loopback only, token required, one client, dormant without
the token. It must never ship in a production build.

## Input model

Input goes through `QWindowSystemInterface`, the seam a platform plugin pushes real input
through, so Qt routes it as it routes a user's: hit-testing, grabs, popup dismissal,
focus-on-click, modal blocking. `input_mode: "synthetic"` switches to `sendEvent` aimed at one
widget, which also reaches targets a user could not. Load `input-model` before changing any of it.

* **What a user could not do is refused, and what is misspelt is an error.** A modal dialog keeps
  clicks, keys and `close()` from the windows behind it (`WidgetBackend::modalProblem`), a key for a
  row goes only to the current one, and `_args.py` checks every button, modifier, mode and event name.
  Each of these once reported success.
* **A press activates an inactive window first**, or window-context shortcuts match nothing.
* **Keys are aimed at a window**, because `QApplication::focusWidget()` is null whenever the
  application is not in the foreground. Assert on where typing lands, never on `hasFocus()`.
* **A text belongs to the window it was aimed at** (`KeyAim` in `input_synth.cpp`). In it, the text
  follows the focus, so `"bob<Tab>secret"` fills two fields; once a key in it closes that window, the
  rest is typed nowhere, where it used to go into the window behind.
* **Every `input.*` command is asynchronous** and replies once its events drain.
* **Positions go to Qt in the platform's pixels**, which `PlatformPosition` in `compat.h` makes of
  Qt's own. In an application that Qt scales, every click went astray and reported success. A launch
  switches that scaling off, so after a change to input, run the live suite once more with
  `QT_SCALE_FACTOR=1.5`.
* **Selecting is clicking, and listing is opening.** `select_tab`, `select_item`,
  `select_option`, `menu().trigger()` and `spin()` click as a user does; `entries()`, `options()`
  and `tabs()` open what they read, and so do `menu().is_enabled` and `.is_checked`. Only the last
  entry of a path to trigger may be an ordinary one: neither listing "File > Quit" nor triggering
  "File > Quit > Now" quits. `mode="synthetic"` writes the state instead.
* **A click of a menu walk counts when it arrives in its popup** (`ClickWatch`), not when it is sent:
  Qt closes every menu when another program comes to the front, and since 6.8 loses clicks in submenus
  by itself. The walk then begins again, since no click before the last activates anything. It first
  closes any popup that is open, never clicks twice at one place, which Qt takes for a double click, and
  keeps the real mouse's moves from the application, because a menu follows those too.
* **One command is one click**: two `click()`s never make a double click, because `MouseClock` stamps
  each command's press as if that interval had passed. `check()` clicks where the tick box is, only
  when the state differs, and raises when it did not follow.
* **The keyboard and mouse hold state between commands** (`Held` in `input_synth.cpp`): a held
  modifier applies to later events, `mouse.down()`/`up()` act where the pointer last was, and all
  of it is released when the client disconnects, and by the pytest plugin after each test.
* **A real drag is the agent's own to carry out**, because the platform's follows the real mouse:
  on Windows it stopped the application until somebody moved that.
* **Looking a row up and reading it change nothing.** Input scrolls to it and opens its branch, and so
  does asking for its place or its picture.
* **`fill()` writes, it does not type**: no user-edit signal, and it refuses what nobody could type.
* `Locator.type` and `Keyboard.type` share one chord splitter (`"abc<Ctrl+A>xyz"`), and every
  input action takes a per-call `mode=`.

## Auto-wait model

Every action: resolve to exactly one object (retry at 50 ms) → actionability (exists → visible →
enabled → not obscured → has geometry) → act → wait for idle. Failures carry near misses, ranked
closest first by the agent. The idle wait follows the session timeout, not the action's
`timeout=`; when it runs out the action **has** happened, so it raises `IdleTimeoutError`, which
is never retried. Idle is measured in the application's own time, less what it waited for a
processor, or a loaded machine is never idle. **It does not include animations or network**:
`hasRunningAnimations()` and `hasPendingNetwork()` are stubs returning `false`, and `docs/` must keep
saying so until that changes.

`retry()` re-raises a retryable error as `LiberaQtTimeoutError` with the real one on `__cause__`, so
a not-found or ambiguous locator surfaces as a *timeout*. Walk to the root cause; `timeout=0` gives
exactly one attempt. **An action is sent once**: finding its target is retried, and an action that
got no answer is not, since it may have been done.

**What cannot be read passes no assertion, negated or not.** `not_.to_have_text(...)` fails on an
object that is not there, where it used to pass on every misspelt selector; only assertions about
its being there take that for an answer.

## What the application opens outside itself

`app.expect_opened()` reports a URL handed to the desktop, a Qt child started, a window opened,
or a page shown in place. URLs are caught through `QDesktopServices::setUrlHandler` everywhere
and, on Windows, by pointing `shell32` imports at a recorder while a capture runs (Libero's Help
calls `ShellExecuteA`). **A capture never outlives its test**: the server releases it when the
client disconnects. A fetched page is the first request, not the rendered page, so assert its
title; a CDN's 403 is reported as unverifiable and never worked around. `input-model` has the
detail.

## pytest plugin

Auto-loaded via the `pytest11` entry point once the package is installed. **Do not add
`pytest_plugins = ["liberaqt.pytest_plugin"]` to a conftest**: that registers the module twice
and pytest aborts.

Fixtures: `app` (per test), `app_session`, `win`, `liberaqt`, `liberaqt_config`. The first three
are built around a *single* configured `executable`; a suite that needs several applications
builds its own on the `liberaqt` fixture. A fresh `LiberaQt()` works too, but is not in
`config.stash`, so its applications get no failure diagnostics and ignore `--liberaqt-timeout`,
`--liberaqt-slowmo` and `--liberaqt-input-mode`; `tests/e2e/` has exactly that gap. Options:
`--liberaqt-exe`, `--liberaqt-qt`, `--liberaqt-headless`, `--liberaqt-slowmo`,
`--liberaqt-timeout`, `--liberaqt-trace`, `--liberaqt-input-mode`. Config comes from
`<rootdir>/liberaqt.toml` under `[liberaqt]`; a failure writes a screenshot of every window, each
grabbed by its handle, and the last protocol messages to `liberaqt-trace/`.

The fixtures let a launched application settle (`STARTUP_SETTLE`, 60 s) before handing it over.
`--liberaqt-exe` must be written `--liberaqt-exe=PATH`: pytest picks its rootdir before
entry-point plugins load, so a separate value roots the run in the application's folder;
`pytest_configure` warns. An option the toml can also set has `default=None`, diagnostics come
from `pytest_runtest_makereport`, and a config that is ignored always warns: `pytest-internals`
has each rule and the bug it closed.

## Selectors

```python
win.locator("QPushButton#okButton")                          # type + objectName
win.locator("QDialog#settings > QPushButton[text='Apply']")  # hierarchy
win.locator("QTableView QLineEdit:visible:nth(1)")           # pseudo-selectors
win.locator("*[accessibleName^='Volume']:enabled")
win.locator("QListView:has(QLabel[text='Inbox'])")
win.locator("qdesigner_internal::NewFormWidget")             # namespaced C++ class
win.locator("FormWidget[objectName='comment/context view']") # objectName that is not an identifier
win.obj("login.submit")                                      # via an object map
```

Grammar in `docs/SELECTORS.md`; `selector-engine` has the depth and the bug behind each rule.

* **Type matching walks the inheritance chain**, so uniqueness cannot be computed from a tree
  dump: always ask the engine (`object.find`), as `suggest.py` does.
* **A window is never inside its own subtree**; reach windows via `app.window(title=...)`.
* **A type name may be namespaced** (`ns::Class`), and **an objectName is not necessarily an
  identifier** (fall back to `[objectName='...']`). Inside a quoted value only `\'`, `\"` and
  `\\` are escapes.
* **`:has(X)` and `:parent(X)` are filters** that return the object on the left. `parent()` and
  `ancestor(selector)` are the only way up, and an ancestor may be a subclass: compare handles.
* **Every feature the client sends must be one the agent evaluates.** `:has()`, `:parent()` and
  `has_not` were each once parsed by the client and silently dropped by the agent. The hello
  banner's `selectors` list says what it evaluates (`has`, `parent`, `has_not`, `focused`), and
  the client refuses `has_not` to an agent that does not list it.
* **Chaining off a narrowed locator scopes to it**, however many steps follow, and a locator that is
  already one object (an `.all()` element, a `parent()` result, a `Window`) answers about itself.
* **A row, an item and a cell are locators like any other**: looked up at each use, waited for, and
  strict, as are tabs, options and menu entries of one name. An element of `.all()` is one row.
* **Visible is what shows** (`WidgetBackend::isShown`), in `:visible`, `is_visible` and
  `to_be_visible()` alike: not what is behind another tab or dock or pushed shut, but what is only
  scrolled away or covered. **A text is what the user reads**: a field's is its content and never its
  hint, a caption's is without the mnemonic. `loc["visible"]` and `loc["text"]` are Qt's own.

## Coding style

* Python: ruff, line length 100, `E/F/I/UP/B/D` selected, `D105`/`D107` ignored. Google docstrings
  on every public class, method and function; constructor args documented under `Args:` on the
  class. Tests and examples are exempt from the missing-docstring rules.
* Indented code samples in docstrings need a Google section header (`Example:` + `::`), or D208
  strips the indentation and silently corrupts them.
* Python 3.11 is the minimum, and CI runs 3.11, 3.12 and 3.14, on Windows 3.12. Every module carries
  `from __future__ import annotations`; a runtime alias naming a class by string, like
  `SelectorLike`, must keep `Union`, because `type | "name"` raises `TypeError`.
* A fixture *error* escapes an `xfail` marker; only call-phase failures are covered. Fixtures for
  optional or unbuilt artifacts must `pytest.skip`.
* C++: Qt conventions; Qt 5/6 differences behind `compat.h`.
* Commits in this repo do not carry a `Co-Authored-By` trailer (`.claude/hooks/no_coauthor.py`
  refuses one).

## Claude Code: two audiences, two directories

Two sets of Claude material, for two readers, never to be confused:

* **`plugins/liberaqt/`** ships to **LiberaQT users**, whose Claude writes tests for *their*
  application. It is a plugin listed by `.claude-plugin/marketplace.json` (`/plugin marketplace
  add sargis2000/LiberaQt`, then `/plugin install liberaqt@liberaqt`). Five skills follow a user's
  journey: `setup` (nothing to a first green test), `write-tests` (with `references/api.md`,
  `limitations.md`, `recipes.md` for common widgets and dialogs, `suite-design.md`),
  `review-tests` (with a stdlib-only static checker, `scripts/lint_liberaqt.py`),
  `migrate-tests` (Squish, pytest-qt, pywinauto) and `troubleshoot`. Four agents preload them by
  their scoped names (`liberaqt:write-tests`): `explorer` and `test-reviewer` change nothing in
  the project, `test-author` and `test-fixer` do. It must never mention this repository's
  internals, and every behaviour it states was measured: `recipes.md` says which ones were not.
* **`.claude/`** is for **LiberaQT developers** in this checkout. It may assume the checkout, the
  Qt installations on this machine and the agent cache.

**Keeping it true.** `tests/unit/test_claude_plugin.py` parses every Python block and inline code
span in `plugins/` and `.claude/`, infers the receiver (`app.`, `win.`, `loc.`, `expect(...)`, or a
variable assigned from one) and checks each attribute, and the arguments of each call, against the
real class. It does so for the Python blocks of README and the guides in `docs/` as well. It also
resolves every import and checks manifests, frontmatter, relative links, and that what the material
calls absent is still absent. `tests/unit/test_material_counts.py` checks the numbers this file and
the material quote. `tests/unit/test_plugin_lint.py` pins every checker rule both ways, keeps the
false positives measured on `tests/e2e/` from coming back, and fails when a Python example in the
plugin breaks a rule the plugin's own checker enforces. Neither can tell whether *advice* is still
right: when a fix changes behaviour, delete the matching `limitations.md` entry yourself, then
**bump `version` in `plugins/liberaqt/.claude-plugin/plugin.json`**, because an installed plugin is
pinned to it. `plugins/liberaqt/evals/` measures whether the plugin helps at all: nine cases, each a
question whose right answer is in the plugin and easy to get wrong without it (a first test, setting
up a project, QML input, a native file dialog, an agent that never attaches, a timeout's real cause,
`fill()` and `textEdited`, reviewing tests that silently do nothing, porting a Squish test). Run
`claude plugin eval plugins/liberaqt --ablation with-without --no-publish`; a path target gets no
baseline arm unless asked, and every case is real sessions that cost usage (`--case`, `--runs 1` and
`--max-cost-usd` keep a check small). When a fix changes advice, change the grader too. `plugin
eval` is early access: where it is not enabled it prints so and runs nothing, and these cases follow
the CLI's own blank template (`prompt.md` with `max_turns`/`allowed_tools`, `graders/*.md` with
`type: llm`) but have not yet been through the runner. `claude plugin validate --strict
plugins/liberaqt` checks the manifests, and `claude --plugin-dir plugins/liberaqt` uses the plugin
while working here.

**Each fact lives in one place.** Rules every session needs are in this file; an area's depth is
in its topic skill; procedures are in the procedure skills. When a skill and this file disagree,
one of them is stale: fix it rather than picking one. Topic skills carry no `paths:` restriction
on purpose, since most of them answer questions asked before any file is touched.

| Thing | What it is for |
|-------|----------------|
| `agents/qt-automation-tester.md` | A QA engineer who learns LiberaQT **from the docs only**, writes and runs real scenarios, and reports what the developer experience was like. Carries the open-defect list; the fixed list it checks for regressions is `skills/fix-finding/references/fixed-findings.md` |
| `agents/live-probe.md` | Answers one question against a running application, so the object tree (~16 KB for Assistant) never lands in the caller's context |
| `skills/` | The topic and procedure skills tabled at the top of this file |
| `hooks/no_coauthor.py` | A `PreToolUse` hook that refuses a commit whose message carries a Co-Authored-By trailer; `attribution.commit` is `""`, so the harness does not ask for one |
| `settings.json` | The allowlist for read-only and verification commands, and the hook. `liberaqt agents build` is **not** allowed (it writes the agent cache); commands naming `tests/e2e/libero` are `ask` |

The docs-only rule is the point of `qt-automation-tester`: a reviewer who has read `src/liberaqt/`
cannot tell you whether the documentation teaches the thing. It found, among others, that
`filter(has_not=...)` was a silent no-op and that the lexer broke every regex character class.

**No MCP server.** The only "external service" is a loopback socket the launcher itself opened,
and wrapping the protocol would re-expose `Session.call` as a tool surface, which `live-probe`
already is, at the right altitude.

## Documentation map

| Document | When to read |
|----------|--------------|
| `docs/ARCHITECTURE.md` | How the pieces fit together and why |
| `docs/ACTIONS.md` | Every action method: native vs synthetic, covered vs not, per-mode limits |
| `docs/PROTOCOL.md` | Adding commands, wire format |
| `docs/SELECTORS.md` | Selector grammar, matching rules, object maps |
| `docs/API.md` | Python API design philosophy |
| `docs/INJECTION.md` | Injection trade-offs and fallbacks |
| `docs/CHANGELOG.md` | What each version changed for users; the text of its GitHub release |
| `docs/ROADMAP.md` | What comes next, what 1.0 will mean, what could go wrong |
| `docs/OPEN_QUESTIONS.md` | Decisions with their reasons, and the questions still open |
| `docs/SECURITY.md` | What the agent lets a program do, and how to report a weakness |
| `docs/CONTRIBUTING.md` | Repo layout, house rules, making a release |
| `docs/troubleshooting.md` | Symptom → cause, for the failures that look like nothing |

`docs/` is also the mkdocs source (`mkdocs.yml`): `index.md`, `getting-started/`, `guide/` and
`reference/` are the user-facing half, and the table above is the reference half. **Both ship
inside the wheel** (`force-include` puts them at `liberaqt/_docs/`), so anything written into
`docs/` reaches users, and each final release publishes the site at
<https://sargis2000.github.io/LiberaQt/> (`.github/workflows/docs.yml`). `tests/e2e/qt/test_docs_examples.py` runs the code in
`docs/getting-started/first-test.md` as a test, and `mkdocstrings` renders `reference/api.md` from
the docstrings in `src/` — the other reason the docstring rules above are enforced. A docs build
erases its destination, so load `docs-site` before touching the `liberaqt docs` command, the
`force-include` or `mkdocs.yml`.
