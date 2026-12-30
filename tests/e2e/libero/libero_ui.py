"""Page objects for Libero SoC: one method per thing a user does in its UI.

Every method drives Libero the way a user does -- menus clicked open, rows right-clicked, fields
typed into, pins Ctrl+clicked -- and then *checks* the outcome instead of trusting that a dialog
closed. A step that goes wrong raises :class:`LiberoStepError` naming the step and the reason,
so a test can report it, and a later test can build on these rather than rediscover Libero::

    with LiberaQt(default_timeout=20.0) as lq:
        libero = LiberoApp.launch(lq)
        project = libero.new_project(Path("C:/Users/Public/lqt_x"), "x_1", "M2S005-1TQ144")
        design = project.new_smartdesign("top_sd")
        catalog = libero.catalog()
        core = catalog.find("CoreAPB3")
        if not catalog.is_installed(core, design.name):
            core = catalog.download(core, design.name)
        instance = design.instantiate(core)
        ports = design.promote_all_pins(instance)
        design.generate()
        design.delete([instance], ports)

Measured on Libero SoC 2026.1 (Qt 5.15, MSVC, 32-bit), and worth knowing before changing any
of it:

* **The SmartDesign canvas paints itself** (NLview), so nothing on it is in the object tree.
  NLview's own ``bbox`` command gives an object's rectangle in canvas pixels, and every click on
  the canvas is aimed with it; ``search`` and ``selection`` are what confirm a click landed.
* **Promote to Top Level is a pin's menu entry**, not an instance's, and acts on every selected
  pin: Ctrl+click them all, then promote from one. Ctrl+A selects instances only. It is greyed
  out for a selection that includes a pin already connected, such as an I/O primitive's pad,
  which Libero gives a port itself on placing it. A bus interface pin is listed beside its
  member pins and promotes as them, so no port carries the interface's own name.
* **A rectangle's centre is not always on its object.** A differential buffer's is empty canvas,
  and a bus interface pin's can be another pin, so every click that selects is checked against
  NLview's ``selection`` and retried elsewhere inside the rectangle.
* **Generating with an unconnected pin fails the design rules check**, with a modal "Error" and
  the details in ``component/work/<design>/<design>_DRC.xml``. Success writes
  ``<design>_manifest.txt`` and logs "Successfully generated component".
* **Deleting is a menu entry too**: select the instance and its ports, then Delete from the
  instance's menu. Ctrl+A and the Delete key do nothing.
* **Download is the Catalog row's menu entry** for a core that is not in the vault. It runs with
  no dialog and logs "Core '<vlnv>' was successfully downloaded."; the row then offers
  "Instantiate in <design>".
* **A configurator is a program of its own, or a window inside Libero** (MIV_ESS's). Both are
  titled "... Configurator", and OK in either has Libero generate the core. While it does, a
  "Generating..." window may be up; it asks nothing and closes itself.
* **Some configurators are not Qt programs** (CoreDDS, CoreFIFO, CoreFFT, ...), so no agent can
  press their OK, and the SmartFusion2 MSS's is a design of its own, opened in a second tab
  inside Libero. :class:`UnsupportedCore` says so rather than calling either a failure. That
  second tab stays in front, which is why :attr:`SmartDesign.canvas` picks its canvas by name.
* **Some cores must have something chosen in their configurator.** Every oscillator of Chip
  Oscillators is off at first, and a component with none fails its design rules check.
  :data:`CHOICES` names what to tick.
* **Some cores are not covered by this machine's license.** After the configurator's OK, Libero
  puts up a modal "Warning" about an "unavailable HDL license" and waits on it; answered Yes, it
  switches the core to the best license available, and where none can generate it (CorePCIF),
  answers "Generation of hardware IP core(s) failed". For a core whose configurator needs the
  license as well (CoreCIC), Libero does nothing at all, and says nothing.
  :class:`Unlicensed` says so for both.
* **Some cores are slow.** CoreAXI4Interconnect 3.0.130 took 50 s in one run and 78 s in the
  next; the timeouts are sized for the slowest core measured, not the typical one.
"""

from __future__ import annotations

import ctypes
import functools
import glob
import io
import re
import shutil
import subprocess
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from liberaqt import (
    ConnectionLostError,
    IdleTimeoutError,
    LiberaQt,
    LiberaQtError,
    LiberaQtTimeoutError,
    NotActionableError,
    ObjectNotFoundError,
    StaleObjectError,
)
from liberaqt.agent_registry import inspect_binary
from liberaqt.application import Application
from liberaqt.nlview import NLVIEW_CLASS, NlviewCanvas, parse_result
from liberaqt.window import Window

LIBERO_GLOB = "C:/Microchip/Libero_SoC_*/Libero_SoC/Designer/bin/libero.exe"
#: The IP vault: a folder per core version, as ``<vendor>/<library>/<name>/<version>``.
VAULT = Path("C:/Microchip/Common/vault/Components")
OBJECTS = str(Path(__file__).with_name("objects.yaml"))

#: How `qt_verdict` names a binary with no Qt in it.
NO_QT = "no Qt in this binary"


class LiberoStepError(Exception):
    """A step in Libero's UI did not do what it should, as measured.

    Args:
        step: Which step, e.g. ``"download"``, ``"configure"``, ``"generate"``.
        reason: What was measured, in one line.
    """

    def __init__(self, step: str, reason: str):
        super().__init__(f"{step}: {reason}")
        self.step, self.reason = step, reason


class UnsupportedCore(LiberoStepError):
    """The core's configurator is not a Qt program, so no agent can drive it."""


class Unlicensed(LiberoStepError):
    """The core needs an HDL license that this machine's Libero license does not include."""


#: What Libero's modal "Warning" says, right after a configurator's OK, when the core is
#: configured with an HDL license this machine does not have. Nothing is generated while it is up.
LICENSE_WARNING = "unavailable HDL license"

#: How the window that Libero shows while it generates is titled.
PROGRESS = "Generating"

#: What must be ticked in a core's configurator before its OK can generate anything, by the
#: core's name in the Catalog: entries of objects.yaml, in this order. Every other core is
#: generated with the settings its configurator proposes.
CHOICES = {
    "Chip Oscillators": ("oscillators.rc_50mhz", "oscillators.rc_50mhz_to_fabric"),
}


def root_cause(exc: BaseException) -> BaseException:
    """The end of an exception's ``__cause__`` chain."""
    while exc.__cause__ is not None:
        exc = exc.__cause__
    return exc


def say(exc: BaseException) -> str:
    """An exception's root cause in one line."""
    root = root_cause(exc)
    text = str(root).strip()
    return f"{type(root).__name__}: {text.splitlines()[0] if text else ''}"


def poll(fn, timeout: float, every: float = 0.25):
    """The first truthy value ``fn`` returns within ``timeout``, else None."""
    deadline = time.monotonic() + timeout
    while True:
        value = fn()
        if value:
            return value
        if time.monotonic() >= deadline:
            return None
        time.sleep(every)


def fresh(fn, attempts: int = 3):
    """``fn()``, called again when an object it looked up was destroyed before it was used.

    Libero rebuilds parts of its main window while it works: twice in one census run, the core
    after a downloaded core that failed found a handle it had just read already gone. Each
    attempt looks everything up again, so a retry is a fresh look, not the stale one repeated.
    """
    for attempt in range(attempts):
        try:
            return fn()
        except StaleObjectError:
            if attempt == attempts - 1:
                raise
            time.sleep(1.0)


# ------------------------------------------------------------------ windows


def titled(app) -> list[tuple[str, Window]]:
    """An application's windows that have a title, each with it. Popups have none.

    One that closes between being listed and being asked its title is left out: a window that
    shows progress does that whenever it likes.
    """
    found = []
    for window in app.windows:
        try:
            title = window.title
        except StaleObjectError:
            continue
        if title:
            found.append((title, window))
    return found


def main_window(app) -> Window:
    """Libero's main window, looked up each time: its title gains the project path.

    The window that shows Libero generating is listed ahead of it, and once closed under a lookup
    that was about to ask its title: MIV_ESS failed that way in one census.
    """
    return next(window for title, window in titled(app) if title.startswith("Libero"))


def configurator_window(app) -> Window | None:
    """The window of a core's configurator, if one is open in ``app``.

    Most are titled "Configurator"; some carry the core's name in front of it ("Chip Oscillators
    Configurator", "FAB CCC Configurator"), and the SRAMs say "Configure Micro SRAM".
    """
    return next((window for title, window in titled(app)
                 if "Configur" in title and not title.startswith("Libero")), None)


# ------------------------------------------------------------------ processes (Windows)

#: When this run began. No process that was there before it was started by a Libero of this run.
_RUN_BEGAN = time.time()


@functools.cache
def _toolhelp():
    """kernel32's process functions, typed once.

    A private WinDLL, so these declarations cannot collide with anyone else's use of
    ``ctypes.windll.kernel32``; and built once, because redeclaring the argument types on every
    call broke a second thread calling at the same time.
    """
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)]
        _fields_ += [(name, ctypes.c_size_t) for name in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
            "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
            "PagefileUsage", "PeakPagefileUsage", "PrivateUsage")]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(Entry))
    k32.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(Entry))
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.GetProcessTimes.argtypes = (wintypes.HANDLE, *[ctypes.POINTER(wintypes.FILETIME)] * 4)
    k32.K32GetProcessMemoryInfo.argtypes = (wintypes.HANDLE, ctypes.POINTER(Counters),
                                            wintypes.DWORD)
    return k32, Entry, Counters


def processes() -> dict[int, tuple[int, str]]:
    """Every process on the machine, as ``pid -> (parent pid, image name)``.

    Toolhelp rather than tasklist: asked before and after every core, a subprocess per question
    would cost a second each time.
    """
    k32, Entry, _ = _toolhelp()
    snapshot = k32.CreateToolhelp32Snapshot(0x2, 0)       # TH32CS_SNAPPROCESS
    found: dict[int, tuple[int, str]] = {}
    entry = Entry()
    entry.dwSize = ctypes.sizeof(Entry)
    try:
        ok = k32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            found[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile)
            ok = k32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snapshot)
    return found


def memory_mb(pid: int) -> int:
    """A process's private memory in MB, or 0 when it cannot be read.

    Worth watching for Libero: it is a 32-bit process, so it has a few GB of address space to
    spend however long a session runs.
    """
    k32, _, Counters = _toolhelp()
    handle = k32.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return 0
    try:
        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        if not k32.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return 0
        return counters.PrivateUsage // (1024 * 1024)
    finally:
        k32.CloseHandle(handle)


def started(pid: int) -> float:
    """When a process started, in seconds since the epoch, or 0 when Windows does not say."""
    from ctypes import wintypes

    k32, *_ = _toolhelp()
    handle = k32.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return 0.0
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not k32.GetProcessTimes(handle, *map(ctypes.byref, times)):
            return 0.0
        created = times[0].dwHighDateTime << 32 | times[0].dwLowDateTime    # 100 ns since 1601
        return created / 1e7 - 11_644_473_600
    finally:
        k32.CloseHandle(handle)


def children(pid: int) -> dict[int, str]:
    """Processes started by ``pid`` in this run, which its tests may end.

    Windows keeps the parent's id after the parent exits, and gives the id to another process
    later. A program whose parent is long gone can so look like a child of the Libero that has
    that id now, and is somebody's own. It was there before this run began.
    """
    return {child: name for child, (parent, name) in processes().items()
            if parent == pid and started(child) >= _RUN_BEGAN}


def alive(pid: int) -> bool:
    return pid in processes()


def kill(pid: int) -> None:
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)


def image_path(pid: int) -> str:
    from ctypes import wintypes

    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = wintypes.HANDLE
    handle = k32.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        ok = k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
        return buf.value if ok else ""
    finally:
        k32.CloseHandle(handle)


def window_titles(pid: int) -> list[str]:
    """The titles of a process's visible top-level windows; asked of Windows directly, at once."""
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            text = ctypes.create_unicode_buffer(1024)
            user32.GetWindowTextW(hwnd, text, len(text))
            found.append(text.value)
        return True

    user32.EnumWindows(each, 0)
    return found


def qt_verdict(exe: str) -> str:
    """What `liberaqt doctor` would say about a binary's Qt, without shelling out to it."""
    if not exe:
        return ""
    report = inspect_binary(exe)
    if report.linkage == "none":
        return NO_QT
    return f"Qt {report.qt_version or '?'}, {report.linkage}"


def describe(pids: dict[int, str]) -> str:
    """Name processes for a failure message: image, window title, and their Qt."""
    said = []
    for pid, name in sorted(pids.items()):
        if not alive(pid):
            said.append(f"{name} (pid {pid}, already exited)")
            continue
        verdict = qt_verdict(image_path(pid))
        title = next(filter(None, window_titles(pid)), "")
        said.append(f"{name} (pid {pid}, window {title!r}"
                    + (f"; {verdict})" if verdict else ")"))
    return ", ".join(said) or "nothing"


# ------------------------------------------------------------------ project folders


def is_open_in_libero(project: Path) -> bool:
    """Whether a Libero that is running has this project open, by what its title bar says."""
    inside = f"{project}\\".lower()
    return any(inside in title.lower() for pid, (_, image) in processes().items()
               if image.lower() == "libero.exe" for title in window_titles(pid))


def clear_projects(folder: Path) -> None:
    """Make ``folder`` ready for a run: there, and without the projects of earlier runs.

    A project that a running Libero has open stays, whoever started that Libero: a person
    looking at what a run left behind, or another run working in it. Files stay too, which is
    where the census keeps its reports.
    """
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.iterdir():
        if old.is_dir() and not is_open_in_libero(old):
            shutil.rmtree(old, ignore_errors=True)


# ------------------------------------------------------------------ the application


class LiberoApp:
    """A running Libero SoC, launched with an agent.

    Args:
        lq: The driver it was launched through.
        app: The launched application.
    """

    def __init__(self, lq: LiberaQt, app):
        self.lq = lq
        self.app = app
        self._catalog: Catalog | None = None

    @staticmethod
    def executable() -> str:
        """The newest installed ``libero.exe``; skips the test when there is none."""
        found = sorted(glob.glob(LIBERO_GLOB))
        if not found:
            pytest.skip("Libero is not installed")
        return found[-1]

    @classmethod
    def launch(cls, lq: LiberaQt, timeout: float = 240.0) -> LiberoApp:
        """Start Libero and wait for its main window, declining the update prompt."""
        libero = cls(lq, lq.launch(cls.executable(), timeout=timeout, object_map=OBJECTS))
        # "No" rather than "Yes": Yes reaches out to the network. Optional, because somebody
        # may have ticked "do not remind me".
        try:
            libero.app.wait_for_window(title="Information", timeout=60.0) \
                .obj("startup.dismiss").click()
        except LiberaQtError:
            pass
        libero.app.wait_for_window(title="Libero", timeout=120.0)
        libero.app.wait_for_idle(timeout=60.0)
        return libero

    @property
    def pid(self) -> int:
        return self.app.pid

    def is_alive(self) -> bool:
        """Whether Libero is still there to drive: its process running *and* its agent answering.

        A process that is killed or crashes takes a moment to finish dying -- terminating one is
        asynchronous on Windows -- and ``app.is_running`` says True all that while, which once
        let two more cores be blamed for a Libero that was already gone. The dropped connection
        says so at once.
        """
        if not self.app.is_running:
            return False
        try:
            _ = self.app.info           # a round trip to the agent
        except ConnectionLostError:
            return False
        return True

    def ending(self) -> str:
        """What became of a Libero that :meth:`is_alive` says is gone. Ends it if it still runs.

        A crash, an exit of its own accord and a connection lost to a Libero that still runs look
        the same to a test. A census that recorded only "exited" had nothing to tell them apart by.
        """
        ended = poll(lambda: not self.app.is_running, 10.0)
        code = self.app.close()                     # Libero's own, when it ended by itself
        return (f"its process ended with code {code:#x}" if ended
                else "its process still ran, and only the connection was gone")

    @property
    def main(self):
        """The main window, as :func:`main_window` finds it."""
        return main_window(self.app)

    # ---- what is on screen

    def show_tab(self, caption: str) -> None:
        """Bring a tab to the front by clicking it, as a user does: a dock's, or a design's.

        Libero remembers which dock tab was in front across sessions, so this is never optional.
        A design's tab gains a ``*`` while it has unsaved changes, which is ignored.
        """
        for bar in self.main.obj("main.dock_tabs").all():
            if not bar.is_visible:
                continue
            tab = next((t for t in bar.tabs() if t.rstrip("*").strip() == caption), None)
            if tab is not None:
                bar.select_tab(text=tab)
                return
        raise LiberoStepError("tab", f"no visible tab bar carries a {caption!r} tab")

    def stray_dialogs(self, expected=()) -> list:
        """Windows other than the main one and those ``expected``.

        The window that shows Libero generating is no dialog: it asks nothing, and closes itself.
        """
        return [window for title, window in titled(self.app)
                if not title.startswith(("Libero", PROGRESS)) and title not in expected]

    def dismiss(self, window) -> str:
        """Read what a dialog says, then close it by its most cautious button.

        Everything is read first: a dialog deleted on close (Core Information) has no title to
        ask for afterwards.
        """
        title, said = "", []
        try:
            title = window.title
            said = [lbl.text for lbl in window.locator("QLabel").all()
                    if lbl.text and lbl.is_visible]
        except LiberaQtError:
            pass
        for label in ("Cancel", "No", "Close", "OK"):
            try:
                window.locator(f"QPushButton[text='{label}']").click(timeout=0)
                break
            except LiberaQtError:
                continue
        return f"{title!r} said {said[:3]}"

    @staticmethod
    def said(window) -> str:
        """Everything a dialog's visible labels say, in one line."""
        try:
            return " ".join(lbl.text for lbl in window.locator("QLabel").all()
                            if lbl.text and lbl.is_visible)
        except LiberaQtError:
            return ""

    def log(self) -> str:
        """Every message in the Log tab; the first of its four views holds them all."""
        return self.main.obj("log.messages").first.text or ""

    def log_errors(self, since: int) -> str:
        lines = re.split(r"[\n\ufffc]+", self.log()[since:])
        return " | ".join(ln.strip() for ln in lines if "error" in ln.lower())[:400]

    # ---- processes Libero starts

    def reap(self, baseline: set[int]) -> dict[int, str]:
        """Kill whatever Libero started since ``baseline`` was taken, and say what it was."""
        spawned = {pid: name for pid, name in children(self.pid).items()
                   if pid not in baseline and name.lower() != "conhost.exe"}
        named = {pid: f"{name} ({describe({pid: name})})" for pid, name in spawned.items()}
        for pid in spawned:
            kill(pid)
        return named

    # ---- what a user creates

    def new_project(self, location: Path, name: str, part: str) -> Project:
        """Project > New Project: name, location, part, Finish.

        Keep ``location`` short: a long path makes Libero answer with a modal warning that
        blocks everything after it. And a name that already exists is refused three steps later.
        """
        self.main.menu("Project > New Project").trigger()
        dlg = self.app.wait_for_window(title="New project", timeout=30.0)
        _type_into(dlg.obj("wizard.project_name"), name)
        _type_into(dlg.obj("wizard.project_location"), str(location))
        dlg.obj("wizard.next").click()
        # The device page fills from a worker; item() retries until the part is there.
        dlg.obj("wizard.part_list").item(part, timeout=60.0)
        dlg.obj("wizard.part_list").select_item(text=part)
        dlg.obj("wizard.finish").click(timeout=30.0)
        if not poll(lambda: f"{name}.prjx" in self.main.title, 120.0):
            stray = [w.title for w in self.stray_dialogs(expected={"New project"})]
            raise LiberoStepError("project", f"{name} was not created; on screen: {stray}")
        self.app.wait_for_idle(timeout=60.0)
        return Project(self, location / name, name, part)

    def catalog(self) -> Catalog:
        """The Catalog dock. Brought to the front whenever one of its rows is addressed."""
        if self._catalog is None:
            self._catalog = Catalog(self)
        return self._catalog


def _type_into(field, text: str) -> None:
    """Click, select all, type over it: typing proves the field is really editable."""
    field.click()
    field.type(f"<Ctrl+A>{text}")


@dataclass
class Project:
    """A Libero project that is open.

    Attributes:
        libero: The application it is open in.
        dir: The project directory.
        name: The project name.
        part: The device part it targets; the family decides which cores the Catalog offers.
    """

    libero: LiberoApp
    dir: Path
    name: str
    part: str

    @property
    def work(self) -> Path:
        """``component/work``, where every generated component lands."""
        return self.dir / "component" / "work"

    def new_smartdesign(self, name: str) -> SmartDesign:
        """File > New > SmartDesign, and wait for its canvas."""
        main = self.libero.main
        main.menu("File > New > SmartDesign").trigger()
        dlg = self.libero.app.wait_for_window(title="Create New SmartDesign", timeout=30.0)
        _type_into(dlg.obj("smartdesign.component_name"), name)
        dlg.obj("smartdesign.ok").click(timeout=60.0)
        design = SmartDesign(self, name)
        if not poll(design.is_open, 90.0):
            raise LiberoStepError("smartdesign", f"no {name} canvas opened")
        self.libero.app.wait_for_idle(timeout=60.0)
        return design


# ------------------------------------------------------------------ the Catalog


@dataclass
class CatalogCore:
    """One core row in the Catalog, addressed by position: names repeat, positions do not."""

    category: int           # the category's row in the view
    index: int              # the core's row under its category
    cells: dict
    category_name: str

    @property
    def name(self) -> str:
        return str(self.cells.get("Name", ""))

    @property
    def version(self) -> str:
        return str(self.cells.get("Version", ""))

    @property
    def path(self) -> str:
        return f"{self.category}/{self.index}"


class Catalog:
    """The Catalog dock: a two-level tree, categories and then cores."""

    def __init__(self, libero: LiberoApp):
        self.libero = libero

    @property
    def view(self):
        return self.libero.main.obj("catalog.view")

    def cores(self, settle: float = 120.0) -> list[CatalogCore]:
        """Every core the Catalog lists, once it has stopped growing.

        It fills from the vault first and from the web repositories as they answer, and nothing
        on screen says when that is over, so this waits for two reads three seconds apart to
        agree. ``to_records()`` on the view reads the categories; chained off a category's row
        it reads that category's cores.
        """
        view = self.view
        view.row(index=0, timeout=120.0)
        # A slot, called rather than clicked: every core row then has an area to right-click.
        view.invoke("expandAll")
        previous: list[tuple[str, str]] = []
        deadline = time.monotonic() + settle
        while True:
            rows = fresh(lambda: [
                CatalogCore(c, i, core, str(category.get("Name", "")))
                for c, category in enumerate(view.to_records())
                for i, core in enumerate(view.row(index=c, timeout=0).to_records())])
            keys = [(r.name, r.version) for r in rows]
            if keys == previous or time.monotonic() > deadline:
                return rows
            previous = keys
            time.sleep(3.0)

    def relocate(self, core: CatalogCore) -> CatalogCore:
        """The same core in a fresh read, in case the Catalog reordered since ``core`` was read.

        Same category, name and version; its old position wins a tie, since names repeat.
        """
        same = [c for c in self.cores(settle=0) if (c.category_name, c.name, c.version)
                == (core.category_name, core.name, core.version)]
        if not same:
            raise LiberoStepError("address", f"{core.name} {core.version} is no longer listed "
                                             f"under {core.category_name}")
        return next((c for c in same if c.path == core.path), same[0])

    def find(self, name: str, version: str | None = None) -> CatalogCore:
        """The first core with this name (and version), in the Catalog's order."""
        for core in self.cores(settle=0):
            if core.name == name and version in (None, core.version):
                return core
        raise LiberoStepError("catalog", f"the Catalog lists no {name} {version or ''}")

    def cell(self, core: CatalogCore):
        """The core's Name cell, checked to still read the core's name.

        Name, because Function and Size are zero-width and a right-click needs an area.
        """
        self.libero.show_tab("Catalog")
        try:
            cell = self.view.row(index=core.category, timeout=0).cell(core.index, "Name",
                                                                      timeout=0)
            text = cell.text
        except ObjectNotFoundError:     # the category is shorter than it was
            text = None
        if text != core.name:
            # Downloading a core merges its duplicate listing into one row, which shifts every
            # row after it in that category.
            moved = self.relocate(core)
            cell = self.view.row(index=moved.category, timeout=0).cell(moved.index, "Name",
                                                                       timeout=0)
            if cell.text != core.name:
                raise LiberoStepError("address", f"row {core.path} reads {cell.text!r} now, "
                                                 f"and {core.name} could not be found again")
        return cell

    def menu(self, core: CatalogCore) -> list[str]:
        """What the core's context menu offers, read and closed without choosing."""
        return fresh(lambda: self.cell(core).context_menu_entries(timeout=0))

    def choose(self, core: CatalogCore, entry: str) -> None:
        """Right-click the core and choose ``entry``; returns once the click has landed."""
        def right_click() -> None:
            try:
                with self.libero.lq.timeout(5.0):
                    self.cell(core).context_menu(entry, timeout=0)
            except IdleTimeoutError:
                pass                    # the click landed; Libero is busy with what it started

        fresh(right_click)

    def is_installed(self, core: CatalogCore, design: str) -> bool:
        """Whether the core is in the vault: its menu offers to instantiate it, not Download."""
        entries = self.menu(core)
        if f"Instantiate in {design}" in entries:
            return True
        if "Download" in entries:
            return False
        if "Configure core" in entries:
            # In the vault, but Libero does not offer it to a SmartDesign here (CoreSMIP).
            raise UnsupportedCore("menu", f"Libero does not offer to instantiate it into "
                                          f"{design}; its menu offers {entries}")
        raise LiberoStepError("menu", f"its menu offers {entries or 'nothing'}, neither "
                                      f"'Instantiate in {design}' nor 'Download'")

    def download(self, core: CatalogCore, design: str,
                 timeout: float = 600.0) -> CatalogCore:
        """Download a core into the vault from its context menu, and wait until it is there.

        Done means two things measured: Libero logs "Core '<vlnv>' was successfully downloaded"
        -- any core's, since one downloads at a time and a core's vault name need not be its
        Catalog caption -- and the row's menu then offers to instantiate it.

        Returns:
            The core as the Catalog lists it now, re-read in case the download reordered it.
        """
        mark = len(self.libero.log())
        self.choose(core, "Download")
        done = re.compile(r"Core '[^']*' was successfully downloaded", re.IGNORECASE)

        def finished():
            stray = self.libero.stray_dialogs()
            if stray:
                raise LiberoStepError("download", "Libero answered with "
                                                  + self.libero.dismiss(stray[0]))
            if done.search(self.libero.log()[mark:]):
                return True
            errors = self.libero.log_errors(mark)
            if errors:
                raise LiberoStepError("download", f"log: {errors}")
            return False

        if not poll(finished, timeout, every=1.0):
            raise LiberoStepError("download", f"not downloaded after {timeout:.0f}s")
        core = self.relocate(core)
        if not self.is_installed(core, design):
            raise LiberoStepError("download", "Libero logged the download, but the row still "
                                              "offers Download")
        return core


def unlicensed_configurator(core: CatalogCore) -> str:
    """The configurator that the vault's copy of ``core`` is without for want of a license, or "".

    Whatever the license, the vault holds a core's description, which names the program that
    configures it and the HDL licenses it is offered under. CoreCIC, CoreRSDEC and CoreRSENC are
    offered as RTL only, and without a license for that the program is not in the vault. Of the
    212 core versions looked at, those three are the only ones like it.
    """
    for folder in VAULT.glob(f"*/*/{core.name}/{core.version}"):
        try:
            with zipfile.ZipFile(folder / "pkg" / "core_xml.zip") as package:
                inner = io.BytesIO(package.read("core_xml_fileset.zip"))
            with zipfile.ZipFile(inner) as files:
                text = "\n".join(files.read(name).decode("utf-8", "replace")
                                 for name in files.namelist())
        except (OSError, KeyError, zipfile.BadZipFile):
            continue                    # a core packed some other way says nothing either way
        program = re.search(r"<spirit:generatorExe>file://\{[^}]*\}/([^<]*)</spirit:generatorExe>"
                            r"\s*<spirit:apiType>[^<]*</spirit:apiType>"
                            r"\s*<spirit:group>Configurator,Win32<", text)
        offered = re.search(r"<spirit:name>Choice_HDL_license</spirit:name>(.*?)</spirit:choice>",
                            text, re.S | re.I)      # CoreRSENC says Choice_HDL_License
        if program is None or offered is None:
            continue
        name = program.group(1).rpartition("/")[2]
        licenses = re.findall(r">(\w+)</spirit:enumeration>", offered.group(1))
        if licenses == ["U"] and not any(folder.rglob(name)):       # U is what it calls RTL
            return name
    return ""


# ------------------------------------------------------------------ SmartDesign


@dataclass
class Configurator:
    """A core's configurator, open on screen.

    Attributes:
        app: The application it belongs to: a child process of its own, or Libero itself.
        window: Its window.
        closed: Tells whether it has gone, which is what an OK that was accepted does to it.
    """

    app: Application
    window: Window
    closed: Callable[[], bool]


class SmartDesign:
    """A SmartDesign component open on its canvas.

    Args:
        project: The project it belongs to.
        name: The component name.
    """

    def __init__(self, project: Project, name: str):
        self.project = project
        self.libero = project.libero
        self.name = name
        #: What the last :meth:`instantiate` had to do that a plain run does not, such as
        #: accepting Libero's offer of a different HDL license.
        self.notes: list[str] = []
        self._ports_before: set[str] = set()     # top-level ports before the last instantiate

    @property
    def instantiate_entry(self) -> str:
        """The Catalog menu entry that instantiates into this design."""
        return f"Instantiate in {self.name}"

    @property
    def dir(self) -> Path:
        return self.project.work / self.name

    # ---- the canvas

    @property
    def canvas(self) -> NlviewCanvas:
        """This design's canvas, its tab brought to the front if another design's is in front.

        A core whose configurator is a design of its own (the SmartFusion2 MSS) opens it in a
        second tab and leaves that one in front. Each tab has a canvas of its own, so the right
        one is picked by the design it shows, never by position.
        """
        designs = self._canvases()
        canvas = designs.get(self.name)
        if canvas is None:
            raise LiberoStepError("canvas", f"no canvas shows {self.name!r}; open: "
                                            f"{sorted(designs) or 'none'}")
        if not canvas._locator.is_visible:
            self.libero.show_tab(self.name)
        return canvas

    def _canvases(self) -> dict[str, NlviewCanvas]:
        """Every open design's canvas, by the design it shows."""
        found = {}
        for loc in self.libero.main.locator(NLVIEW_CLASS).all():
            canvas = NlviewCanvas(loc)
            found[(canvas.module_name.split() or [""])[0]] = canvas
        return found

    def is_open(self) -> bool:
        try:
            return self.canvas is not None
        except (LiberaQtError, LiberoStepError):
            return False

    def instances(self) -> list[str]:
        """Instance names on the canvas, read out of NLview itself."""
        return [o.name for o in self.canvas.instances(long=False)]

    def ports(self) -> list[str]:
        """Top-level port names."""
        return [e["words"][1] for e in parse_result(self.canvas.command("search port *"))
                if len(e.get("words") or []) > 1]

    def pins(self, instance: str) -> list[str]:
        """An instance's pin names; a bus interface counts as one pin."""
        found = parse_result(self.canvas.command(f"search -pos pin {instance} *"))
        return [e["words"][2] for e in found if len(e.get("words") or []) > 2]

    def fit(self) -> None:
        """SmartDesign > Zoom To Fit, so every object has a rectangle on screen."""
        self.libero.main.menu("SmartDesign > Zoom To Fit").trigger()

    def _point(self, objid: str, canvas: NlviewCanvas | None = None) -> tuple[int, int]:
        """Centre of an object's rectangle, in canvas pixels, from NLview's ``bbox``."""
        canvas = canvas or self.canvas
        x1, y1, x2, y2 = (int(v) for v in canvas.command(f"bbox {{{objid}}}").split())
        return (x1 + x2) // 2, (y1 + y2) // 2

    def _selection(self, canvas: NlviewCanvas | None = None) -> set[tuple[str, ...]]:
        ok, text = (canvas or self.canvas).try_command("selection")
        return {tuple(e["words"][:3]) for e in parse_result(text)} if ok and text else set()

    def _select(self, objids: list[str]) -> tuple[int, int]:
        """Click the first object and Ctrl+click the rest, as a user selects several.

        Every click is checked against NLview's selection, because a rectangle's centre is
        usually on its object but not always: a differential buffer's (CLKBUF_DIFF) is empty
        canvas, and a bus interface pin's (CoreMemCtrl's MEMDATA) can be another pin. A click
        that misses is tried again at other points inside the rectangle.

        Returns:
            Where the first object was clicked, which is where its menu opens.
        """
        canvas = self.canvas
        first = self._click_into(objids[0], canvas, modifiers=None)
        for objid in objids[1:]:
            self._click_into(objid, canvas, modifiers=["Ctrl"])
        return first

    def _click_into(self, objid: str, canvas: NlviewCanvas, modifiers) -> tuple[int, int]:
        """Click ``objid`` into the selection, checked; returns where the click landed it."""
        x1, y1, x2, y2 = (int(v) for v in canvas.command(f"bbox {{{objid}}}").split())
        want = tuple(objid.split())         # ("inst", I) / ("port", P) / ("pin", I, P)
        centre = ((x1 + x2) // 2, (y1 + y2) // 2)
        for fx, fy in ((0.5, 0.5), (0.5, 0.3), (0.5, 0.7), (0.3, 0.5), (0.7, 0.5),
                       (0.3, 0.3), (0.7, 0.7), (0.3, 0.7), (0.7, 0.3)):
            point = (int(x1 + (x2 - x1) * fx), int(y1 + (y2 - y1) * fy))
            before = self._selection(canvas) if modifiers else set()
            canvas._locator.click(position=point, modifiers=modifiers)
            after = self._selection(canvas)
            if any(entry[:len(want)] == want for entry in after):
                return point
            if modifiers and after != before:
                # The Ctrl+click toggled some other object; toggle it back before moving on.
                canvas._locator.click(position=point, modifiers=modifiers)
        return centre                       # nothing selected it; the caller's check says so

    # ---- what a user does to it

    def instantiate(self, core: CatalogCore, configurator_timeout: float = 60.0,
                    generate_timeout: float = 120.0) -> str:
        """Catalog > "Instantiate in <design>", through the configurator; returns the instance.

        A configurable core asks for a component name, then opens its configurator -- its own
        process, reached through its own agent, or a window inside Libero -- whose OK generates
        the component: its manifest, ``component/work/<name>/<name>_manifest.txt``, is what
        proves that. The settings it proposes are kept, but for what :data:`CHOICES` says a core
        cannot do without. A Macro Library primitive has neither and goes straight onto the
        canvas. Either way the instance is then read off the canvas.

        Raises:
            UnsupportedCore: The configurator is not a Qt program.
            Unlicensed: This machine's license does not cover the core.
            LiberoStepError: Any step went wrong, as measured.
        """
        libero, app = self.libero, self.libero.app
        self.notes = []
        self._ports_before = set(self.ports())
        before = set(self.instances())
        designs = set(self._canvases())
        baseline = set(children(libero.pid))
        seen = {e.pid for e in app.child_agents}
        mark = len(libero.log())
        began = time.time()
        libero.catalog().choose(core, self.instantiate_entry)

        def what_happened():
            if "Create Component" in [title for title, _ in titled(app)]:
                return "create"
            if set(self.instances()) - before:
                return "placed"
            if next((e for e in app.child_agents if e.pid not in seen), None) \
                    or configurator_window(app):
                return "configurator"
            if libero.stray_dialogs():
                return "dialog"
            return None

        happened = poll(what_happened, 30.0)
        if happened == "dialog" and not poll(lambda: not libero.stray_dialogs(), 5.0):
            raise LiberoStepError("menu", "Libero answered with "
                                          + libero.dismiss(libero.stray_dialogs()[0]))
        if happened in (None, "dialog"):
            raise LiberoStepError("menu", f"{self.instantiate_entry!r} opened nothing and "
                                          f"placed nothing in 30s")

        component = ""
        if happened == "create":
            component = self._name_component()
        if happened in ("create", "configurator"):
            configurator = self._await_configurator(core, component, seen, baseline, designs,
                                                    began, configurator_timeout)
            if configurator is not None:
                self._choose(core, configurator)
                self._press_ok(configurator)
            component = self._await_manifest(component, began, mark, generate_timeout)

        expected = component or core.name

        def placed():
            new = set(self.instances()) - before
            ours = sorted(n for n in new if n.lower().startswith(expected.lower()))
            return ours or (sorted(new) if not component else None)

        found = poll(placed, 60.0, every=0.5)
        if not found:
            errors = libero.log_errors(mark)
            raise LiberoStepError("instantiate", (
                f"no instance of {expected!r} on {self.name}; new instances: "
                f"{sorted(set(self.instances()) - before) or 'none'}"
                + (f"; log: {errors}" if errors else "")))
        return found[0]

    def _name_component(self) -> str:
        """Accept the component name "Create Component" proposes."""
        app = self.libero.app
        dlg = app.window(title="Create Component")
        name = dlg.obj("create_component.name").text
        # Libero stays busy for as long as the configurator it is about to open, so the click
        # lands and the wait for idle after it cannot succeed. `click(timeout=)` does not bound
        # that wait; the session timeout does.
        with self.libero.lq.timeout(3.0):
            try:
                dlg.obj("create_component.ok").click()
            except IdleTimeoutError:
                pass
            except LiberaQtError as exc:
                raise LiberoStepError("create", say(exc)) from None
        if "Create Component" in [title for title, _ in titled(app)]:
            try:
                refused = dlg.obj("create_component.error")
                why = refused.text if refused.is_visible else ""
            except LiberaQtError:       # closed between the two questions: not refused
                why = ""
            if why:
                raise LiberoStepError("create", f"Libero refused the name {name!r}: {why}")
        return name

    def _manifest(self, component: str, began: float) -> Path | None:
        """The configured component's manifest, which Libero writes last; None until then."""
        work = self.project.work
        if component:
            found = work / component / f"{component}_manifest.txt"
            return found if found.is_file() else None
        fresh = [m for m in work.glob("*/*_manifest.txt") if m.stat().st_mtime >= began]
        return fresh[0] if fresh else None

    def _await_configurator(self, core: CatalogCore, component: str, seen: set[int],
                            baseline: set[int], designs: set[str], began: float,
                            timeout: float) -> Configurator | None:
        """The core's configurator, or None when the core had nothing to configure.

        Most cores open one as a child process with an agent of its own; MIV_ESS's is a window
        inside Libero. A core with no parameters (CorePCIe_AHBLtoAXI) opens none: Libero
        generates it as soon as its name is accepted, and the manifest appearing is the answer.
        And the SmartFusion2 MSS starts no process at all: its configurator is a design of its
        own, opened in a tab inside Libero.

        Raises:
            UnsupportedCore: What Libero started instead is not a Qt program, or is a design of
                its own.
            Unlicensed: Nothing opened, and nothing can: see :func:`unlicensed_configurator`.
            LiberoStepError: Nothing appeared.
        """
        libero, app = self.libero, self.libero.app
        verdicts: dict[int, str] = {}
        patience = time.monotonic() + 10.0      # a configurator takes two or three seconds

        def non_qt_window() -> dict[int, str]:
            # A process Libero started with no Qt in it and a window up is a configurator no
            # agent can enter (CoreDDSConfigurator.exe); waiting longer will not change that.
            for pid, image in children(libero.pid).items():
                if pid in baseline or image.lower() == "conhost.exe":
                    continue
                if pid not in verdicts:
                    verdicts[pid] = qt_verdict(image_path(pid))
                if verdicts[pid] == NO_QT and window_titles(pid):
                    return {pid: image}
            return {}

        def either():
            agent = next((e for e in app.child_agents if e.pid not in seen), None)
            if agent is not None:
                return ("agent", agent)
            if self._manifest(component, began):
                return ("manifest", None)
            inside = configurator_window(app)
            if inside is not None:
                return ("window", inside)
            opened = set(self._canvases()) - designs
            if opened:
                return ("design", sorted(opened)[0])
            outside = non_qt_window()
            if outside:
                return ("foreign", outside)
            missing = unlicensed_configurator(core) if time.monotonic() > patience else ""
            return ("unlicensed", missing) if missing else None

        found = poll(either, timeout, every=0.5)
        if found is not None and found[0] == "unlicensed":
            raise Unlicensed("configure", f"nothing opened: the core is offered as RTL only, and "
                                          f"without a license for that its configurator, "
                                          f"{found[1]}, is not in the vault")
        if found is not None and found[0] == "design":
            raise UnsupportedCore("configure", f"its configurator is a design of its own, "
                                               f"{found[1]!r}, opened in a tab inside Libero; "
                                               f"this census does not drive those")
        if found is not None and found[0] == "foreign":
            raise UnsupportedCore("configure", "its configurator is not a Qt program, so no "
                                               f"agent can drive it: {describe(found[1])}")
        if found is not None and found[0] == "agent":
            return self._attach(found[1])
        if found is not None and found[0] == "window":
            return Configurator(app, found[1], functools.partial(self._has_gone, found[1]))
        if found is not None:
            return None
        spawned = {pid: image for pid, image in children(libero.pid).items()
                   if pid not in baseline and image.lower() != "conhost.exe" and alive(pid)}
        foreign = {pid: image for pid, image in spawned.items()
                   if qt_verdict(image_path(pid)) == NO_QT}
        if foreign:
            raise UnsupportedCore("configure", "its configurator is not a Qt program, so no "
                                               f"agent can drive it: {describe(foreign)}")
        raise LiberoStepError("configure", f"neither a configurator nor a generated component "
                                           f"appeared in {timeout:.0f}s; Libero is running "
                                           f"{describe(spawned)} and shows "
                                           f"{[title for title, _ in titled(app)]}")

    def _attach(self, endpoint) -> Configurator:
        """The configurator that runs as a child process of its own, once its window is up."""
        child = self.libero.app.attach_child(endpoint, object_map=OBJECTS)

        def window():
            try:
                return configurator_window(child)
            except LiberaQtError:
                return None             # still starting up

        found = poll(window, 30.0, every=0.5)
        if found is None:
            raise LiberoStepError("configure", f"no '... Configurator' window; the child shows "
                                               f"{[title for title, _ in titled(child)]}")
        return Configurator(child, found, lambda: not alive(endpoint.pid))

    def _has_gone(self, window: Window) -> bool:
        """Whether a window of Libero's is no longer on screen."""
        try:
            return window.resolve() not in {w.resolve() for w in self.libero.app.windows}
        except LiberaQtTimeoutError:
            return False                # too busy with what the click started to say

    def _choose(self, core: CatalogCore, configurator: Configurator) -> None:
        """Tick what :data:`CHOICES` names for this core, as a user has to before OK."""
        chosen = []
        for name in CHOICES.get(core.name, ()):
            option = configurator.window.obj(name)
            try:
                option.check()
                chosen.append(option.text)
            except LiberaQtError as exc:
                raise LiberoStepError("configure", f"{name} was not ticked: {say(exc)}") from None
        if chosen:
            self.notes.append(f"chosen in its configurator: {', '.join(chosen)}")

    def _press_ok(self, configurator: Configurator) -> None:
        """Press OK in the core's configurator, and wait until it has gone."""
        clicked = None
        try:
            with self.libero.lq.timeout(5.0):
                configurator.window.obj("configurator.ok").click(timeout=15.0)
        except (ConnectionLostError, IdleTimeoutError):
            # OK ends the process a configurator runs in, which takes the connection down before
            # the reply; one inside Libero leaves it busy generating. The window going is what
            # says the click worked.
            pass
        except LiberaQtError as exc:
            clicked = exc
        if not poll(configurator.closed, 60.0):
            said = [self.libero.said(window) for title, window in titled(configurator.app)
                    if not title.startswith("Libero")]
            raise LiberoStepError("configure", f"the configurator did not close: "
                                               f"{say(clicked) if clicked else 'OK was clicked'}"
                                               f"; it shows {[text[:200] for text in said]}")

    def _await_manifest(self, component: str, began: float, mark: int,
                        timeout: float) -> str:
        """Wait for the configured component's manifest, which Libero writes last.

        Libero may put up a modal instead, and then waits on it for as long as it is up. Its
        unavailable-HDL-license warning is answered Yes, which has Libero switch the core to the
        best license this machine has; if generating then fails as well, the core is
        :class:`Unlicensed`. Any other dialog fails the step at once, with what it said.

        Raises:
            Unlicensed: No HDL license this machine has can generate the core.
            LiberoStepError: Anything else went wrong, as measured.
        """
        libero = self.libero
        warned = False

        def manifest():
            nonlocal warned
            try:
                dialogs = libero.stray_dialogs()
            except LiberaQtTimeoutError:
                dialogs = []                # too busy generating to say
            for window in dialogs:
                if LICENSE_WARNING in libero.said(window):
                    if not warned:          # still listed for a moment after it is answered
                        warned = True
                        self.notes.append("configured with an unavailable HDL license; Libero "
                                          "switched it to the best available one")
                        try:
                            with libero.lq.timeout(3.0):
                                window.locator("QPushButton[text='Yes']").click(timeout=5.0)
                        except IdleTimeoutError:
                            pass            # it landed; Libero is generating
                    continue
                answer = libero.dismiss(window)
                errors = libero.log_errors(mark)
                log = f"; log: {errors}" if errors else ""
                if warned:
                    raise Unlicensed("generate core", (
                        "Libero warned it is configured with an unavailable HDL license; "
                        f"switched to the best available one, it answered with {answer}{log}"))
                raise LiberoStepError("generate core", f"Libero answered with {answer}{log}")
            return self._manifest(component, began)

        written = poll(manifest, timeout, every=0.5)
        if written is None:
            stray = self.libero.stray_dialogs()
            dialog = self.libero.dismiss(stray[0]) if stray else ""
            errors = self.libero.log_errors(mark)
            raise LiberoStepError("generate core", (
                f"no {component or 'new'} manifest after {timeout:.0f}s"
                + (f"; Libero answered with {dialog}" if dialog else "")
                + (f"; log: {errors}" if errors else "")))
        return written.parent.name

    def promote_all_pins(self, instance: str) -> list[str]:
        """Select every pin of ``instance`` and Promote to Top Level from one of them.

        Returns:
            The instance's pins, every one promoted. Each scalar pin is checked to have a port
            of its name; a bus interface pin, which has none, is named in :attr:`notes`.
        """
        pins = self.pins(instance)
        if not pins:
            raise LiberoStepError("promote", f"{instance} has no pins to promote")
        # A pin Libero gave a port itself when it placed the core is left out: Promote to Top
        # Level is greyed out for a selection that includes one (I/O primitives such as INBUF
        # and CLKBUF). Only ports new since then count -- an older port may share a pin's name.
        already = set(self.ports()) - self._ports_before
        todo = [pin for pin in pins if pin not in already]
        if todo:
            self.fit()
            objids = [f"pin {instance} {pin}" for pin in todo]
            self._select(objids)
            selected = {words[2] for words in self._selection() if words[0] == "pin"}
            missing = [pin for pin in todo if pin not in selected]
            if missing:
                raise LiberoStepError("promote", f"Ctrl+clicking selected {len(selected)} of "
                                                 f"{len(todo)} pins; missed {missing[:8]}")
            self.canvas._locator.context_menu("Promote to Top Level",
                                              position=self._point(objids[-1]), timeout=0)
        ports = self.ports()
        # NLview lists a bus interface pin (CoreJTAGDebug's JTAG_HEADER) beside its member pins
        # (TCK, TDI, ...). Promoting them all gives the members ports and the interface none,
        # and promoting the interface again on its own -- which Libero offers, and does --
        # still makes no port of its name. So such a pin is promoted on its own once more and
        # then named in a note; generating the design is what checks it is really connected.
        unnamed = []
        for pin in [pin for pin in pins if pin not in ports]:
            point = self._select([f"pin {instance} {pin}"])
            try:
                self.canvas._locator.context_menu("Promote to Top Level", position=point,
                                                  timeout=0)
            except LiberaQtError as exc:
                if not isinstance(root_cause(exc), NotActionableError):
                    raise                   # greyed out: already connected, which is fine
            unnamed.append(pin)
        ports = self.ports()
        unnamed = [pin for pin in unnamed if pin not in ports]
        if unnamed:
            self.notes.append(f"promoted, but no port carries their name (bus interfaces "
                              f"become their member ports): {unnamed[:6]}")
        if not set(ports) - self._ports_before:
            raise LiberoStepError("promote", f"promoting {len(pins)} pins made no top-level "
                                             f"port at all")
        return pins

    def generate(self, timeout: float = 300.0) -> None:
        """SmartDesign > Generate Component..., and wait for Libero to say how it went.

        Success is measured twice: the log says "Successfully generated component '<name>'",
        and ``<name>_manifest.txt`` was written after the click. A failed design rules check
        puts up a modal "Error"; it is read, dismissed, and reported with the DRC's own words.
        """
        libero = self.libero
        _ = self.canvas                 # the menu acts on whichever design's tab is in front
        mark = len(libero.log())
        began = time.time()
        try:
            with libero.lq.timeout(5.0):
                libero.main.menu("SmartDesign > Generate Component...").trigger()
        except IdleTimeoutError:
            pass                        # it landed; Libero is still generating
        success = f"successfully generated component '{self.name.lower()}'"

        def outcome():
            stray = libero.stray_dialogs()
            if stray:
                return ("dialog", libero.dismiss(stray[0]))
            if success in libero.log()[mark:].lower():
                return ("done", "")
            return None

        result = poll(outcome, timeout, every=0.5)
        if result is None:
            raise LiberoStepError("generate", f"no outcome after {timeout:.0f}s"
                                              + self._why(mark))
        if result[0] == "dialog":
            raise LiberoStepError("generate", f"Libero answered with {result[1]}"
                                              + self._why(mark))
        manifest = self.dir / f"{self.name}_manifest.txt"
        if not manifest.is_file() or manifest.stat().st_mtime < began - 1:
            raise LiberoStepError("generate", f"Libero logged success, but {manifest.name} was "
                                              f"not rewritten")

    def _why(self, mark: int) -> str:
        """The log's errors since ``mark``, and the design rules check's, for a failure."""
        said = []
        errors = self.libero.log_errors(mark)
        if errors:
            said.append(f"log: {errors}")
        drc = self.dir / f"{self.name}_DRC.xml"
        if drc.is_file():
            # <drc><StatusMessage>Error</StatusMessage><message>..</message><detail>..</detail>
            text = drc.read_text(encoding="utf-8", errors="replace")
            found = []
            for entry in re.findall(r"<drc>(.*?)</drc>", text, re.S):
                fields = {k: v.strip() for k, v in re.findall(r"<(\w+)>([^<]*)</\1>", entry)}
                found.append(f"{fields.get('StatusMessage', '?')}: {fields.get('message', '')}"
                             f" -- {fields.get('detail', '')}")
            if found:
                said.append(f"DRC: {' | '.join(found[:4])[:400]}")
        return ("; " + "; ".join(said)) if said else ""

    def delete(self, instances: list[str], ports: list[str]) -> None:
        """Select the instances and ports, and Delete them from an instance's menu.

        Ctrl+A and the Delete key do nothing on this canvas; the menu entry is the way. Some
        selections have no usable Delete: it is greyed out for a system primitive selected with
        its pad ports (SYSRESET, UJTAG), and a right-click on a differential buffer's centre
        (CLKBUF_DIFF) opened the canvas's own menu. Then the instances go on their own, and the
        ports after them, each from its own menu.
        """
        if not instances and not ports:
            return
        self.fit()
        insts = [f"inst {name}" for name in instances]
        if not self._delete(insts + [f"port {name}" for name in ports]):
            if insts:
                self._delete(insts)
            for port in [p for p in ports if p in self.ports()]:
                self._delete([f"port {port}"])
        left = (set(instances) & set(self.instances())) | (set(ports) & set(self.ports()))
        if left:
            raise LiberoStepError("delete", f"still on the canvas: {sorted(left)[:8]}")

    def _delete(self, objids: list[str]) -> bool:
        """Select ``objids`` and choose Delete from the first one's menu.

        Returns:
            False when that menu has no Delete to choose, greyed out or missing.
        """
        def once() -> bool:
            point = self._select(objids)
            try:
                self.canvas._locator.context_menu("Delete", position=point, timeout=0)
            except LiberaQtError as exc:
                # timeout=0 still wraps the agent's answer in a timeout; the cause says which.
                if isinstance(root_cause(exc), (NotActionableError, ObjectNotFoundError)):
                    return False
                raise
            return True

        return fresh(once)

    def clear(self) -> None:
        """Delete everything on the canvas: every instance and every top-level port."""
        self.delete(self.instances(), self.ports())
