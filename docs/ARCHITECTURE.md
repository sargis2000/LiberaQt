# LiberaQT — Architecture

`liberaqt` is an open-source, Python-only UI automation tool for Qt desktop applications.
A driver process in Python talks to an agent loaded inside the application under test, and the
thing it addresses is the application's live `QObject` tree.

Target Qt versions for v0: **Qt 5.15** and **Qt 6.5 and later**. Target platforms: **Windows** and
**Linux**.
Both **QWidget** and **QML / Qt Quick** are in scope from day one; Qt Quick discovery, keys and
screenshots work, and mouse input at Qt Quick does not yet.

---

## 1. Big picture

```
+------------------------------+         +--------------------------------------+
|  Python test process         |         |  Application Under Test (AUT)        |
|                              |         |                                      |
|  pytest / your script        |         |   +--------------------------------+ |
|    `-- liberaqt (client)     |  JSON   |   | liberaqt agent (C++ Qt plugin) | |
|          `-- Transport ------+-------->|   |  * TCP/JSON server             | |
|              (TCP loopback)  |<--------+---|  * Object registry             | |
|                              |  events |   |  * Selector engine             | |
|                              |         |   |  * Input synthesis             | |
|                              |         |   |  * Widget + Quick backends     | |
|                              |         |   |  * Recorder (event filter)     | |
|                              |         |   +--------------------------------+ |
+------------------------------+         +--------------------------------------+
```

Three components:

1. **`liberaqt` (Python package)** — what users `pip install`. Public API, selector parsing,
   auto-waiting, assertions, process launching, pytest plugin, recorder/codegen, CLI.
2. **`liberaqt-agent` (C++ Qt library)** — loaded inside the AUT. It is the only piece that
   touches Qt internals. Compiled once per (Qt version, platform, compiler ABI) combination and
   shipped as a downloadable binary.
3. **Wire protocol** — line-delimited JSON over a loopback TCP socket. See `PROTOCOL.md`.

### Why an in-process agent rather than OS-level automation?

Accessibility-based drivers (UIAutomation / AT-SPI) are flaky on Qt: QML exposes very little,
custom-painted widgets expose nothing, and there is no way to read arbitrary properties or call
slots. The only way to reach them is from inside the process, which is what the agent is for. It gives us:

* the full `QObject` tree, including non-visual objects,
* every `Q_PROPERTY` on every object, read **and** write,
* invokable slots and QML methods,
* real `QEvent` delivery with correct posting semantics,
* the Qt event loop for reliable "is the UI idle?" synchronisation.

---

## 2. Component breakdown

### 2.1 Python client (`src/liberaqt/`)

| Module | Responsibility |
| --- | --- |
| `transport.py` | Framed JSON over TCP, request/response correlation, event demultiplexing, timeouts. |
| `protocol.py` | Command name constants, payload helpers, protocol version check. |
| `launcher.py` | Spawns the AUT with the correct injection environment; handshake, stdout/stderr capture, teardown. |
| `agent_registry.py` | Resolves which prebuilt agent binary matches the AUT Qt version/platform/ABI. |
| `application.py` | `Application` handle: windows, screenshots, close, logs, `evaluate()`. |
| `window.py` | Window handle: geometry, activate, close, root locator. |
| `selectors.py` | Parses the selector mini-language into a JSON query object. |
| `locator.py` | Lazy `Locator`: chaining, `.nth()`, `.filter()`, actions, property access. All actions auto-wait. |
| `expect.py` | Retrying assertions (`expect(loc).to_be_visible()`). |
| `waits.py` | Retry engine, timeout policy, `wait_for_idle()`. |
| `mouse.py` / `keyboard.py` | Low-level input for cases where locator actions are not enough. |
| `spy.py` / `codegen.py` | Recorder client + Python source generation. |
| `cli.py` | `liberaqt doctor / inspect / record / agents`. |
| `pytest_plugin.py` | Fixtures, screenshot-on-failure, `--liberaqt-*` options. |

Design rules for the client:

* **Synchronous API only.** Test authors write plain, blocking code. Concurrency lives in the
  transport thread. (An async API can be layered later; the protocol is already async underneath.)
* **Lazy locators.** `window.locator(...)` performs no I/O. Resolution happens at action time and
  is retried until the auto-wait timeout expires. This removes most of the flakiness that
  `find_element`-style APIs have.
* **No Qt dependency in the client.** `pip install liberaqt` must not need PyQt/PySide.

### 2.2 C++ agent (`agent/`)

| Unit | Responsibility |
| --- | --- |
| `agent_plugin` | Entry point. Instantiated by Qt during app startup; arms a zero-delay timer so the server starts once the event loop runs. |
| `server` | Listens on `127.0.0.1`, newline-delimited JSON, one client at a time, token auth. |
| `loopback` | The system's own sockets behind `server`, driven by the application's event loop. Not QtNetwork: that would be one library more than many applications ship. |
| `dispatcher` | Command table; validates params; runs handlers on the GUI thread. |
| `object_registry` | Assigns stable string handles to `QObject*`; cleans up on `destroyed()`; resolves handle -> object. |
| `item_handles` | Handles for the rows and cells of item views, which are not objects: works out which one a handle names each time it is used. |
| `meta_invoke` | Calls a slot or `Q_INVOKABLE` method by name, converting arguments and the return value. Plain public functions are invisible to moc, so it reports what *is* invokable instead of failing blankly. |
| `selector_engine` | Walks the object tree, evaluates predicates, orders matches deterministically. |
| `widget_backend` | QWidget specifics: geometry mapping, item views (index -> rect), menus, model data. |
| `quick_backend` | Qt Quick specifics: `QQuickItem` tree, keyboard focus and key delivery, grabbing a window and cropping an item from it, attached properties, QML ids, JS evaluation. Mouse input at Qt Quick is not delivered yet. |
| `input_synth` | Mouse/key/touch/wheel synthesis, drag and drop, IME text input. |
| `screenshot` | `QWidget::grab`, `QQuickWindow::grabWindow`, item-level crops, PNG encode. |
| `recorder` | Global event filter that streams semantic user actions to the client for codegen. |
| `idle_tracker` | Heuristic "UI is settled" signal: the event loop keeps up (a timer's tick arrives on time, by the application's own time) for `quiet_ms`, then one more turn. Animation and network checks are hooks that report nothing yet. |

**Threading rule:** the agent has no thread of its own. The socket, the dispatcher and every
handler run on the GUI thread, from the application's event loop, which is the only thread a
`QObject` of its interface may be touched on. So an application that is busy answers late, which the
client reports as a timeout, and a handler must never wait for anything.

**ABI rule:** the agent is a Qt plugin, so it must be built with the same Qt minor version and the
same compiler/stdlib as the AUT. `agent_registry.py` picks the right binary; `liberaqt doctor`
diagnoses mismatches. See `INJECTION.md`.

---

## 3. Injection

Primary mechanism (no source changes, no ptrace, no admin rights): **Qt generic plugins**.

Qt instantiates every plugin named in `QT_QPA_GENERIC_PLUGINS` during `QGuiApplication`
construction. The launcher sets:

```
QT_QPA_GENERIC_PLUGINS=<one key per installed agent>,liberaqt
QT_PLUGIN_PATH=<every installed agent's plugins dir>
LIBERAQT_PORT=0                 # 0 => bind an ephemeral port
LIBERAQT_PORT_DIR=<temp dir>    # each agent writes <pid>.port here
LIBERAQT_TOKEN=<random>
QT_ENABLE_HIGHDPI_SCALING=0     # unless it is set: no scaling to the screen
LD_LIBRARY_PATH=<app's Qt lib dir>   # Linux only: for Qt libraries the app has not loaded yet
```

Each agent build advertises a key naming its Qt version, pointer size and compiler
(`liberaqt_5_15_64_msvc`), because Qt binds a plugin key to exactly one library: while every
build claimed only `liberaqt`, the first directory on the path owned the key and every other ABI
in the process tree was locked out in silence.

This works for Qt 5.15 and for 6.5 to 6.13, on Windows and Linux, for both widget and QML apps, and
requires nothing from the application. Fallbacks (`LD_PRELOAD`, Windows DLL injection for
attach-to-running, and an opt-in in-app `LiberaQt::start()` call) are described in `INJECTION.md`;
none is implemented yet.

---

## 4. Object identification

Two layers, which is what makes a suite maintainable at scale:

1. **Selectors** — an inline mini-language (`QPushButton#okButton[text='OK']`) or a dict.
   See `SELECTORS.md` for grammar and matching rules.
2. **Object map** — an optional `objects.yaml` mapping symbolic names to selectors, so a UI change
   is fixed in one file instead of fifty tests:

   ```yaml
   login.username: "QLineEdit#usernameField"
   login.submit:   "QPushButton[text='Log in']"
   ```

   ```python
   window.obj("login.submit").click()
   ```

Matching is **deterministic**: candidates are collected in depth-first tree order, so `.nth(0)`
means the same element on every run. Each object is collected once, where the walk first reaches
it, although a Qt Quick item drawn outside its QObject parent and an object inside nested scopes
can each be reached along several paths.

---

## 5. Synchronisation model

Every action follows the same loop, bounded by `timeout` (default 5 s):

1. Resolve the selector to exactly one object (retry while 0 matches; fail on ambiguity unless
   `.nth()` / `.first` was used).
2. Check actionability: exists -> visible -> enabled -> not obscured -> non-empty geometry.
3. Perform the action.
4. Wait for idle: event queue drained, one extra event-loop turn. Running animations and pending
   network replies (opt-in) belong here too, but the agent does not detect either yet.

Steps 1-2 retry on a 50 ms poll. Failures raise structured exceptions with a dump of near-miss
candidates ("found 3 QPushButton, none with text 'OK'; closest was 'Ok'").

---

## 6. Recording

`liberaqt record ./app` launches the AUT with the agent in recorder mode. The agent installs an
application-level event filter, converts raw events into semantic actions (click on the widget that
actually handled it, text committed on focus-out, item-view row selected), computes the most robust
selector for the target, and streams them. The Python side renders a runnable pytest file.

Selector ranking during recording: `objectName` > accessible name > unique type+text >
type + index within a named ancestor. Anything that resolves to a position-only match is emitted
with a `# TODO: brittle selector` comment.

---

## 7. Packaging and distribution

* `pip install liberaqt` -> pure-Python client + CLI, no agent binaries.
* `liberaqt agents install <exe>` -> reads the Qt version, architecture and compiler from the
  application and downloads the matching prebuilt agent from GitHub Releases into a user cache
  dir; `--tag <tag>` names one outright.
* Optional platform wheels (`liberaqt-agent-qt67-manylinux`, `-win64`) for air-gapped CI.
* Building the agent from source is one CMake invocation against any Qt install; documented for
  users whose Qt build has a custom ABI.

License: **Apache-2.0** (permissive, patent grant, safe for commercial adoption — the agent is
loaded into proprietary applications, so a copyleft licence would raise a combined-work question
that stops legal review even when the answer is no).

---

## 8. Non-goals for v0

* Languages other than Python.
* Mobile (Android/iOS) and embedded targets.
* Qt versions other than 5.15 and 6.7.
* Image/OCR-based matching (deliberately deferred — object-based matching first).
* Remote/distributed execution grid.
