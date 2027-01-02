---
name: libero-testing
description: Writing, running and debugging the Libero SoC suites in tests/e2e/libero - the page objects in libero_ui.py (LiberoApp, Project, Catalog, SmartDesign, LiberoStepError), which modules are read-only and which write projects, how long each takes, the startup block and the real-profile trap, Help going through ShellExecuteA, the out-of-process configurator and the 64-bit SmartTime child, the NLview canvas, the core census (LIBERAQT_LIBERO_CORES, LIBERAQT_LIBERO_DOWNLOAD, unlicensed and unsupported cores), the local list of Libero's own defects, and every Libero UI quirk already measured. Use before adding or changing a Libero test, before running any Libero suite, when a Libero test fails or hangs, and when deciding whether something is a LiberaQT bug, a test bug or Libero's own defect.
---

# Testing against Libero SoC

Libero SoC is the second ABI this project is proven on, and the one that finds the bugs: Qt 5.15,
MSVC, **32-bit**, a large commercial application from a vendor who has never heard of LiberaQT.
Measured on Libero SoC 2026.1, part `M2S005-1TQ144`, with a base-features-only license.

## What there is, and what it costs

| Module | Writes | Time | Notes |
|---|---|---|---|
| `test_libero_selectors.py` | no | ~10 s | `:has`, `:parent`, `ancestor()` with a negative control each |
| `test_libero_widgets.py` | no | minutes | New Project, Preferences, Tool Profiles, each cancelled |
| `test_libero_app.py` | no | minutes | Last two tests drop the connection and kill Libero: **keep them last** |
| `test_libero_tooling.py` | no | minutes | `doctor`, `inspect`, and the plugin in an inner `pytester` session |
| `test_libero_docs.py` | no | minutes | Help, Start Page links, About; online checks need the network |
| `test_libero_smartdesign.py` | yes | ~1 min | Slots of a self-painting widget, `std::string` parameters |
| `test_libero_configurator.py` | yes | minutes | `coreconfig.exe`, a child process with its own agent |
| `test_libero_smarttime.py` | yes | minutes | `smartsta.exe`, a **64-bit** child of a 32-bit parent |
| `test_libero_nlview.py` | yes | minutes | The schematic read through NLview's command language |
| `test_libero_synthesis.py` | yes | ~85 s | New project, SmartDesign, import HDL, synthesise, and no crash on closing |
| `test_libero_cores.py` | yes | 35 to 43 min | The census: every Catalog core in the vault |

```bash
python -m pytest tests/e2e -m "libero and not writes_disk"   # the read-only set
python -m pytest tests/e2e/libero -m writes_disk               # the rest; measured 7m14s without the census
LIBERAQT_LIBERO_CORES="corefifo,and2" python -m pytest tests/e2e/libero/test_libero_cores.py
```

A command naming `tests/e2e/libero` is `ask` in `.claude/settings.json` (a `-m` selection over
`tests/e2e` is not, so be deliberate with it): they take minutes, and the writing ones leave
projects under `C:\Users\Public\lqt_*`. Run one only when the task calls for it, and say which.
A Libero module needs the `_asked_for_by_path` backstop fixture (`pytest-internals` says why);
copy it from an existing module, and `tests/unit/test_tree_layout.py` checks it is there.

**Someone may have a Libero open.** Look for one before a run, never end one you did not start, and
clear old projects with `clear_projects(folder)`, which leaves alone whatever is open in a Libero.
The census used to empty its folder, the project someone had open in it included.

## Build on `libero_ui.py`

New tests use the page objects, one method per thing a user does, each checking its own outcome
and raising `LiberoStepError(step, reason)`: `LiberoApp.launch(lq)`, `libero.new_project(...)`,
`project.new_smartdesign(name)`, `libero.catalog()`, `catalog.find/download/is_installed`,
`design.instantiate/promote_all_pins/generate/delete`, `libero.show_tab(caption)`,
`libero.stray_dialogs()`, `libero.dismiss(window)`. The module docstring records how Libero's UI
really behaves; read it before changing any of them. The older modules predate it and keep their
own helpers. Selectors that name Libero's widgets live in `tests/e2e/libero/objects.yaml`.

## Getting Libero up

- **`LiberoApp.launch(lq)`, never a bare `lq.launch()`.** The agent answers `hello` long before
  Libero is usable: it blocks its GUI thread for well over ten seconds after starting. `launch`
  declines the update prompt ("Information" -> No, because Yes reaches out to the network), waits
  for the main window and then for idle. The pytest plugin's fixtures do the same through
  `STARTUP_SETTLE`.
- **The real user profile, always.** With an empty `HOME`/`USERPROFILE`, which `pytester` gives
  an inner session, Libero sat for minutes before showing any window. `test_libero_tooling.py`
  restores both for its inner run; anything new that starts Libero in a subprocess must too.
- **What is on screen right after launch varies**: a splash screen, a `QRollEffect`, the update
  prompt. Assert what a tool must do whatever it finds, never which window it found first.
- **Windows come and go while Libero works, and they are listed before the main one.** Use
  `main_window(app)`, which knows it by its title, and `titled(app)` to list windows: it passes over
  one that closes while it is being asked. A plain search for "the window with a menu bar" met the
  "Generating..." window (`Aqwidget::AqProgressBar`), which is there only while a core is made; its
  handle was stale one command later, and MIV_ESS failed in two runs of three.
- **Libero remembers its layout across sessions**, dock tabs included, so bring a tab to the
  front with `show_tab` every time, and put back any dock you toggle (`test_libero_app.py` does).
- Libero writes nothing to stdout or stderr: `app.logs` is empty. Its log is the Log dock
  (`libero.log()`, `libero.log_errors(since)`).
- Point the pytest plugin at it as `--liberaqt-exe=PATH`, with `=`: a separate value roots the
  run in Libero's install folder.

## Libero's UI, as measured

- **Ambiguity is real and comes in kinds.** Tool Profiles has six `QTableWidget#profilesTable`,
  one per stacked page, five hidden; the device page shows two tree views with the same headers;
  two Libero buttons are identical in class, text *and* objectName. Resolve with `:visible`, a
  scope, or an objectName, and expect `AmbiguousSelectorError` to be right.
- **Every wizard page exists from the start, hidden.** New Project has 17 combos, 1 visible on
  page 1; `:checked` counts the hidden pages' buttons too. Add `:visible`.
- **`fill()` writes, typing edits.** The part search filters on Qt's user-edit signal, which a
  written text does not emit: `fill("")` empties the field and leaves the filter in place. Clear
  it with keys.
- **A toolbar tooltip is a `QTipLabel` window**, and a hidden second toolbar duplicates every
  button, so a tooltip selector needs `:visible`. The first window to appear on hover can be a
  `QRollEffect`, not the tip.
- **Typing a path opens a `QCompleter` popup whose mouse grab swallows the next click**
  (SmartTime's and the synthesis flow's file fields). Press Escape before clicking on.
- **With no project open, File > Open... is disabled**, and most docks are hidden (Message and Log
  show). View > Windows toggles the rest.
- **The device table's last column carries a trailing carriage return** (LD-6). Strip it.
- **The SmartDesign canvas is NLview and paints itself**: nothing on it is in the object tree.
  Aim with NLview's `bbox`, confirm with `search`/`selection`, right-click with
  `context_menu(position=...)`. Promote to Top Level is a *pin's* entry; delete is the instance's
  menu entry (Ctrl+A and Delete do nothing). `libero_ui.py`'s docstring has the rest.
- **Two clicks at one spot are two clicks** since the agent stamps every command's first press
  later than the last (`input-model`). They used to arrive as a double-click, which runs a Catalog
  row's default action. A double-click is asked for with `double_click()`.
- **Help goes around Qt**: `base.dll` calls `ShellExecuteA`, so `capture_urls` relies on the
  import-table patch in `url_capture.cpp`. The Start Page's links go through `QDesktopServices`.

## Out-of-process windows

- **A core's configurator is `coreconfig.exe`**, a 32-bit Qt child that loads its own agent;
  `app.windows` never shows it. `app.wait_for_child_agent()` then `app.attach_child()`. It
  outlives Libero, so tear it down explicitly. Some configurators are not Qt programs at all
  (CoreDDS, CoreFIFO, CoreFFT): `UnsupportedCore`, not a failure.
- **MIV_ESS's configurator is a window inside Libero.** `_await_configurator` looks for both, a
  child and `configurator_window(app)`, and hands either back as a `Configurator`: the application
  to talk to, its window, and how to tell that it has closed.
- **SmartTime is `smartsta.exe` from `Designer/bin64/`, 64-bit.** It needs the 64-bit agent
  beside the 32-bit one, which is why plugin keys carry the bitness. Libero also runs a second,
  headless `smartsta.exe` as its timing engine; do not attach to that one.
- **The Netlist Viewer never constructs a `QGuiApplication`** when Libero starts it, so no agent
  ever loads into it. That is a fact about the process, not a bug to chase (`agent-loading`).

## The census, and Libero's own defects

`test_libero_cores.py` gives every core a row (pass, fail with step and root cause, unsupported,
unlicensed, duplicate, not in vault) and writes them to `<project>_cores.json` after every core.
Last full run (30 December 2026): 266 rows, 222 pass, none fails, 9 unlicensed, 9 unsupported, 26
not in the vault. So a row that fails now is news, about the page objects or the agent first.

- **Unlicensed is not failed.** After a configurator's OK, a modal "Warning" about an
  "unavailable HDL license" means this machine's license, not a defect (`Unlicensed`). Three cores
  (CoreCIC, CoreRSDEC, CoreRSENC) say nothing at all: they are offered as RTL only, and without the
  license their configurator is not in the vault. `unlicensed_configurator()` reads that from the
  core's description.
- **A core may need something chosen before OK.** Every oscillator of Chip Oscillators is off at
  first, and none of them is an error. `CHOICES` names what to tick, as entries of `objects.yaml`.
- **"Libero's defect" has been our mistake before.** MIV_ESS and Chip Oscillators stood in
  `LIBERO_DEFECTS.md` for weeks; one opens its configurator where nobody looked, the other wants a
  choice made. Before an `LD-n` entry, do the same steps by hand.
- **Slow is not failed.** CoreAXI4Interconnect took 50 s in one run and 78 s in the next; size
  timeouts for the slowest core measured and record per-step seconds, so slowness is a number.
- **Libero is 32-bit and can run out of memory** over a long run (LD-3). The census records memory
  after every core, relaunches Libero once if it exits, and retries that core.
- **When Libero itself misbehaves, record it and move on.** Add an `LD-n` entry to
  `tests/e2e/libero/LIBERO_DEFECTS.md` (steps, expected, actual, evidence, census outcome,
  status), make the test classify the case quickly with the dialog's text, and do not dig further
  or work around it: the user reviews that file. It is local, and git ignores it, because it is
  about another company's product: never commit it, and never delete it (`git clean -x` would). A
  short probe to *classify* is fine. A LiberaQT bug or a page-object bug is fixed as usual
  (`fix-finding`).

## Telling the three apart

| Looks like | Check first |
|---|---|
| a LiberaQT bug | does the same call work in Assistant (`tests/e2e/qt`)? If it fails there too, it is ours |
| a test bug | is the widget hidden, duplicated, or on another page? `:visible` and a scope fix most |
| a Libero defect | does it happen by hand, with no agent? Then it is an `LD-n` entry |

An agent that never attaches to Libero is almost always the wrong agent: it needs
`qt5.15-windows-x86-msvc2019`, and `liberaqt doctor <libero.exe>` says whether it is installed.
After changing `agent/`, rebuild that ABI (and the 64-bit one for SmartTime) before believing a
Libero run, since an installed agent is a binary in the cache (`agent-release`).
