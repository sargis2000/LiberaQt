# Install

Two pieces have to be in place: the **Python client**, and an **agent binary** whose ABI matches
the application you want to drive. The client is easy. The agent is where the care goes.

## 1. The Python client

Needs **Python 3.11 or newer**. The client has no Qt dependency at all — that is deliberate, and it
is what lets its own unit tests run on a machine with no Qt installed.

!!! tip "Use a virtual environment"
    LiberaQT installs a `liberaqt` command and a pytest plugin, both of which you want scoped to
    a project rather than to the whole machine.

    === "Windows"

        ```powershell
        python -m venv .venv
        .venv\Scripts\activate
        ```

    === "Linux"

        ```bash
        python3 -m venv .venv
        source .venv/bin/activate
        ```

### Pick the way that matches what you are doing

=== "Use it in your own tests"

    ```bash
    pip install "liberaqt[yaml]" pytest
    ```

    pytest is a package of its own, and not needed for a script that only uses the library. Any
    version from 7.0 on will do. `[yaml]` is for [object maps](../guide/object-maps.md).

    Pin the version wherever the project lists its test dependencies, so a later release cannot
    alter your test runs:

    ```text title="requirements-dev.txt"
    liberaqt[yaml]==0.1.0
    pytest
    ```

    That pins the agents as well: `liberaqt agents install` fetches the ones released with the
    client. What changed between versions is in the [changelog](../CHANGELOG.md).

=== "Work on LiberaQT itself"

    An editable install from a checkout, with the development tools:

    ```bash
    git clone https://github.com/sargis2000/LiberaQt.git
    cd LiberaQt
    git switch dev             # the work on the next version; main is the last release
    pip install -e ".[dev]"
    ```

    Editable means your edits take effect without reinstalling — but see the warning below,
    which catches people out.

=== "A change not released yet"

    Straight from the `dev` branch of the repository, with no checkout to manage:

    ```bash
    pip install "liberaqt[yaml] @ git+https://github.com/sargis2000/LiberaQt.git@dev"
    ```

    Or `pip install .` in a checkout, for a fixed copy of it rather than a live one. Either way
    you get the client alone: a change to the agent needs an agent
    [built from the same sources](#building-an-agent-from-source).

=== "Offline or air-gapped"

    Download it on a connected machine, with the same operating system and Python version because
    PyYAML is compiled for each, and carry the folder in:

    ```bash
    pip download "liberaqt[yaml]" pytest -d wheels
    pip install --no-index --find-links wheels "liberaqt[yaml]" pytest
    ```

    The agent is one more file to carry, installed with `--from`: see
    [below](#installing-a-prebuilt-agent).

### Optional extras

| Extra | Install | What it adds |
|-------|---------|--------------|
| `yaml` | `pip install "liberaqt[yaml]"` | [object maps](../guide/object-maps.md) — needed for `win.obj("name")` |
| `dev` | `pip install -e ".[dev]"` | pytest, ruff, mypy — for working on LiberaQT |
| `docs` | `pip install "liberaqt[docs]"` | mkdocs, to *rebuild* the site for [`liberaqt docs`](../guide/cli.md#docs). The pages themselves ship in the wheel, and are [online](https://sargis2000.github.io/LiberaQt/) |

Combine them: `pip install -e ".[dev,docs]"` in a checkout.

!!! warning "Re-run the install after moving or renaming anything under `src/`"
    The package registers a `pytest11` entry point. If the metadata is installed but the module
    is not importable, **pytest dies during startup**, before collecting a single test:

    ```
    ModuleNotFoundError: No module named 'liberaqt'
    ```

    It looks nothing like an install problem. `pip install -e ".[dev]"` fixes it.

    The version is recorded at install time as well, so after a pull `liberaqt --version` keeps
    naming the commit you installed at until you install again.

### Check it worked

```bash
liberaqt --version
liberaqt doctor
```

`doctor` prints the client version, your Python, the agent cache location, and every agent
installed. With no agents yet it will say so — that is step 2.

If the shell does not know `liberaqt`, pip has put it into a folder that is not on `PATH`, and said
so. `python -m liberaqt` is the same command and needs no `PATH`.

## 2. An agent for your application's ABI

The agent is a Qt plugin loaded into the application under test, so it must match:

- the application's **Qt version**, as in the table below;
- its **compiler and standard library** — an MSVC agent will not load into a MinGW application;
- its **CPU architecture** — a 32-bit application needs a 32-bit agent.

| The application's Qt | Agent |
|----------------------|-------|
| 5.15 | 5.15 |
| 6.5, 6.6 | 6.5 |
| 6.7 and later, tried up to 6.13 | 6.7 |
| 6.0 to 6.4 | none is published: [build one](#building-an-agent-from-source) from the same Qt version |

Older versions than 5.15 are not supported. Get all three from the application itself rather than
guessing:

```bash
liberaqt doctor "C:\Program Files\YourApp\yourapp.exe"
```

```title="Output"
target   C:\Program Files\YourApp\yourapp.exe
  detected Qt: 5.15.1, msvc2019, x86 (dynamic linkage)
  NO MATCHING AGENT
  no liberaqt agent for Qt 5.15 on windows-x86 built with msvc (installed: qt6.7-windows-x86_64-mingw)
  hint: liberaqt agents install --tag qt5.15-windows-x86-msvc2019
```

None of that is guessed: linkage, version and compiler are read from the `QLibraryInfo::build()`
stamp that Qt writes into whichever binary carries QtCore, and the hint names the exact tag.

That binary is found the way the system finds it when the application starts: beside the
application, through the libraries it uses, or in a folder that a variable names, `PATH` on
Windows and `LD_LIBRARY_PATH` on Linux. An application you have just built often has its Qt on
`PATH`, set by the IDE. Run `doctor` with the same variable set, and give it to a launch with
`launch(..., env={"PATH": ...})` when the tests run without it.

### Installing a prebuilt agent

Point `install` at the application, and it reads the tag from the binary just as `doctor` does:

```bash
liberaqt agents install "C:\Program Files\YourApp\yourapp.exe"
```

```title="Output"
C:\Program Files\YourApp\yourapp.exe needs qt5.15-windows-x86-msvc2019
installed qt5.15-windows-x86-msvc2019 -> C:\Users\you\AppData\Local\liberaqt\agents\qt5.15-windows-x86-msvc2019
a launch of C:\Program Files\YourApp\yourapp.exe will load it
```

The last line is the check that matters: it resolves the application against what is now
installed, exactly as `launch()` will. An application on a Qt minor version that has no agent of
its own gets the newest older one that loads into it. Qt refuses a plugin built against a newer
version than its own, and Qt 6.7 renamed a function that the agent uses, so an older agent does
not load into 6.7 or later either.

When the binary does not say something, `install` asks rather than guessing: `--qt 5.15` for a
version it cannot read, as for a script or an AppImage that starts the application, `--compiler
msvc2019` or `--compiler mingw` for a compiler it cannot read. One that contradicts the binary is
refused, since that agent could never load.

`--tag` installs the tag `doctor` named, outright. `--qt` with `--compiler` and no application
builds a tag from parts, but for *this machine's* architecture: on 64-bit Windows
`--qt 5.15 --compiler msvc2019` asks for the x86_64 agent, which a 32-bit application cannot
load.

!!! note "Where agents are downloaded from"
    By default from the client's own release on GitHub, for 0.1.0
    `https://github.com/sargis2000/LiberaQt/releases/download/v0.1.0/<tag>.zip`. A release carries
    Linux (gcc) and Windows (MSVC and MinGW) builds for Qt 5.15, 6.5 and 6.7, plus 32-bit
    Windows builds for Qt 5.15.
    For an internal mirror, point `LIBERAQT_AGENT_BASE_URL` at any location holding `<tag>.zip`
    — a releases page, a file share, or a directory on disk — or pass one archive directly:

    ```bash
    export LIBERAQT_AGENT_BASE_URL=https://example.internal/liberaqt-agents
    liberaqt agents install --tag qt5.15-windows-x86-msvc2019

    # or, one-off:
    liberaqt agents install --tag qt5.15-windows-x86-msvc2019 --from ./agent.zip
    ```

    A published `<tag>.zip.sha256` is verified when present. The install is refused outright if
    the unpacked agent does not advertise its architecture's plugin key — see
    [Child processes](../guide/child-processes.md#one-plugin-key-cannot-serve-two-abis) for why
    that matters.

### Building an agent from source

For an application that no published agent fits, or to try a change to the agent itself. This
needs the C++ sources, which the installed package does not carry: run it in a checkout of the
[repository](https://github.com/sargis2000/LiberaQt), or name one with `--source <checkout>/agent`.
There is a command for it, so you do not have to get the toolchain incantation right by hand:

```bash
liberaqt agents kits                                    # what this machine can build from
liberaqt agents build --tag qt6.7-windows-x86_64-mingw  # build, install, verify
liberaqt agents build --qt 6.7 --compiler mingw         # or narrow without the full tag
liberaqt agents build --all                             # every kit found
liberaqt agents build --tag ... --dry-run               # print the commands, run nothing
```

It needs CMake and Ninja, and the compiler the kit was built with. On Debian and Ubuntu:

```bash
sudo apt install g++ cmake ninja-build libgl1-mesa-dev                               # a kit from Qt's installer
sudo apt install g++ cmake ninja-build qt6-base-private-dev qt6-declarative-dev      # the distribution's Qt 6
sudo apt install g++ cmake ninja-build qtbase5-private-dev qtdeclarative5-dev        # the distribution's Qt 5
```

`agents kits` lists every desktop Qt kit it can find, on Linux the distribution's own Qt too,
marking the ones you already have an agent for:

```title="Output"
TAG                                    AGENT        KIT
qt5.15-windows-x86-msvc2019            installed    C:\Qt\5.15.0\msvc2019
qt5.15-windows-x86_64-mingw            -            C:\Qt\5.15.0\mingw81_64
qt6.7-windows-x86_64-mingw             installed    C:\Qt\6.7.3\mingw_64
```

It is worth preferring over running cmake yourself, because it removes three ways to get this
silently wrong:

- **the tag is derived from the kit that was configured**, not typed — Qt names its 32-bit MSVC
  kit `msvc2019` and its 64-bit one `msvc2019_64`, and an agent installed under the wrong tag is
  handed to an application that cannot load it;
- **MinGW is matched to the kit's own version** — Qt 5.15's `mingw81_64` kit was built with MinGW
  8.1, and building its agent with MinGW 11 links two incompatible standard libraries;
- **`vcvarsall` runs in the same shell as cmake**, through a generated batch file, which is the
  part that cannot be done from PowerShell at all.

Afterwards the installed binary is checked for the plugin key naming its own ABI, so a build that
picked up the wrong metadata fails immediately instead of surfacing later as a child process that
mysteriously has no agent.

#### Doing it by hand

The same steps, if you would rather run them yourself or need a flag the command does not expose.

=== "Linux / GCC"

    ```bash
    cmake -S agent -B build/agent -DCMAKE_PREFIX_PATH=$QTDIR -DCMAKE_BUILD_TYPE=Release
    cmake --build build/agent --parallel
    cmake --install build/agent \
        --prefix ~/.cache/liberaqt/agents/qt6.7-linux-x86_64-gcc
    ```

=== "Windows / MinGW"

    ```powershell
    $env:PATH = "C:\Qt\Tools\mingw1120_64\bin;C:\Qt\6.7.3\mingw_64\bin;$env:PATH"
    cmake -S agent -B build/agent -G Ninja `
          -DCMAKE_PREFIX_PATH=C:/Qt/6.7.3/mingw_64 `
          -DCMAKE_BUILD_TYPE=Release `
          -DCMAKE_CXX_COMPILER=C:/Qt/Tools/mingw1120_64/bin/g++.exe
    cmake --build build/agent --parallel
    cmake --install build/agent `
          --prefix "$env:LOCALAPPDATA\liberaqt\agents\qt6.7-windows-x86_64-mingw"
    ```

=== "Windows / MSVC 32-bit"

    `vcvarsall.bat` sets the environment for the shell it runs in, so run this from `cmd` or a
    `.bat` file — not from PowerShell.

    ```bat
    call "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvarsall.bat" x86
    cmake -S agent -B build/agent-msvc32 -G Ninja ^
          -DCMAKE_PREFIX_PATH=C:/Qt/5.15.0/msvc2019 -DCMAKE_BUILD_TYPE=Release
    cmake --build build/agent-msvc32 --parallel
    cmake --install build/agent-msvc32 ^
          --prefix "%LOCALAPPDATA%\liberaqt\agents\qt5.15-windows-x86-msvc2019"
    ```

    Qt names its 32-bit kit without a suffix: `msvc2019` is 32-bit, `msvc2019_64` is 64-bit.
    MSVC toolsets v140–v143 are binary compatible, so VS2022's compiler links fine against a Qt
    built with 2019.

=== "Windows / MSVC 64-bit"

    ```bat
    call "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvarsall.bat" x64
    cmake -S agent -B build/agent-msvc64 -G Ninja ^
          -DCMAKE_PREFIX_PATH=C:/Qt/5.15.0/msvc2019_64 -DCMAKE_BUILD_TYPE=Release
    cmake --build build/agent-msvc64 --parallel
    cmake --install build/agent-msvc64 ^
          --prefix "%LOCALAPPDATA%\liberaqt\agents\qt5.15-windows-x86_64-msvc2019"
    ```

#### A debug build with MSVC

A debug build made with MSVC uses the debug build of Qt, `Qt6Cored.dll`, and Qt lets no release
plugin into it: "Cannot mix debug and release libraries". The published agents are release
builds, so `doctor`, `agents install` and `launch()` refuse such an application and say why. On
Linux and with MinGW, Qt makes no such difference, and a debug build is driven like any other.

Drive another build of the application if you can: Release, or RelWithDebInfo, which keeps the
debug information and uses the release Qt.

If it has to be the debug build, build the agent as one too, into a folder of its own:

```bat
call "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvarsall.bat" x64
cmake -S agent -B build/agent-debug -G Ninja ^
      -DCMAKE_PREFIX_PATH=C:/Qt/6.7.3/msvc2019_64 -DCMAKE_BUILD_TYPE=Debug
cmake --build build/agent-debug --parallel
cmake --install build/agent-debug --prefix "C:\debug-agents\qt6.7-windows-x86_64-msvc2019"
set LIBERAQT_AGENT_PATH=C:\debug-agents
```

Set `LIBERAQT_AGENT_PATH` only where the debug build is tested. An agent in that folder hides the
installed one with the same tag, and a debug agent is of no use to a release build.

!!! tip "Two rules that save an hour"
    - **Use a separate build directory per ABI.** Two configurations cannot share one.
    - **Always `-G Ninja` on Windows.** The "MinGW Makefiles" generator chokes on drive-letter
      colons.

## 3. Where agents live

| Platform | Location |
|----------|----------|
| Windows | `%LOCALAPPDATA%\liberaqt\agents\` |
| Linux | `$XDG_CACHE_HOME/liberaqt/agents/`, else `~/.cache/liberaqt/agents/` |

`LIBERAQT_AGENT_PATH` overrides the cache with a directory of `<tag>/` install prefixes, which is
useful in CI. It is searched first, and `liberaqt agents update` never writes into it.

`LIBERAQT_CACHE` moves the cache itself: set it and agents live in `$LIBERAQT_CACHE/agents/`
instead. Point it at a throwaway directory to try an install or an update without touching the
agents you already have.

The tag format is `qt<minor>-<platform>-<arch>-<compiler>`, and the install layout **must** be:

```
<prefix>/plugins/generic/liberaqt.dll             # or libliberaqt.so
<prefix>/plugins/generic/liberaqt_widgets.dll     # or libliberaqt_widgets.so
```

`QT_PLUGIN_PATH` is pointed at `<prefix>/plugins`, so a plugin anywhere else is simply not found.
The two files are one agent: the first drives QML as well and needs Qt Quick, and the second is
for an application that was shipped without it. Each application loads the one it can.

!!! danger "Agents are not versioned with the repository"
    They live in the cache, so pulling a new revision of the source does **not** update them.
    After changing anything in `agent/`, rebuild every ABI you use. `liberaqt agents list` says
    which revision each one was built from.

## 4. Verify

```bash
liberaqt doctor "C:\Program Files\YourApp\yourapp.exe"
```

```title="Output"
liberaqt 0.1.0  (protocol 1)
python   3.12.7  on windows-x86_64
cache    C:\Users\you\AppData\Local\liberaqt
agents installed:
  - qt5.15-windows-x86-msvc2019  ->  ...\plugins\generic\liberaqt.dll
  - qt6.7-windows-x86_64-mingw   ->  ...\plugins\generic\liberaqt.dll
target   C:\Program Files\YourApp\yourapp.exe
  detected Qt: 5.15.1, msvc2019, x86 (dynamic linkage)
  matching agent: qt5.15-windows-x86-msvc2019

OK
```

You are ready for [your first test](first-test.md). On Linux, [Linux](../guide/linux.md) covers
what differs there: displays, Wayland, start scripts and a distribution's own Qt.

## Upgrading

Both parts, one after the other:

```bash
pip install -U "liberaqt[yaml]"
liberaqt agents update
```

The second command fetches the agents that belong to the client you have just installed. When it is
left out, `liberaqt doctor` says so. An application that is running meanwhile keeps its agent until
it is started again. The [changelog](../CHANGELOG.md) names what may need a change in your
tests.
