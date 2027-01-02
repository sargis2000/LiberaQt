---
name: agent-release
description: Build, install, version, update and publish liberaqt agent binaries, and make a release - the per-ABI CMake recipes for this machine (Linux, Windows MinGW for Qt 6.x, Windows MSVC 32-bit for Libero's Qt 5.15), the two plugins of every build, what a Linux agent may not ask of a system (glibc, OpenGL, a distribution's private Qt), building with a distribution's own Qt, liberaqt agents kits/build/install/update/list and what each update state means, the liberaqt-agent.json manifest and its configure-time revision, staged installs, replacing an agent that is in use, which release a client downloads from, the CI matrix that builds, smoke-tests and publishes eleven ABIs on a v* tag, final and development versions, the changelog and release_notes.py, the package version taken from the tag, and the upload to PyPI (release.yml, check_dist.py). Use whenever you need to rebuild or reinstall an agent after changing agent/ C++, get a fix onto other machines, edit agent_build.py, agent_install.py, the agents commands in cli.py, ci.yml, release.yml or the build settings in pyproject.toml, make or repeat a release, or work out why an installed agent shows as behind, damaged, "local build", "not managed" or "cannot tell".
---

# Building and shipping agents

An installed agent is a binary in the cache (`%LOCALAPPDATA%\liberaqt\agents\<tag>` on Windows,
`$XDG_CACHE_HOME/liberaqt/agents/<tag>` elsewhere). `LIBERAQT_AGENT_PATH` names a directory of
`<tag>/` prefixes that shadows the cache. A checkout never updates either, so after any change
under `agent/`, rebuild every ABI you will verify against. Whether the right one then *loads* is
`agent-loading`'s subject.

## The quick path

```bash
liberaqt agents kits                 # Qt kits on this machine an agent can be built from
liberaqt agents build --tag <tag>    # configure, build, install, verify
liberaqt agents list                 # tag, revision, and where each came from
liberaqt doctor                      # every installed agent; one missing its own key is STALE
```

`agents build` derives the tag from the kit that was really configured, reconfigures every time so
the revision is current, and checks the installed binary for its plugin key before reporting
success, then says whether a launch will load it. The binary checked is the one at the install
prefix: it used to be looked up by tag on the search path, so a `--prefix` build was checked, and
reported as `installed -> <the cache>`, through the cache's older copy, and a build into the cache
through a `LIBERAQT_AGENT_PATH` copy shadowing it. `--prefix` is one agent's directory, so `--all`
refuses it (every kit used to be installed over the last), and `--dry-run` prints an MSVC
build's script, where it used to print nothing. To try a build without touching the cache, use
`--prefix <dir>/<tag>` and launch with `LIBERAQT_AGENT_PATH=<dir>`. Its MinGW matching
(`find_mingw()` in `agent_build.py`) is narrower than it sounds: a kit whose name carries a version
(`mingw81_64`) gets that MinGW, but Qt 6's plain `mingw_64` kit gets the *newest*
`Tools/mingw*_64`. That is right here only while GCC 11.2 is the newest installed; install a newer
MinGW and the Qt 6 agents silently link the wrong libstdc++. LLVM's kit takes
`Tools/llvm-mingw*_64`, and no other kit does; its agent passes the live suites on that kit's own
tools, with Clang's own remarks about Qt's logging macros as the only noise. It writes the agent
cache, so it is not pre-approved in `.claude/settings.json`; ask before running it.

**Every build is two plugins**, `liberaqt` and `liberaqt_widgets`: the same sources with Qt Quick and
without, since the first cannot load into an application that ships no Qt Quick (`agent-loading`).
Neither links QtNetwork, because an application without it would then get no agent; the sockets are
in `loopback.cpp`. MinGW 8.1, which builds the Qt 5.15 agents, hides `WSAPoll` and `pollfd` and wants
a non-const `timeval`, so that file uses `select()`.

## What a Linux agent may not ask of a system

The published agents are built on one Ubuntu, against Qt's installer kits, and have to load
wherever that Qt version runs. A library or a version that is missing there refuses the plugin
without a word. Until 0.1.0.dev8 the agents loaded on none of six distributions' own Assistants, and
on nothing as old as Ubuntu 20.04. What tied them down, each now checked by `agent_smoke.py`:

- **A newer glibc than Qt needs.** `std::shared_ptr` reads `__libc_single_threaded`, new in 2.32;
  `agent_plugin.cpp` brings a copy. They need 2.14 now. A newer compiler can add another such
  symbol, and the smoke test then names it.
- **Private functions of the kit's own Qt.** A distribution versions them its own way
  (`Qt_5.15.13_PRIVATE_API`, openSUSE `Qt_6.6.3_...`, Fedora `Qt_6.10_...`), so `PlatformInput` in
  `compat.h` finds them by name when it loads. Call a new one through that struct, never directly;
  `drag_and_drop.cpp` finds its two with `compat::privateGuiSymbol()`. Deriving from a private class
  links its functions as well.
- **C++'s `operator delete` out of QtCore**, which the 5.15 kit exports and no distribution does:
  `stdc++` is linked first.
- **libOpenGL and libGLX**, which Qt 6's CMake files add to whatever links QtGui.
- **Lazy lookup.** `-z now` has the loader refuse at once what would otherwise end the application
  at the first click, on a function that its Qt has renamed.

**A distribution's own Qt is a kit too** (`system_kits()`), once its development files are installed;
for the Qt 6.2 and 6.4 of Ubuntu and Debian it is the only way to an agent. It is found by its
`cmake/Qt6` directory, passed as `QT_DIR`, because CMake took Qt 5 for either when both were in
`/usr`. Two things a build needs only on Linux: `cmake/FindXKB.cmake` answers for xkbcommon, which
Qt 6 names and the agent does not use, and since Qt 6.10 the private headers are a CMake package of
their own (`GuiPrivate`). The arm64 kits' agents are tagged `aarch64`, as a launch looks for them.
Two systems have no published agent and take one that is built there: Alpine, whose C library is
musl (its `samurai` is Ninja), and ARM64, tried on Ubuntu 24.04 in an emulator.

## A debug agent, for a debug build with MSVC

Only by hand, with `-DCMAKE_BUILD_TYPE=Debug` and into a folder of its own, which
`LIBERAQT_AGENT_PATH` then names: `getting-started/install.md` has the recipe, `agent-loading` why.
It has the same tag and key as the release one, so in the cache it would replace that.

## By hand, per ABI

Use a separate build directory per ABI, because two configurations cannot share one. On Windows,
always pass `-G Ninja`: the "MinGW Makefiles" generator chokes on drive-letter colons. The install
layout must be `<prefix>/plugins/generic/liberaqt.{dll,so}`, since `QT_PLUGIN_PATH` is pointed at
`<prefix>/plugins`.

Linux:

```bash
cmake -S agent -B build/agent -DCMAKE_PREFIX_PATH=$QTDIR -DCMAKE_BUILD_TYPE=Release
cmake --build build/agent --parallel
cmake --install build/agent --prefix ~/.cache/liberaqt/agents/qt6.7-linux-x86_64-gcc
```

Windows, MinGW, Qt 6.7 (PowerShell). Use the MinGW the kit was built with; for 6.5 and 6.7 that
is GCC 11.2, and another GCC links a different libstdc++ than the application loads:

```powershell
$env:PATH = "C:\Qt\Tools\mingw1120_64\bin;C:\Qt\6.7.3\mingw_64\bin;$env:PATH"
cmake -S agent -B build/agent -G Ninja -DCMAKE_PREFIX_PATH=C:/Qt/6.7.3/mingw_64 `
      -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=C:/Qt/Tools/mingw1120_64/bin/g++.exe
cmake --build build/agent --parallel
cmake --install build/agent --prefix "$env:LOCALAPPDATA\liberaqt\agents\qt6.7-windows-x86_64-mingw"
```

Windows, MSVC 32-bit, Qt 5.15: what Libero SoC needs, and what was long believed impossible on
this machine. Visual Studio 2022 BuildTools **is** installed. Qt 5.15's 32-bit kit is
`C:/Qt/5.15.0/msvc2019`, because Qt names 32-bit kits without a suffix (`msvc2019_64` is the
64-bit one). MSVC toolsets v140 to v143 are binary compatible, so VS2022's compiler links fine
against a Qt built with 2019. Run this from `cmd` or a `.bat`, because `vcvarsall` sets the
environment only for the shell it runs in:

```bat
call "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvarsall.bat" x86
cmake -S agent -B build/agent-msvc32 -G Ninja -DCMAKE_PREFIX_PATH=C:/Qt/5.15.0/msvc2019 -DCMAKE_BUILD_TYPE=Release
cmake --build build/agent-msvc32 --parallel
cmake --install build/agent-msvc32 --prefix "%LOCALAPPDATA%\liberaqt\agents\qt5.15-windows-x86-msvc2019"
```

Driving an application afterwards does not need Qt on `PATH`, because the application loads its
own DLLs from its own directory.

## The manifest

An installed agent carries `liberaqt-agent.json` at its prefix root, generated by the agent's
CMake: revision (`git describe`), Qt version, plugin key, compiler, bitness, protocol.
`agent_install` adds `source` and `archive_sha256` when the bits came from an archive. Without a
manifest an install is an anonymous `.dll`, and "is mine older than the fix I pushed?" has no
answer. That is why every agent built before stamping reports its revision as `unknown` rather
than pretending.

**The revision is resolved at configure time**, so a bare `cmake --build` after a new commit that
touches nothing under `agent/` keeps the old value. Every hashed agent file is a configure
dependency, though, so an *edit* re-runs configure on the next build, and the `-dirty` flag and
the source hash follow it. `liberaqt agents build` reconfigures every time regardless.

**`source_hash` says what code a build holds.** `git describe --dirty` stamps a build from an
uncommitted fix `<sha>-dirty`, exactly like a build without it: this machine's agents read
`v0.1.0-dev.4-dirty` while carrying dev.5 code. So CMake also stamps a digest of `CMakeLists.txt`,
`cmake/*` and `src/*` (`agent/cmake/source_hash.cmake`, carriage returns removed, so Windows and
Linux checkouts agree), `agent_build.source_hash()` computes the same digest from a checkout, and
`tests/unit/test_agent_source_hash.py` runs the CMake script to hold the two together. Before a
live run, `tests/e2e/conftest.py` names every installed agent stamped with other sources than the
checkout. Builds from before the stamp have no `source_hash` and are not named. Commit before
building anyway: the hello banner reports only the CMake version, which does not change.

**Rebuild every installed tag, not just the one you test against**, and close every application
that has an agent loaded first: CMake cannot write over a DLL that Windows has loaded (`agents
install` and `update` can replace one, see below). Two installed tags can share
a plugin key (`qt5.15-windows-x86_64-msvc2015` and `-msvc2019` both advertise
`liberaqt_5_15_64_msvc`), and a process loads the newest of those, by the date of its file.
`agents list` marks the other `not used`.

## `liberaqt agents update`

```bash
liberaqt agents update --check        # what is behind; downloads nothing, exits 1 if anything is
liberaqt agents update                # refresh the ones that are
liberaqt agents update --tag qt6.5-windows-x86_64-mingw
```

`update` compares the installed `archive_sha256` with the **64-byte checksum** published beside
the archive, so checking every ABI costs almost nothing. `--check` exits 1 when something is
behind (the `ruff format --check` convention), so CI can gate on it. Every state is reported as
itself rather than collapsed into another:

| State | Meaning | Action |
|---|---|---|
| update available | a newer release exists | replaced |
| damaged | the binary on disk lacks its plugin key | replaced. The recorded checksum can only say "the release has not moved", never "these bits are intact", so the file itself is checked |
| local build | no published counterpart, usually *newer* than a release | left alone, even when damaged; `agents build` refreshes it |
| not managed | the build lives on `LIBERAQT_AGENT_PATH`, not in the cache | never written. Update used to read that copy and write to the cache it shadows, so it said "updated" on every run and never converged |
| could not check | unreachable, or the `.sha256` is not a checksum (an HTML error page served with a 200) | none. Kept distinct from a 404, which it used to be reported as |
| cannot tell | either no manifest, so it predates version stamping, **or** a 404 — the detail then reads "nothing published for this ABI at that location" (Qt 5.15 msvc2015 and the arm64 kits have no CI runner) | reinstall to get a manifest; nothing to do for a 404 |

Every state but "update available" and "damaged" exits 0, so `--check` passing does not prove a
local build has a fix: compare the revision `agents list` prints with the fix commit
(`git merge-base --is-ancestor <revision> <fix>`).

Update considers only `agent_registry.effective()`, one build per tag (the one a launch uses), and
never `installed()`, which lists a tag once per directory.

## `liberaqt agents install`

**Given the application, it reads the tag from it** (`agent_registry.install_tag_for`): Qt
version, target architecture and compiler from `inspect_binary()`, composed by the same
`suggested_tags()` that `resolve()`'s advice uses, so the tag installed is the tag a launch looks
for. It then runs `resolve()` and prints what a launch will load -- which is not always what it
just installed, when `LIBERAQT_AGENT_PATH` shadows the cache. The form from parts
(`--qt`/`--compiler`) defaulted to Qt 6.7 and gcc for the *host*, so on Windows it could only
fail and for 32-bit Libero it could never be right; measured on this machine, `install <exe>`
picks the right tag for Libero and five Assistants across 5.15/6.5/6.7, MSVC/MinGW, x86/x86_64.
A Qt minor without an agent gets the newest `SUPPORTED_QT` at or below it in the same major (the
downward-only rule `resolve()` enforces); a `--compiler` from another family than the binary's,
or a `--qt` newer than its own, is refused before anything is fetched.

**It validates before it replaces.** It unpacks into a dotted staging directory beside the cache
(the registry skips dotted names), checks *those* bits rather than `installed()`'s first match for
the tag (which may be a copy on `LIBERAQT_AGENT_PATH`), stamps the manifest, and only then swaps
the new prefix in. It used to delete the live prefix first, so a refused reinstall destroyed a
working agent and left the refused one in its place, provenance and all, which `doctor` then
reported as a match.

**It replaces an agent that a program is using.** Windows refuses to delete a loaded DLL but lets
its folder be renamed, so `_swap_in()` moves the old prefix aside (`.liberaqt-discarded-*`, which the
registry skips), puts the new one in its place, and a later install or removal deletes what could
not go yet. It used to delete the old one where it stood: with the application still running, the
command ended in a raw `PermissionError` and left half an agent. A file that somebody has opened,
rather than loaded, keeps its folder where it is; then nothing is changed and the message says so.
`agents remove` goes the same way, and only into the cache: what `LIBERAQT_AGENT_PATH` names is
the user's own build, which it used to delete.

A `--tag` that is not tag-shaped (`qt<minor>-<platform>-<arch>-<compiler>`) is refused. It
becomes a directory name, and `--tag ../../x` used to unpack outside the cache.

Archives live at `<base>/<tag>.zip`, with an optional `<tag>.zip.sha256`. **The default base is the
client's own release** (`default_base_url()`): 0.1.0 downloads from `releases/download/v0.1.0`, and
`release_tag()` spells a version as its tag. Client and agents of one release were tested together,
so whoever pins the package gets the agents that belong to it. Up to 0.1.0.dev10 everybody got the
newest release's, so a pinned client changed its agents whenever something was published. A client
installed from a commit still takes `releases/latest`, GitHub's alias for the newest final release.
`LIBERAQT_AGENT_BASE_URL` overrides the base (for an internal share), and `--from` overrides
everything for a one-off. `liberaqt doctor` marks an agent of another release `[from <revision>]`, and a launch warns of it.

## Publishing: how a fix reaches everyone else

Tag a release. Pushing a `v*` tag runs the `publish` job in `.github/workflows/ci.yml`, which
attaches the archives to the release. Pushing a tag is outward-facing, so confirm with the user
first. `publish` needs `client`, `packaging` and every `agent` leg green, so a red leg anywhere --
the Python unit jobs included -- means no release at all. The run's last jobs then start
`release.yml`, which uploads the package to PyPI (below), and for a final version `docs.yml`, which
publishes that tag's documentation (`docs-site`).

**There are two kinds of tag, and the hyphen tells them apart.**

| | `v0.2.0` | `v0.2.0-rc.1`, `v0.2.0-dev.1` |
|---|---|---|
| GitHub | the latest release | a pre-release; "latest" stays where it was |
| PyPI | what `pip install liberaqt` installs | only by its number, or with `--pre` |
| the published site | moves to it | stays |
| the changelog | needs its section, with the day | prints what the coming version's section has so far |
| tagged on | `main`, brought to `dev` with `git merge --ff-only dev` | `dev` |

Up to `v0.1.0-dev.10` every tag moved all three, because nothing told GitHub otherwise.

**Before the tag of a final version**, `docs/CONTRIBUTING.md` ("Releasing") has the steps: the day in
`docs/CHANGELOG.md`, the version in the pages that pin it, in `agent/CMakeLists.txt` and in the
plugin's `plugin.json`, and `main` brought to `dev` ("Branches" there has what each is for). `python .github/scripts/release_notes.py v0.2.0` prints the text that the
release will have and refuses while something is missing. It joins the wrapped lines, because on a
release's page GitHub ends a line wherever the text does, which the site does not. CI's `packaging`
job runs it on every tag before anything is published, and `tests/unit/test_release.py` pins what it
refuses. After a change to a workflow, let a `-rc.1` go first: PyPI takes a version once, and a
pre-release is the only rehearsal that runs the real jobs.

**What runs in those jobs is named exactly, and may only read.** An action that others wrote is given
by its commit, with the version in a comment, because a tag or a branch can be moved; and each
workflow has `contents: read` unless a job says more. `tests/unit/test_packaging.py` checks both, and
`actionlint` and `zizmor` (from PyPI) find other mistakes before a push does. To move
`pypa/gh-action-pypi-publish` to another commit, first see that `ghcr.io/pypa/gh-action-pypi-publish`
has an image tagged with that commit: the action pulls the one named like the reference it was given.

The `agent` job builds eleven ABIs -- Linux gcc for 5.15, 6.5 and 6.7; Windows MSVC 5.15 x86
and x86_64, 6.5 and 6.7; Windows MinGW 5.15 x86 and x86_64, 6.5 and 6.7 -- and packages every
one as `<tag>.zip` plus `.sha256`. Each leg first runs `.github/scripts/agent_smoke.py`, which
launches the kit's own Qt Assistant with each of the build's two plugins and fails unless it attaches
under the key the tag implies, resolves selectors, opens a dialog through the menu and types into a
field. On Linux it also reads what the plugins ask of the system (above), and the 5.15 leg repeats
it all with Ubuntu's own Assistant. So an agent that would not load is never uploaded. That is all
of `agent/src/` that CI exercises; the rest of input, and the waits, are `tests/e2e/` only.

Qt 6.5 and 6.7 MinGW were built with GCC 11.2 (their `mkspecs/qconfig.pri` says so), and an
agent built with another GCC links a different libstdc++ than the application loads. aqt offers
11.2 under a misleading name, `tools_mingw90` / `qt.tools.win64_mingw900` ("MinGW 11.2.0
64-bit": the 9 is mingw-w64's runtime version). That was once read as GCC 9, and those two
agents were shipped from local builds; CI now builds them with the right compiler.

Two tags exist only as local builds here (`qt5.15-windows-x86_64-msvc2015`,
`qt6.7-windows-x86_64-msvc2022`); the msvc2019 builds of the same Qt cover them, since MSVC 2015-2022
are one family. After a tag is pushed, `verify-release` checks the release and runs its agents from
a clean cache.

The matrix's `arch` and tool names are checked against `aqt list-qt` and `aqt list-tool`. The
first version guessed them and failed every Qt 6 leg. Check the same way before adding a leg.

## The package on PyPI

- **The version is the tag's.** hatch-vcs reads it (`[tool.hatch.version]` in `pyproject.toml`):
  `v0.1.0-dev.8` builds `0.1.0.dev8`, a commit after it `0.1.0.dev8+g<sha>`, and a clone without
  tags or GitHub's source zip `0.0`. To build another version by hand, set
  `SETUPTOOLS_SCM_PRETEND_VERSION`; the documented form with the project's name in it is silently
  ignored, because hatch-vcs does not pass the name on.
- **PyPI takes a version once, and never again**, even after it is deleted there. A tag whose CI
  failed can be moved to the fix, since nothing was uploaded. After the upload it cannot: PyPI
  refuses the second one, and the new agents would sit beside a package built from other code.
  Release the next number.
- **There is no token.** PyPI trusts this repository, the file `release.yml` and the environment
  `pypi` by name, in the project's publishing settings there; rename one only together with that
  setting. PyPI refuses reusable workflows, so `ci.yml` starts the file with `gh workflow run`
  rather than calling it.
- **Agents first, then the package.** `release.yml` refuses anything but a `v*` tag whose release
  has agents, which CI attaches only when everything passed. So it is safe to start by hand, which
  is how to repeat a failed upload: Actions, Release, "Run workflow", and choose the tag.
- **The contents are checked, not only the metadata.** `.github/scripts/check_dist.py` fails unless
  every tracked file of the package and the docs is in both archives, and when anything unexpected
  is in the source archive. CI's `packaging` job runs it on every push, and `release.yml` runs it
  against the tag. By hand, starting from an empty `dist/`:

```bash
python -m pip install build twine
python -m build && python -m twine check --strict dist/* && python .github/scripts/check_dist.py
```
