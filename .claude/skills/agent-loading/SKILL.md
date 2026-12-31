---
name: agent-loading
description: Why the liberaqt agent does or does not load into a process, and the rules that decide which agent a launch picks - the injection environment, how the application's own Qt is found (beside it, through its DLLs, on PATH or LD_LIBRARY_PATH), Qt minor-version, compiler-family and debug-build matching in agent_registry.resolve(), the version fallback and its steps, per-ABI plugin keys (liberaqt_<qt>_<bits>_<compiler>, and _widgets) that CMake and plugin_key_for() must agree on, what is different on Linux, starting through a script or an AppImage, how close() lets an application quit, child processes that load their own agent, liberaqt doctor's classifications, and QCoreApplication-only processes that never load one. Use whenever an agent never attaches (no port file, no error, launch times out), a Qt application is refused or called not one, app.child_agents is missing a child, doctor reports STALE or no matching agent, or you edit launcher.py, agent_registry.py, liberaqt_plugin.json.in or the plugin key, or add support for a new Qt version, compiler or architecture (including Libero's 32-bit and 64-bit tools).
---

# Agent loading: which agent, and why none

The agent is a Qt generic plugin. Qt either loads it or quietly does not, and almost every way of
getting this wrong ends the same way: **no agent, no port file, no error anywhere.** What
`launch()` says about it was worked out by the client from the outside: a library that the agent
needs and the application does not bring (`load_problems`), how the process ended, its last words,
and a hint for the endings that were seen before (`_exit_hint`). Where it has nothing to say,
diagnose by elimination, in the order below.

## Diagnosing an agent that never attaches

1. **`liberaqt doctor <exe>`.** It reads the `QLibraryInfo::build()` stamp Qt writes into
   whichever binary carries QtCore, so linkage, Qt version and compiler are read, not guessed.
   It classifies the binary into one of four outcomes:
   - **dynamic Qt**: injectable. It reports whether a matching agent is installed and, when none
     is, names the toolchain needed. An agent for the right Qt but the wrong compiler will not
     load.
   - **static Qt**: *never* injectable by any mode. There is no plugin loader, and a second Qt
     copy in one process is undefined behaviour. Only the embedded build (`docs/INJECTION.md`
     §4) would work, and it is not implemented.
   - **no Qt**: not a Qt application.
   - **cannot tell**: a script or an AppImage. It only starts the application, so its Qt has to be
     named (`qt=`, `--qt`). It used to be called "not a Qt application", and is drivable.
2. **Does the process ever build a GUI?** This is the outcome `doctor` cannot see. Generic plugins
   are instantiated by the QPA platform plugin, which only exists once a `QGuiApplication` is
   constructed. So a `QCoreApplication`-only process reads the injection environment and acts on
   none of it. Libero's Netlist Viewer is the worked example: the same binary attaches when
   launched with `-s <script>` (QtGui and QtWidgets load) and never does when Libero starts it
   (QtCore alone). Launch such a tool yourself rather than attaching to the one the application
   spawned; `Win32_Process.CommandLine` gives the parent's arguments.
3. **Is there an agent for this exact ABI?** That means Qt minor version, pointer size *and*
   compiler family. Do not assume one ABI per application tree: Libero is 32-bit and spawns a
   64-bit `NetlistViewer.exe` and a 64-bit SmartTime. Of the 54 Qt applications it ships, 44 are
   x86 and 10 x86_64, all Qt 5.15. Install an agent per ABI. The launcher puts every installed
   plugin directory on `QT_PLUGIN_PATH`, so a child of either architecture can find one.
4. **Is the key really in the binary?** `liberaqt doctor` (no argument) checks every installed
   agent and marks one that lacks its own plugin key `STALE`. Agents live in the cache, not the
   checkout, so a fix that has been pulled is not installed until each ABI is rebuilt.
5. **Does the application bring what the agent needs?** QtCore, QtGui and QtWidgets, and Qt Quick
   only for the plugin that drives QML. `doctor <exe>` lists what is missing. Nothing else may be
   added to that list lightly: with QtNetwork on it, an application without one got no agent, and
   on Linux the loader took the system's QtNetwork instead, of another Qt, and Qt ended the
   application: "Cannot mix incompatible Qt library". `loopback.cpp` exists for that reason.
6. **Ask Qt.** `QT_DEBUG_PLUGINS=1` makes Qt narrate every plugin it considers and why it refuses
   one. A child's output does *not* reach `app.logs`, because it does not inherit the parent's
   pipe, so read it from the child itself.

## Linux: what failed there and never on Windows

- **"Qt unknown".** `ldd` lists QtCore by soname, `libQt6Core.so.6`, which carries the major
  version only, so `detect_qt_version()` matched nothing and every Linux application was
  refused. It now follows the soname to the real file (`libQt6Core.so.6.7.2`) or reads that
  file's build stamp, which also supplies the toolchain `resolve()` matches on.
- **An agent that cannot resolve its own Qt.** A `dlopen`'d plugin does not inherit the
  executable's `RUNPATH`, so whatever the agent needs and the application has not loaded is looked
  for in the system. With Qt outside the system path -- any online-installer or aqt kit -- Qt
  dropped the plugin in silence. `launch()` prepends `agent_registry.qt_library_dir(exe)` to
  `LD_LIBRARY_PATH`. A script or an AppImage does not say where its Qt is, so an application in QML
  behind one gets no agent that knows Qt Quick: launch the program itself.
- **A distribution's own Qt.** Its private functions carry a version tag of the distribution's
  (`Qt_5.15.13_PRIVATE_API`), and an agent that linked them ended the application with "undefined
  symbol". `compat.h` looks them up by name instead (`platformInput()`, and `privateGuiSymbol()` for
  those of drag and drop), so one agent serves all.
  `agent-release` has the rest of what a Linux agent may not ask of a system.
- **The platform.** On a desktop with Wayland, `_choose_platform()` starts the application on X11
  (`QT_QPA_PLATFORM=xcb;wayland`) unless the user chose: on Wayland no window knows where it is or
  that it is minimized. It also makes `xvfb-run` work there, whose display applications ignored
  otherwise. Menus are no reason any more (`input-model`, "On Wayland itself").
- **Qt 5 offscreen has no OpenGL** without a display, which ends a Qt Quick application as it
  opens its window. `QT_QUICK_BACKEND=software` is set for it. Qt 6 does that by itself.

## How `resolve()` picks an agent

The rules live in `agent_registry.resolve()`. Each one is there because its absence produced a
wrong agent that still looked like it worked.

- **First it finds the application's QtCore, as the system will** (`_qtcore_of`), in the
  environment that the launch gives it: with `ldd` on Linux, and on Windows through the import
  tables of the program and of the DLLs it brings, in its own folder and on `PATH`. Until
  0.1.0.dev8 Windows looked in the `.exe` and its folder alone, and neither platform at `env=`. A
  program just built, with Qt on `PATH`, used "Qt 6.?"; one whose code is in a DLL was no Qt
  application (Qt's own `qmltestrunner` was refused so). DLLs of Windows itself are not followed.
- **A debug build with MSVC takes a debug agent, and nothing else does.** Such a kit has two builds
  of Qt, `Qt6Core.dll` and `Qt6Cored.dll`, and Qt lets no plugin of the other into either: "Cannot
  mix debug and release libraries". The agent's own import table says which it is
  (`is_debug_agent`), since the tag does not. Only release agents are published, so
  `BinaryReport.debug` ends in advice, and `getting-started/install.md` has the recipe for a debug
  one. Qt makes no such check with MinGW or on Linux.
- **The compiler family must match, not just the Qt version and platform.** `resolve()` reads the
  toolchain from the binary's build stamp (`inspect_binary().toolchain`) and keeps only agents of
  that family (`compiler_family()`: MSVC 2015, 2019 and 2022 are one family; MinGW is another, and
  LLVM's MinGW a third). **On Linux there is one**, whichever compiler was used: OpenMandriva builds
  its Qt with Clang, the published agent drives it, and its applications were refused until this. It
  once ignored the compiler. With both `qt5.15-windows-x86-mingw` and `-msvc2019` installed, Libero
  (MSVC) got the MinGW agent, whichever sorted first. The Libero suite still passed, because the
  launcher lists every installed agent's key, the MinGW load failed first, and Qt fell through to
  the MSVC one. Meanwhile `doctor` reported the wrong agent outright. If only the wrong compiler is
  installed, `resolve()` now refuses and says so.
- **On Linux the C library must match as well.** The published agents are glibc's, and Alpine's is
  musl, which the tag does not say: the plugin names its library (`_c_library_of`), and this
  Python's own ABI tag names the system's (`_on_musl`). `doctor` said OK there, and the launch then
  failed with nothing but "did not report a port". An agent built on Alpine works.
- **The version rule is asymmetric.** Qt lets a plugin built against an older minor version in, and
  refuses a newer one, silently. So the fallback only ever looks *downwards*: it takes the newest
  installed agent that `loads_into()` the application, and otherwise says which agents it would not
  use and why.
- **And it has steps, because Qt's promise is about its public interface.** The agent also uses
  `QWindowSystemInterface`, which is private and moves *within* a major release. Qt 6.7 renamed
  `handleWindowActivated` to `handleFocusWindowChanged`, so an agent for 6.5 serves 6.5 and 6.6,
  and one for 6.7 every version since, up to 6.13. `PRIVATE_API_CHANGES` holds the steps. This skill
  said 6.6 for months, and the tests pinned it: the 6.5 agent loaded into a 6.7 application on
  Linux, answered, and ended it at the first click. **A new Qt minor version is measured before it
  is believed**, with both suites and both kinds of agent.
- **Of two that fit equally, the newer one runs.** MSVC 2015 and 2019 builds share a plugin key, and
  Qt takes the first library on the path that has it. `installed()` puts the newest of them first;
  by name that was an old local 2015 build, however many releases were installed beside it.
  `agents list` marks the other one `not used`.
- **Behind a script, the processor is not known**, so `resolve()` takes an agent for either there. A
  32-bit application started by a script was refused, with its agent installed.
- **Nothing is published for Qt 6.0 to 6.4**, which Ubuntu 22.04 and 24.04 and Debian 12 package,
  nor for Alpine, nor for ARM. An agent can be built there (`agents kits` lists the distribution's
  own Qt).

Exercised: Qt 5.15 and every minor version from 6.5 to 6.13, selected with `--liberaqt-qt-bin`;
`docs/guide/linux.md` lists what was run where.

## Plugin keys: one key per ABI

Qt binds a plugin key to exactly one library: `qLoadPlugin` takes the first match on the path and
never tries a second. While every build advertised only `liberaqt`, the first directory listed
owned the key and every other architecture was locked out. The environment was delivered and the
plugin was present, but no agent loaded, no port file appeared and nothing reported an error.

**Pointer size alone does not identify an ABI**, which cost a second round of the same bug. A
64-bit MinGW build and a 64-bit MSVC build both claimed `liberaqt_64`, and installing the former
stopped SmartTime, an MSVC application, from finding the latter. What distinguishes two mutually
unloadable plugins is Qt minor version, pointer size *and* compiler, so the key carries all three:
`liberaqt_5_15_64_msvc`, `liberaqt_6_7_64_gnu`, `liberaqt_5_15_32_msvc`.

- `agent/CMakeLists.txt` generates the key into `liberaqt_plugin.json` (from
  `agent/src/liberaqt_plugin.json.in`) via `configure_file`. `plugin_key_for()` in
  `agent_registry.py` derives the same string from an install tag. **The two must stay in step.**
- The same CMake variable is compiled in as `LIBERAQT_PLUGIN_KEY`, so the hello banner's
  `capabilities["abi_key"]` names the key the plugin was really loaded under. It used to rebuild
  the key from pointer size alone and report `liberaqt_64`, so every agent described itself
  wrongly. An agent that still says `liberaqt_64` predates the fix.
- The launcher names every installed agent's keys in `QT_QPA_GENERIC_PLUGINS`, so each process asks
  for the one it can load and is refused the rest harmlessly.
- **Every build is two plugins.** `liberaqt` links Qt Quick, so it cannot load where that is not
  shipped, and `windeployqt` leaves it out of an application that does not use it. So
  `liberaqt_widgets` is built from the same sources without it, under the key with `_widgets` at
  its end, and is asked for second. `capabilities["abi_key"]` and `["quick"]` say which one works.
- **One agent to a process.** Both of a build's plugins load into an application from a kit, and Qt
  also takes one built against an older Qt. Two servers then stood behind one port file, and the
  older agent ended a 6.7 application at the first click. The first to be constructed leaves a
  property on `qApp`, and the others stay dormant (`agent_plugin.cpp`).
- **After changing anything here, check the key is really in the binary** with `liberaqt doctor`.

## Starting it, and ending it

- **What is launched need not be the application.** A name on `PATH`, a link and a script all work.
  Behind a script, the process that carries the launch's token is the application
  (`_application_behind`): `app.pid` is its own, and `close()` and `kill()` end it as well as the
  script. A script that left it in the background has ended long before.
- **The agent answers from the GUI thread**, so an application that is busy starting has reported
  its port and says nothing yet. The greeting may take what is left of the `timeout=` of `launch()`
  or `attach_child()`, at least 10 s. It used to be 5 s, and 10 s for a child, whatever `timeout=`
  said; Assistant's first start, as Linguist's manual, took up to 29.
- **An application may end between its port and its greeting**: `ended_early()` turns the lost
  connection into what really happened, with the exit code and the last output.
- **`close()` waits for an application that is quitting.** `session.quit` answers whether it is
  going to (`compat::quitApplication`), as soon as that is known: the windows are closed first, and
  one may refuse, or ask whether to save. Up to 0.1.0.dev8 the process was terminated the moment it
  had agreed. Measured with Linguist on Linux: it never once saved its settings, and left their lock
  behind 20 times of 20, six of them empty. Qt respects an empty lock for 30 s, so the next
  application froze as it saved something, which looked like a blocked GUI thread in one run of
  twenty-four.
- **Qt 5 does not close the windows itself**, and `QCoreApplication::quit()` there ends the event
  loop with all of them open. Assistant then keeps no change of its layout, Designer asks nothing
  about an unsaved form, and Libero crashed 3 times of 3 after a synthesis, in `QObject::thread()`:
  the test passed, and only Windows' event log had it. So the agent closes them
  (`closeWindows()`), and the synthesis test looks at the exit code.

## Child processes

Every Qt child the application spawns inherits the injection environment and loads an agent too.
That is not a leak. It is the only way to reach a window that is not in the application at all:
Libero's IP core configurator is a separate `coreconfig.exe`, invisible to Libero's own agent.

- `app.child_agents` lists the children that wrote a port file and are still running, and
  `app.attach_child()` connects with the same inherited token. See
  `tests/e2e/libero/test_libero_configurator.py`.
- **A port file outlives its process.** The agent never deletes it, and a killed process could
  not, so `LaunchedProcess.agents()` checks each pid (`launcher.pid_alive`) and removes an exited
  one's file. Without that, a configurator closed a moment ago stayed listed and
  `wait_for_child_agent()` handed it straight back for the next core.
- **The port file is keyed by pid** (`<pid>.port` in `LIBERAQT_PORT_DIR`) for exactly this
  reason. One shared path meant the child silently overwrote the parent's port.
- Every such child stands up its own server, and a child may outlive the parent, because cleanup
  only terminates what the launcher started.
- Attaching works today for `coreconfig.exe`, SmartTime (`smartsta.exe`, the first
  cross-architecture case proven), `IOEditor`, `FPExpress`, `sdbg`, `pa5pllgui`, `IOAdvisor` and
  `stce`. The rest of Libero's tools mostly want arguments, as `coreconfig.exe` does.

## Other injection modes

Fallbacks such as LD_PRELOAD, Windows DLL injection and opt-in embedding are described in
`docs/INJECTION.md` but **not implemented**: `agent/preload/` and `agent/injector_win/` hold a
README each and no source. Generic-plugin injection is the only mode that works today.

## Where it is tested

None of this needs Qt to unit-test, because the PE import parser and the build-stamp parser take
bytes rather than paths, and any program that writes a port file can stand in for an application:
`tests/unit/test_agent_registry.py`, `test_agent_resolution.py`, `test_agent_libraries.py`,
`test_abi_keys.py`, `test_plugin_path.py`, `test_port_directory.py` and `test_launching.py`.

Whether a real process then loads the agent is only answered by launching one.
`tests/e2e/qt/test_launch_live.py` does so with a copy of Linguist that has no library but its own,
through scripts, and with several agents that would fit; for a cross-architecture change, use a
Libero child such as SmartTime (`tests/e2e/libero/test_libero_smarttime.py`).
