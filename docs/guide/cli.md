# Command line

```
liberaqt [-h] [--version] {doctor,agents,inspect,docs,run} ...
```

## doctor

**The first thing to run against any new target**, and the first thing to run when something does
not work.

```bash
liberaqt doctor                      # the environment and installed agents
liberaqt doctor "C:\Path\app.exe"    # ...and whether that binary can be driven
```

Like `launch()`, it takes a path or the name of a program on `PATH`. It classifies a binary into
four outcomes, and the distinction matters:

| Outcome | Meaning |
|---------|---------|
| **dynamic Qt** | injectable — it then reports whether a matching agent exists, and names the toolchain when one does not. Where one exists, it also names any library that the agent needs and the application does not bring |
| **static Qt** | *never* injectable by any mode: no plugin loader, and a second Qt in one process is undefined behaviour |
| **no Qt** | not a Qt application |
| **cannot tell** | a script or an AppImage, which starts the application rather than being it. Name the application itself, also to `agents install`, which reads from it which agent it needs. A launch through the script has to be told the Qt version: `launch(..., qt="6.7")` |

None of it is guessed: linkage, version and compiler come from the `QLibraryInfo::build()` stamp
Qt writes into whichever binary carries QtCore.

It marks two kinds of installed agent:

```
  - qt5.15-windows-x86-msvc2019  ->  ...\liberaqt.dll   [STALE: no liberaqt_5_15_32_msvc key]
  - qt6.7-windows-x86_64-mingw  ->  ...\liberaqt.dll   [from a1b2c3d]
```

`STALE` is a damaged agent, or one built long ago: install or build it again. `[from ...]` is an
agent of another release than the client, which is what upgrading only the package leaves behind.
A launch warns of it too. `liberaqt agents update` fetches the one that belongs to the client.

!!! note "An outcome doctor cannot see"
    A dynamically-linked Qt process that never constructs a `QGuiApplication` reads the injection
    environment and acts on none of it. See
    [Child processes](child-processes.md#when-a-child-cannot-be-reached).

## agents

```bash
liberaqt agents list
liberaqt agents install "C:\Program Files\YourApp\yourapp.exe"  # the agent this application needs
liberaqt agents install --tag qt5.15-windows-x86-msvc2019      # or name the tag outright
liberaqt agents install --tag qt5.15-windows-x86-msvc2019 --from ./agent.zip
liberaqt agents remove qt6.7-windows-x86_64-mingw
```

| Option | Meaning |
|--------|---------|
| `<exe>` | the application: its Qt version, architecture and compiler decide the tag, as `doctor` reads them, and the command ends by saying whether a launch will load what it installed -- the reliable way. A Qt with no agent of its own gets the newest older one that loads into it: 6.8 gets 6.7, and 6.6 gets 6.5 |
| `--tag` | the full tag, as `liberaqt doctor <exe>` names it |
| `--qt`, `--compiler` | with `<exe>`, fill in what the binary does not say; a `--compiler` it contradicts, or a `--qt` newer than its own, is refused, since that agent could never load. Without `<exe>`, build the tag from parts for *this machine's* architecture (so not for a 32-bit application on 64-bit Windows); `--compiler` is required on Windows |
| `--from URL\|PATH` | install this archive, ignoring the base URL |
| `--base-url URL` | where `<tag>.zip` lives; defaults to `$LIBERAQT_AGENT_BASE_URL`, else the release of this very version |

A published `<tag>.zip.sha256` is verified when present. The install is refused if the unpacked
agent does not advertise its architecture's plugin key.

With nothing configured, archives come from the client's own release on GitHub: `liberaqt` 0.1.0
fetches from `https://github.com/sargis2000/LiberaQt/releases/download/v0.1.0`. The two were tested
together, so whoever pins the package has pinned the agents as well. A client installed from a
commit belongs to no release and takes the newest one. Set `LIBERAQT_AGENT_BASE_URL` to host your
own -- a vendor-specific agent need not leave your network.

Not every ABI is published: there is none for ARM, for Alpine, for LLVM's MinGW, for Qt 5.15
msvc2015 or for Qt 6.0 to 6.4. For those, `liberaqt agents build` from a local Qt kit, which the
install error names. It needs a checkout of the repository, since the installed package does not
carry the agent's sources.

### update

Upgrading the package does not change the agents that are installed. This does, and fetches those
that were released with the client you have now:

```bash
pip install -U liberaqt
liberaqt agents update --check     # report only, downloads nothing; exits 1 if anything is behind
liberaqt agents update             # refresh whatever is behind
liberaqt agents update --tag qt6.5-windows-x86_64-mingw
```

```title="Output"
checking 4 agent(s) against https://github.com/sargis2000/LiberaQt/releases/download/v0.1.0
  qt6.5-windows-x86_64-mingw             update available   published archive differs from the installed one (a1b2c3d)
  qt6.7-windows-x86_64-mingw             local build        built here at 443bf85-dirty; `liberaqt agents build` to refresh
  qt5.15-windows-x86_64-msvc2015         cannot tell        nothing published for this ABI at that location
  qt6.7-windows-x86_64-msvc2022          not managed        lives in D:\ci\agents, outside the cache; left as it is
```

The comparison is against the 64-byte checksum published beside each archive, so checking every
ABI you have installed costs almost nothing. `--check` exits 1 when something is behind, so a CI
step can gate on it.

| State | Acted on? | Means |
|-------|-----------|-------|
| update available | yes | the published archive is not the one installed |
| damaged | yes | the binary on disk lacks its plugin key; reinstalling repairs it |
| current | -- | nothing to do |
| local build | never | you built it; nothing to compare against, and usually newer than a release |
| damaged (local) | never | your own build is broken; `liberaqt agents build` rebuilds it |
| not managed | never | it lives on `LIBERAQT_AGENT_PATH`, which is yours, not the cache's |
| cannot tell | -- | nothing is published for that ABI, or the install predates version stamping |
| could not check | -- | the location was unreachable, or served something that is not a checksum |

`liberaqt agents list` shows the same provenance as a table: tag, revision, and where each set
of bits came from. A tag on `LIBERAQT_AGENT_PATH` that shadows a cached copy is listed twice,
with the copy a launch does not use marked as shadowed. Of two agents that fit the same
applications, such as `-msvc2019` and `-msvc2022` of one Qt, the newer one is used and the other
is marked `not used`.

#### The manifest

What `list` and `update` read is `liberaqt-agent.json`, at the root of every install prefix:

| Field | Written by | Meaning |
|-------|-----------|---------|
| `revision` | the build | `git describe` of the source it was built from |
| `source_hash` | the build | a digest of the agent's own sources, which tells two `-dirty` builds apart |
| `qt`, `plugin_key`, `compiler`, `abi_bits`, `quick` | the build | what ABI the binary is |
| `agent_version`, `protocol`, `schema` | the build | versions |
| `source`, `archive_sha256` | `agents install` | where these bits came from |

An agent built before manifests existed has none, and reports its revision as `unknown`.
`liberaqt agents build --tag <tag>` gives it one.

Installing never replaces a working agent with a broken one: the archive is unpacked beside the
cache, checked, and only then swapped in. A refused install leaves whatever was there untouched.
An application may be running with the old agent meanwhile, and keeps it until it is started again.
`agents remove` takes an agent out of the cache, and never out of a folder of your own.

### kits

What this machine can build an agent from, and whether one is installed already:

```bash
liberaqt agents kits
```

```title="Output"
TAG                                    AGENT        KIT
qt5.15-windows-x86-msvc2019            installed    C:\Qt\5.15.0\msvc2019
qt5.15-windows-x86_64-mingw            installed    C:\Qt\5.15.0\mingw81_64
qt6.7-windows-x86_64-mingw             installed    C:\Qt\6.7.3\mingw_64
qt6.7-windows-x86_64-msvc2022          -            C:\Qt\6.7.3\msvc2022_64
```

Android, WebAssembly and WinRT kits are skipped — nothing this project drives could load an agent
for them. On Linux the Qt of the distribution is listed as well, as `/usr`, once its development
packages are installed: [Linux](linux.md#build-an-agent-on-the-distribution-itself) names them.

### build

Builds an agent from an installed kit and puts it in the cache:

```bash
liberaqt agents build --tag qt5.15-windows-x86-msvc2019
liberaqt agents build --qt 6.7 --compiler mingw
liberaqt agents build --all
liberaqt agents build --tag ... --dry-run      # print the commands, run nothing
```

| Option | Meaning |
|--------|---------|
| `--tag` | the kit to build, from `agents kits` |
| `--qt`, `--compiler`, `--arch` | narrow to one kit without naming the full tag |
| `--all` | build for every kit found |
| `--source DIR` | the `agent/` source tree, if it is not alongside |
| `--prefix DIR` | install that one agent somewhere other than the cache; not with `--all` |
| `--dry-run` | show the exact commands, an MSVC build's `vcvarsall` call included |

It is worth more than a shell alias because it removes three ways to get this silently wrong:

- **The tag is derived from the kit that was configured**, never taken on trust. Qt names its
  32-bit MSVC kit `msvc2019` and its 64-bit one `msvc2019_64`, and an agent installed under the
  wrong tag is handed to an application that cannot load it.
- **MinGW is matched by version.** Qt 5.15's `mingw81_64` kit was built with MinGW 8.1, and
  building its agent with MinGW 11 links two incompatible standard libraries. A versioned kit
  with no matching toolchain is refused rather than substituted.
- **`vcvarsall` runs in the same shell as cmake**, via a generated batch file. It sets the
  environment only for the shell it runs in, so it cannot be invoked from PowerShell, and its
  quoted path does not survive being passed through an argument list.

Afterwards the installed binary is checked for the plugin key naming its own architecture, so a
moc mis-selection fails the build instead of surfacing later as a child process that mysteriously
has no agent. The binary checked is the one just installed, `--prefix` included, and the last line
says whether a launch will load it: a build into `--prefix` is not on the search path until
`LIBERAQT_AGENT_PATH` names the directory above it, and a build into the cache is shadowed by a
copy of the same tag there.

```title="Output"
  installed -> C:\agents\qt5.15-windows-x86-msvc2019
  a launch will load C:\Users\you\AppData\Local\liberaqt\agents\qt5.15-windows-x86-msvc2019 instead: C:\agents\qt5.15-windows-x86-msvc2019 is not on the search path, which is the <tag> directories in LIBERAQT_AGENT_PATH and then the cache (LIBERAQT_AGENT_PATH=C:\agents puts it first)
```

!!! tip "Close the application first"
    `cmake --install` cannot overwrite a DLL that a running application has loaded, and on
    Windows it fails in a way that is easy to read as success.

## inspect

Launches an application and shows how to address the objects in it. **Use this before writing
selectors**, not after they fail.

```bash
liberaqt inspect "C:\Path\app.exe"
liberaqt inspect "C:\Path\app.exe" --depth 4
liberaqt inspect "C:\Path\app.exe" --window "New Form" --grep create
liberaqt inspect "C:\Path\app.exe" --map objects.yaml
liberaqt inspect "C:\Path\app.exe" --validate objects.yaml
liberaqt inspect "C:\Path\app.exe" --interactive
```

| Option | Effect |
|--------|--------|
| `--depth N` | how deep to walk the tree |
| `--window TITLE` | only the windows whose title contains `TITLE`, ignoring case |
| `--grep TEXT` | only the rows whose selector or text contains `TEXT`, ignoring case; the summary still counts everything |
| `--map FILE` | also write an [object map](object-maps.md) skeleton of every unique selector; refuses to overwrite a file |
| `--validate MAP` | check every entry in an object map still resolves uniquely, instead of listing |
| `--json` | dump the raw object tree instead of ranked selectors |
| `--all` | include Qt's own internal parts (scroll bars, a line edit's clear button, `qt_scrollarea_viewport`) |
| `--interactive`, `-i` | drop into a REPL with `app` and `win` bound |
| `--qt VERSION` | force a Qt version instead of detecting it |
| `--trace` | log every protocol message |

Each window gets a table, and every selector in it has been checked against the agent, which is
the only reliable judge: type matching walks the inheritance chain, so a tree dump cannot say
what is unique. The **STATUS** column says how it fared:

| Status | Meaning |
|--------|---------|
| `unique` | finds this object and no other. A selector in two parts, such as `QToolBar#AddressToolBar QLineEdit`, is unique beneath its first part; paste it whole |
| `positional (N of this type)` | nothing tells it apart but its place among `N` of its type, inside the ancestor named first when there is one. It breaks when the layout changes: give the widget an `objectName` |
| `hidden` (added to the above) | there and resolvable, but not shown right now: a closed menu, a tool bar that is off, a page or tab not shown. A click reaches it only once it is shown |
| `not found` | it went away between reading the tree and asking about it |

How a selector is chosen, best first:

1. the `objectName`, as `#name`, or `[objectName='...']` when the name is not an identifier;
2. the caption (`[text='...']`), or its start (`[text^='...']`) when it is longer than 40
   characters;
3. a placeholder, accessible name or tool tip;
4. the type alone;

each tried across the window and then beneath the nearest ancestor that has a unique selector of
its own, and only then a position, counted inside that ancestor. Three things are never used: an
input's text (a line edit, spin box or combo box holds whatever was typed or picked last, so a
test that finds it by its text cannot find it again), text on several lines, and rich text. A
caption with a digit in it (`0 - 0 of 0 Hits`) is usually a count the application changes, so it
is used only when nothing else is unique.

The summary under each table counts how the objects were told apart, how many are hidden and how
many of Qt's own parts were left out. A dialog is a child of the window that opened it, so it is
left out of that window's table, named in its summary, and given a table of its own.

`inspect` sees the windows that are open once the application has started: it waits until the
application is idle and no window has opened or closed for half a second, so a dialog that greets
the user is there too. For one that only opens after a click, inspect it from Python, which prints
the same table:

```python
dlg = app.wait_for_window(title="Preferences")
print(dlg.inspect())
print(win.locator("QDockWidget#IndexWindow").inspect())   # just one part of a window
```

`--map FILE` writes every unique selector as an [object map](object-maps.md) entry, one section
per window, and leaves the positional ones as comments. The keys are a first draft: rename them
to what they mean in your tests, then check the map whenever the application changes with
`--validate FILE`. That exits with 1 when an entry no longer finds exactly one object, or when the
file holds no entries.

`--interactive` is the fastest way to explore an unfamiliar application:

```python
>>> win.locator("QDockWidget").count
5
>>> sorted(d.text for d in win.locator("QDockWidget").all())
['Bookmarks', 'Contents', 'Index', 'Open Pages', 'Search']
>>> win.locator("QDockWidget#ContentWindow").highlight()
```

`highlight()` draws a box over the object for a moment — the quickest way to confirm you have the
one you meant. An object you could not see has nowhere to draw it: one that is hidden, behind
another tab or scrolled away is waited for, as an action waits, and then `highlight()` raises and
says why. For Assistant's Index dock that is `it is in the dock 'Index', whose tab is not current`.

Arguments after the executable are passed to the application:

```bash
liberaqt inspect "C:\Path\app.exe" --depth 3 -- --some-app-flag
```

## docs

This documentation is online at <https://sargis2000.github.io/LiberaQt/>, as of the latest release.
`liberaqt docs` serves the pages of the version you have installed, with no network, or builds
them:

```bash
liberaqt docs                           # http://127.0.0.1:8000/LiberaQt/
liberaqt docs serve --port 9000 --open  # a different port, and open a browser
liberaqt docs build                     # build and exit
liberaqt docs build --site-dir out      # build into an empty directory of your choosing
liberaqt docs --host 0.0.0.0            # reachable from another machine
```

| Option | Effect |
|--------|--------|
| `serve` / `build` | what to do. `serve` is the default, so bare `liberaqt docs` still serves |
| `--host` | address to bind (default `127.0.0.1`) |
| `--port` | port to bind (default `8000`); refused up front if something is already listening |
| `--open` | open a browser at the served address |
| `--site-dir` | where `build` writes the HTML -- **erased first**, so it must be empty or a previous build |
| `--force` | let `build` erase a `--site-dir` that holds other files |
| `--source` | directory holding `mkdocs.yml`, for any mkdocs project |

**You do not need a checkout, but you do need the `docs` extra.** The pages travel inside the
wheel at `liberaqt/_docs/`, as Markdown; turning them into a site takes mkdocs, Material and
mkdocstrings. If any of those is missing the command names which, and prints an install command
that runs as printed -- through the Python you are running, for the extra's own packages, so it
never reinstalls or replaces LiberaQT itself.

When you are inside a LiberaQT checkout -- anywhere in it, `docs/` included -- the checkout's own
pages win, so editing `docs/` and serving them stays one step. Another project's `mkdocs.yml` in
the working directory is ignored, with a note; `--source .` builds it on purpose.

With the extra installed it runs `mkdocs serve`, which **rebuilds a page as you edit it**.
Without it, it falls back to serving a site this command built earlier, over `http.server`, and
says so -- no live reload. `build` has no fallback, because `http.server` can serve a site and
cannot build one.

!!! warning "`build` erases its destination"
    mkdocs empties the directory it builds into, sparing only hidden files. So `build` writes
    into a directory only if it is empty, or is a site it built itself -- every build leaves a
    hidden `.liberaqt-docs-build` marker behind to say so. Anything else is refused, naming the
    directory, rather than deleting your files; that includes `--site-dir .` in a project, and a
    folder that merely contains a `404.html`. A link is judged by what it points at.

    `--force` overrides that, for a directory whose contents really are disposable. Nothing
    overrides the refusal for a filesystem root, your home directory, or a directory above the
    one you are standing in.

!!! note "The address is not the root"
    mkdocs mounts the site under the path in `site_url`, locally as well as when published, so
    this project serves at `/LiberaQt/`. The command prints the real address rather than the root,
    which merely redirects -- and prints a wildcard bind like `0.0.0.0` as `localhost`, which is
    what a browser can open.

A built site links pages as folders (`ACTIONS/`), so open it through a web server -- `liberaqt
docs` serves one -- rather than by opening `index.html` from disk.

## run

A thin pytest wrapper that passes the configured executable through:

```bash
liberaqt run tests/
```
