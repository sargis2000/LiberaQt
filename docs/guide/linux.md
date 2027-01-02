# Linux

LiberaQT works on Linux as it does on Windows, and the same tests run on both. This page is about
what differs: which agent an application needs, where its windows go, and how it is started.

The short version:

- On a PC the published agents run on every distribution that can run your application, except
  Alpine.
- For three cases none is published, and you
  [build one there](#build-an-agent-on-the-distribution-itself) in a few minutes: Alpine, an ARM
  machine, and an application with the Qt 6 of Ubuntu 22.04, Ubuntu 24.04 or Debian 12.
- On a desktop there is nothing to set up, whether it is X11 or Wayland.
- On a server or a CI runner, put `xvfb-run -a` before `pytest`, or give it `--liberaqt-headless`.

## Which agent an application needs

`liberaqt agents install ./your-app` reads the Qt version from the application and fetches the
agent for it. Whether GCC or Clang built the application does not matter on Linux, so only the
version does:

| The application's Qt | Agent |
|----------------------|-------|
| 5.15 | `qt5.15-linux-x86_64-gcc` |
| 6.5, 6.6 | `qt6.5-linux-x86_64-gcc` |
| 6.7 and later, tried up to 6.13 | `qt6.7-linux-x86_64-gcc` |
| 6.0 to 6.4 | none is published: [build one](#build-an-agent-on-the-distribution-itself) |
| any, on Alpine or on an ARM machine | none is published: [build one](#build-an-agent-on-the-distribution-itself) |

An application that ships its own Qt, or that you built with a kit from Qt's installer, says which
one it is through `liberaqt doctor ./your-app`. One that uses the Qt of the distribution gets the
version that the distribution has:

| Distribution | Qt 5 | Qt 6 |
|--------------|------|------|
| Ubuntu 22.04 | 5.15 | 6.2: build an agent |
| Ubuntu 24.04, Debian 12 | 5.15 | 6.4: build an agent |
| openSUSE Leap 15.6 | 5.15 | 6.6: the 6.5 agent |
| Ubuntu 26.04 and 26.10, Debian 13, Fedora 43 to 45, RHEL 9 and 10 and their relatives, openSUSE Leap 16, Arch Linux, OpenMandriva Lx 6 | 5.15 | 6.8 to 6.12: the 6.7 agent |
| Alpine 3.25 | 5.15: build an agent | 6.12: build an agent |

RHEL and Fedora move to a newer Qt in the middle of a release, so an RHEL 9 that has not been
updated for long may still have 6.6. `liberaqt doctor` reads which one is there.

## Where the windows go

### On a desktop

On X11 the application opens on your screen, as it does when you start it yourself.

**On a Wayland desktop LiberaQT starts the application on X11**, through XWayland, which the
desktop runs for such applications. GNOME and KDE both do, so there is nothing to install. A test
then sees what it sees on an X11 desktop and under `xvfb-run`. To test the application on Wayland
itself, say so:

```bash
QT_QPA_PLATFORM=wayland pytest tests/ui
```

or `lq.launch(exe, env={"QT_QPA_PLATFORM": "wayland"})` for one launch. `app.info["platform"]`
says which one an application is on: `xcb` is X11. One thing differs on Wayland, whatever drives the
application: **a window knows neither its place on the screen nor that it is minimized**, because
Wayland tells it neither.

Two more things differ between desktops, on X11 as well, because Qt takes them from the desktop:

- **The file dialog is GTK's on GNOME**, and on the other desktops built with GTK, such as XFCE,
  MATE and Cinnamon. It has no Qt widgets in it, so a test cannot use it: `app.windows` lists a
  `QFileDialog`, and nothing is found inside. On KDE an application with the distribution's Qt shows
  KDE's, which is made of other widgets than Qt's.
- **The `Discard` button says `Close without Saving`** on all those built with GTK. A test written
  there does not find it on a CI runner, and the other way round.

Start the application as on a plain desktop, and it shows Qt's own file dialog and says `Discard`,
as it does on a CI runner:

```bash
XDG_CURRENT_DESKTOP=X-Generic pytest tests/ui
```

or `lq.launch(exe, env={"XDG_CURRENT_DESKTOP": "X-Generic"})` for one launch. The application then
also does without the fonts and colours of the desktop. [Actions](actions.md#file-dialogs) shows a
test that opens a file.

### On a server or a CI runner

There is no screen, and an application that finds none ends at once. Give it one of two:

```bash
xvfb-run -a pytest tests/ui                # a virtual X11 screen
pytest tests/ui --liberaqt-headless        # none at all: Qt's offscreen platform
```

**Prefer `xvfb-run`** when the application came to you as it is shipped. It is a real X server, so
the application runs as it does on a desktop, and it needs nothing that an application might lack.
No window manager runs on it. The tests of LiberaQT itself do without one, but two things need one:
without it a window is not maximized or given a frame, and no window becomes the active one by
itself, neither at the start nor when a dialog closes. Clicks and keys work all the same, because
every action makes its window the active one first; only `expect(win).to_be_active()` may wait in
vain. If your tests need a window manager, start one with them:

```bash
xvfb-run -a sh -c 'openbox & pytest tests/ui'
```

**`--liberaqt-headless`** needs no X server, and is what to use where you cannot install one. The
application must have Qt's `offscreen` platform plugin, though, and one that is shipped to
customers often has `xcb` alone. The launch then fails, and the error says so.

Both need the libraries that Qt's platform plugin needs, which a fresh machine or container does
not have. [Running in CI](ci.md#3-give-the-windows-somewhere-to-exist) lists them.

## Starting the application

`launch()`, `--liberaqt-exe` and `liberaqt inspect` take whatever you would type in a terminal:

| What you give | What happens |
|---------------|--------------|
| a path, or a link to the application | it is started |
| a name, such as `assistant` | it is looked up on `PATH` |
| a script that starts the application, also in the background | the script runs, and the application it started is the one that is driven. `app.pid` is the application's, and `app.close()` ends it, not only the script |
| an AppImage | it runs as it is, like a script |

A script and an AppImage do not say which Qt the application uses, so name it:
`lq.launch("./start.sh", qt="5.15")`, or `--liberaqt-qt=5.15`, and `liberaqt agents install
./start.sh --qt 5.15`. The version is a text, in quotes. For an application written in QML, launch
the program itself, since the agent needs more of its Qt libraries then and finds them from its
file. An AppImage gives it up with `./YourApp.AppImage --appimage-extract`: it is in
`squashfs-root/usr/bin`.

A file from a download or a CI artifact has often lost its permission to be executed. The error
says so, and `chmod +x ./your-app` gives it back.

## Build an agent on the distribution itself

Where no agent is published, build one on the system that the application runs on. It takes a few
minutes. The compiler and Qt's own headers come first, on Ubuntu and Debian:

```bash
sudo apt install git g++ cmake ninja-build qt6-base-private-dev qt6-declarative-dev
```

and on Alpine, as root:

```bash
apk add git g++ cmake samurai qt6-qtbase-private-dev qt6-qtdeclarative-dev
```

For an application with Qt 5, the last two are `qtbase5-private-dev qtdeclarative5-dev` on Ubuntu
and Debian, and `qt5-qtbase-dev qt5-qtdeclarative-dev` on Alpine. Then the agent:

```bash
git clone https://github.com/sargis2000/LiberaQt.git
cd LiberaQt
liberaqt agents kits                                  # lists the distribution's Qt too
liberaqt agents build --tag qt6.4-linux-x86_64-gcc    # the tag it listed
```

An agent built there works for applications that use that distribution's Qt.

The published agents do not load on Alpine because its C library is musl, and they are made for
glibc, which the other distributions have.

## What the application has to bring

The agent has no Qt of its own. It uses the application's QtCore, QtGui and QtWidgets, and an
application with widgets has all three. A program written purely in QML can be shipped without
QtWidgets, and the launch error then names the missing library. Take it from the same Qt version,
and put its folder on `LD_LIBRARY_PATH`:

```python
lq.launch("./your-app", env={"LD_LIBRARY_PATH": "/opt/Qt/6.7.3/gcc_64/lib"})
```

## What has been tried

LiberaQT's live suites, which drive Qt's own Assistant, Designer, Linguist and QML programs, pass
on Linux with Qt 5.15 and with every minor version from 6.5 to 6.13 from Qt's installer, and with
the Qt 5.15 and 6.4 of Ubuntu 24.04. They ran on X11 with and without a window manager, on the
offscreen platform, and on Wayland itself. Under the Wayland compositors of KDE Plasma 5.27 and of
GNOME 40, 46 and 50, which are those of RHEL 9, Ubuntu 24.04 and Ubuntu 26.04, they ran both ways, on
X11 and on Wayland itself, and on GNOME 46 also with the theme, the input method and the
accessibility service that Ubuntu starts.

The Assistants that the distributions package, for Qt 5 and for Qt 6, were driven as well, each in
a container of its distribution: Ubuntu 26.04 and 26.10, Debian 13, Fedora 43 and 45, Rocky Linux 9
and 10, openSUSE Leap 15.6 and 16.1, and Arch Linux. So was the one of OpenMandriva Lx 6, whose
Qt 6 is built with Clang, and Assistant from Qt's installer on Ubuntu 20.04 and Debian 10, on an
Ubuntu 24.04 with nothing else on it, and as an AppImage. On Alpine 3.25, agents built there drove
its Assistant and its Designer.

All of that ran on one PC, under WSL 2. For ARM there is less: an agent built on an ARM64
Ubuntu 24.04 drove the Assistant of that system, in an emulator.

Not tried: a real ARM machine, and applications in a Flatpak or a Snap, which run in a sandbox of
their own.
