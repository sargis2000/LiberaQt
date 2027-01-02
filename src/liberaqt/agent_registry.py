# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""Locate the agent binary whose ABI matches the application under test.

A Qt plugin must be built against the same Qt minor version and the same compiler/stdlib as the
host process. Guessing wrong means Qt silently refuses to load the plugin, which produces a
mystifying "agent never connected" failure. So: detect first, fail loudly with a fix command.
"""

from __future__ import annotations

import json
import mmap
import os
import platform
import re
import struct
import subprocess
import sys
import sysconfig
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import AgentMismatchError

SUPPORTED_QT = ("6.7", "6.5", "5.15")

#: Qt versions that changed the private function an agent links, so that an agent built before one
#: of them cannot load from there on.
#:
#: Qt lets a plugin built against an older minor version in, which is a promise about its public
#: interface. The agent also links ``QWindowSystemInterface``, which is private, and 6.7 renamed
#: the function that activates a window. Measured on every minor version from 6.5 to 6.13: an agent
#: for 6.5 loads into 6.5 and 6.6 and into none after them, and one for 6.7 into all from 6.7 on.
#: ``agent/src/compat.h`` has both names.
PRIVATE_API_CHANGES = ("6.7",)

#: What the plugin key of the agent built without Qt Quick ends with, after the build's own key.
WIDGETS_KEY_SUFFIX = "_widgets"


def cache_dir() -> Path:
    """Where downloaded agent binaries live.

    Honours ``LIBERAQT_CACHE``, then the platform convention: ``%LOCALAPPDATA%`` on Windows,
    ``XDG_CACHE_HOME`` elsewhere.

    Returns:
        The cache directory, which may not exist yet.
    """
    env = os.environ.get("LIBERAQT_CACHE")
    if env:
        return Path(env)
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / "liberaqt"


#: Name of the manifest an install carries, at the prefix root.
#:
#: Written by the agent's CMake (and topped up by agent_install with where the archive came
#: from). Without it an installed agent is an anonymous .dll and "is mine out of date?" has no
#: answer -- which is why every build predating this reports its revision as unknown rather than
#: pretending to be current.
MANIFEST_NAME = "liberaqt-agent.json"


@dataclass
class AgentBuild:
    """One installed agent binary, identified by the build it is compatible with.

    A Qt plugin must be built against the same Qt minor version and the same compiler and
    standard library as its host process, so all three parts matter when choosing one.

    Attributes:
        qt: Qt minor version, e.g. ``"6.7"``.
        platform_tag: Platform and architecture, e.g. ``"windows-x86_64"``.
        compiler: Toolchain, e.g. ``"gcc"``, ``"msvc2022"``, ``"mingw"``.
        root: Install prefix, containing ``plugins/generic/``.
    """

    qt: str                 # "6.7"
    platform_tag: str       # "linux-x86_64" | "windows-x86_64"
    compiler: str           # "gcc" | "msvc2019" | "msvc2022"
    root: Path              # contains plugins/generic/<lib>

    @property
    def plugin_dir(self) -> Path:
        """Directory to put on ``QT_PLUGIN_PATH``."""
        return self.root / "plugins"

    @property
    def library(self) -> Path:
        """Full path to the plugin binary, whether or not it exists."""
        name = "liberaqt.dll" if "windows" in self.platform_tag else "libliberaqt.so"
        return self.plugin_dir / "generic" / name

    @property
    def widgets_library(self) -> Path:
        """The same agent built without Qt Quick, whether or not it exists.

        The agent that drives QML links Qt Quick, so it cannot load into an application that ships
        without it, which a widgets application normally does.
        """
        library = self.library
        return library.with_name(f"{library.stem}_widgets{library.suffix}")

    @property
    def plugin_keys(self) -> list[str]:
        """The keys a launch asks Qt for, the agent with Qt Quick first.

        Returns:
            One key, or two when the build has an agent without Qt Quick beside the full one.
        """
        keys = [self.abi_key]
        if self.widgets_library.is_file():
            keys.append(self.abi_key + WIDGETS_KEY_SUFFIX)
        return keys

    def exists(self) -> bool:
        """Whether the plugin binary is actually present.

        Returns:
            True if the file exists.
        """
        return self.library.is_file()

    @property
    def abi_key(self) -> str:
        """Plugin key this build must advertise, unique to its Qt version, bitness and compiler.

        Returns:
            A key such as ``"liberaqt_5_15_64_msvc"``.
        """
        return plugin_key_for(self.qt, self.platform_tag, self.compiler)

    @property
    def manifest(self) -> dict[str, Any]:
        """What this install records about itself, empty when it predates manifests.

        Returns:
            The parsed manifest, or ``{}`` when absent or unreadable.
        """
        try:
            with open(self.root / MANIFEST_NAME, encoding="utf-8") as handle:
                loaded = json.load(handle)
        except (OSError, ValueError):
            return {}
        return loaded if isinstance(loaded, dict) else {}

    @property
    def revision(self) -> str:
        """Source revision this build came from, or ``"unknown"``.

        Returns:
            A ``git describe`` string such as ``"443bf85"``, possibly ``-dirty``.
        """
        return str(self.manifest.get("revision") or "unknown")

    def advertises_abi_key(self) -> bool:
        """Whether each installed binary carries the plugin key a launch asks for it by.

        A build predating those keys advertises only ``liberaqt``, and one key cannot serve two
        ABIs: Qt binds a key to a single library, so such an agent quietly locks every other
        architecture in the process tree out of loading one. Nothing reports that -- no agent, no
        port file, no error -- so it is worth detecting here rather than in the field.

        Returns:
            True if every key is present, False if one is absent or a file cannot be read.
        """
        try:
            return all(key.encode() in library.read_bytes() for key, library
                       in zip(self.plugin_keys, (self.library, self.widgets_library), strict=False))
        except OSError:
            return False

    def __str__(self) -> str:
        return f"qt{self.qt}-{self.platform_tag}-{self.compiler}"


#: Architecture names that mean a 64-bit build. Anything else is treated as 32-bit.
_ABI64_ARCHES = frozenset({"x86_64", "amd64", "arm64", "aarch64"})

#: Tag compiler -> the compiler family in a plugin key. Two builds differing only in toolchain are
#: as unloadable in each other's process as two differing in architecture, so the key has to
#: separate them -- but only by family, since that is all CMAKE_CXX_COMPILER_ID reports.
_COMPILER_FAMILIES = (
    ("msvc", "msvc"),
    ("llvm-mingw", "clang"),
    ("clang", "clang"),
    ("mingw", "gnu"),
    ("gcc", "gnu"),
)


def plugin_key_for(qt: str, platform_tag: str, compiler: str) -> str:
    """The plugin key a build with this ABI advertises, alongside the plain ``liberaqt``.

    Qt binds a plugin key to exactly one library, so every build that can coexist on one
    ``QT_PLUGIN_PATH`` needs a key of its own or it locks the others out in silence. What makes
    two plugins mutually unloadable is Qt minor version, pointer size and compiler together --
    pointer size alone is not enough, as a 64-bit MinGW plugin cannot load into a 64-bit MSVC
    application any more than a 32-bit one could.

    Kept in step with ``agent/CMakeLists.txt``, which generates the same string at build time.

    Args:
        qt: Qt minor version, e.g. ``"5.15"``.
        platform_tag: Platform and architecture, e.g. ``"windows-x86_64"``.
        compiler: Toolchain from the tag, e.g. ``"msvc2019"`` or ``"mingw"``.

    Returns:
        A key such as ``"liberaqt_5_15_64_msvc"``.
    """
    arch = platform_tag.rsplit("-", 1)[-1].lower()
    bits = "64" if arch in _ABI64_ARCHES else "32"
    return f"liberaqt_{qt.replace('.', '_')}_{bits}_{compiler_family(compiler, platform_tag)}"


def compiler_family(compiler: str, platform_tag: str) -> str:
    """The family a toolchain belongs to, which is what decides whether a plugin can load.

    MSVC 2015, 2019 and 2022 are one family and binary compatible; MinGW and MSVC are not, since
    they mangle C++ names differently and link different runtimes. On Linux GCC and Clang are one,
    since they follow the same rules there: a Qt built by either takes an agent built by the other.

    Args:
        compiler: A toolchain name from a tag or a binary, e.g. ``"msvc2019"``, ``"mingw"``.
        platform_tag: What it builds for, e.g. ``"windows-x86_64"``.

    Returns:
        ``"msvc"``, ``"gnu"`` or ``"clang"``.
    """
    if platform_tag.startswith("linux-"):
        return "gnu"
    return next((f for prefix, f in _COMPILER_FAMILIES if compiler.startswith(prefix)), "gnu")


def abi_key_for(platform_tag: str) -> str:
    """Deprecated: the pointer-size-only key.

    Superseded by ``plugin_key_for()``, which also separates Qt versions and compilers. Two builds
    of the same bitness but different toolchains collided under this scheme, which stopped an MSVC
    application finding its agent once a MinGW one was installed beside it.

    Args:
        platform_tag: A tag such as ``"windows-x86_64"``.

    Returns:
        ``"liberaqt_64"`` or ``"liberaqt_32"``.
    """
    arch = platform_tag.rsplit("-", 1)[-1].lower()
    return "liberaqt_64" if arch in _ABI64_ARCHES else "liberaqt_32"


def version_key(qt: str) -> tuple[int, ...]:
    """A Qt minor version as a sortable tuple, so 6.10 orders above 6.9 rather than below it."""
    parts = []
    for piece in qt.split("."):
        parts.append(int(piece) if piece.isdigit() else 0)
    return tuple(parts)


def _same_series(a: str, b: str) -> bool:
    """Whether two Qt versions share a major release, which is the compatibility boundary."""
    return a.split(".")[0] == b.split(".")[0]


def loads_into(agent_qt: str, app_qt: str) -> bool:
    """Whether an agent built against one Qt version can load into an application using another.

    Qt refuses a plugin built against a newer version of itself or another major one, and says
    nothing. An older one of the same major release is let in, but it only works as long as the
    private function the agent links has kept its name: see ``PRIVATE_API_CHANGES``.

    Args:
        agent_qt: Qt minor version the agent was built against.
        app_qt: Qt minor version of the application.

    Returns:
        True when the agent can load.
    """
    agent, app = version_key(agent_qt), version_key(app_qt)
    return (_same_series(agent_qt, app_qt) and agent <= app
            and not any(agent < version_key(change) <= app for change in PRIVATE_API_CHANGES))


def current_platform_tag() -> str:
    """Platform tag for the machine we are running on.

    Returns:
        A tag such as ``"linux-x86_64"`` or ``"windows-x86_64"``, matching the naming used for
        installed agent directories.
    """
    machine = platform.machine().lower()
    machine = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "aarch64"}.get(machine, machine)
    if sys.platform.startswith("linux"):
        return f"linux-{machine}"
    if sys.platform == "win32":
        return f"windows-{machine}"
    if sys.platform == "darwin":
        return f"macos-{machine}"
    return f"{sys.platform}-{machine}"


# ------------------------------------------------------------------ AUT inspection

#: A soname with the minor version in it. An application names the major one only, as a rule.
_QT_LIB_RE = re.compile(rb"libQt\dCore\.so\.(\d+)\.(\d+)")
#: The "d" is for the debug build of Qt, which is a library of its own in a kit for MSVC.
_QT_DLL_RE = re.compile(r"Qt(\d)Core(d?)\.dll", re.I)


@dataclass(frozen=True)
class _QtCore:
    """The QtCore an application uses, which tells its Qt from any other on the machine.

    Attributes:
        name: What the application calls it, such as ``libQt6Core.so.6`` or ``Qt6Core.dll``.
        file: The file the system will load for it, or None when it finds none.
    """

    name: str
    file: Path | None

    @property
    def is_debug(self) -> bool:
        """Whether this is the debug build that an MSVC kit has beside the release one."""
        m = _QT_DLL_RE.fullmatch(self.name)
        return bool(m and m.group(2))


def _qtcore_of(executable: str | Path, env: Mapping[str, str] | None = None) -> _QtCore | None:
    """The QtCore an application will run with, found the way the system finds it.

    That is not always beside the application, nor named in it. A program that has just been
    built has its Qt on ``PATH``, and a large one keeps its code in libraries and is a few lines
    itself. Both used to be refused, as using Qt "6.?" and as "may not be a Qt application".

    Args:
        executable: Path to the application.
        env: The environment it runs in, for where that says its libraries are. Defaults to the
            current one.

    Returns:
        The library, or None when the application does not use one, as far as it shows.
    """
    env = os.environ if env is None else env
    if sys.platform.startswith("linux"):
        for line in _ldd(executable, env):
            if m := re.search(r"(libQt\dCore\.so\S*)\s*=>\s*(\S+)", line):
                # Otherwise: "libQt6Core.so.6 => not found"
                return _QtCore(m.group(1), None if m.group(2) == "not" else Path(m.group(2)))
    elif sys.platform == "win32":
        return _qtcore_on_windows(Path(executable), env)
    return None


def _qtcore_on_windows(executable: Path, env: Mapping[str, str]) -> _QtCore | None:
    """Follow what a program imports, and what that imports, to its QtCore.

    Args:
        executable: The program.
        env: Its environment.

    Returns:
        The library, or None.
    """
    data = executable.read_bytes()
    arch = _pe_machine(data)
    folders, system = _dll_folders(executable, arch, env)
    queue, seen = [executable], set[str]()
    while queue:
        for name in _imported_dlls(queue.pop(0)):
            if name.lower() in seen:
                continue
            seen.add(name.lower())
            file = _find_dll(name, folders, arch)
            if _QT_DLL_RE.fullmatch(name):
                return _QtCore(name, file)
            if file and file.parent not in system:
                queue.append(file)
    # Not imported, but loaded by name once it runs.
    if m := re.search(_QT_DLL_RE.pattern.encode(), data, re.I):
        name = m.group(0).decode()
        return _QtCore(name, _find_dll(name, folders, arch))
    return None


def _dll_folders(executable: Path, arch: str | None,
                 env: Mapping[str, str]) -> tuple[list[Path], list[Path]]:
    """Where Windows looks for the DLLs of a program, in order.

    Args:
        executable: The program, whose own folder comes first.
        arch: What it is built for, as ``_pe_machine()`` says.
        env: Its environment, for ``PATH``.

    Returns:
        All the folders, and those among them that belong to Windows.
    """
    root = Path(env.get("SystemRoot", r"C:\Windows"))
    path = next((value for name, value in env.items() if name.upper() == "PATH"), "")
    system = [root / ("SysWOW64" if arch == "x86" else "System32"), root / "System32", root]
    return [executable.resolve().parent, *system,
            *(Path(p) for p in path.split(os.pathsep) if p)], system


def _find_dll(name: str, folders: Iterable[Path], arch: str | None) -> Path | None:
    """The first DLL of a name that a program of ``arch`` can load, or None.

    Args:
        name: The DLL, as an import table has it.
        folders: Where to look, in order.
        arch: What the program is built for. One for another processor is passed over.

    Returns:
        Its path.
    """
    # api-ms-win-* and ext-ms-* are names Windows maps to other DLLs; no such file exists.
    if name.lower().startswith(("api-ms-win-", "ext-ms-")):
        return None
    for folder in folders:
        try:
            with open(folder / name, "rb") as handle:
                if _pe_machine(handle.read(0x400)) in (arch, None):
                    return folder / name
        except OSError:
            continue
    return None


def _imported_dlls(file: Path) -> list[str]:
    """The DLLs a file imports, read without loading all of it: a browser engine has 200 MB.

    Args:
        file: A program or a DLL.

    Returns:
        Their names, none for a file that is neither or cannot be read.
    """
    try:
        with (open(file, "rb") as handle,
              mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data):
            return _pe_imported_dlls(data)
    except (OSError, ValueError):       # an empty file cannot be mapped
        return []


def _version_of(core: _QtCore) -> str | None:
    """The minor version of a QtCore, read from its file.

    Its name says the major one only, on every platform: ``libQt6Core.so.6``, ``Qt6Core.dll``.

    Args:
        core: The library.

    Returns:
        Such as ``"6.7"``, or None when the file is not found or does not say.
    """
    if core.file is None:
        return None
    file = Path(os.path.realpath(core.file))        # libQt6Core.so.6 is a link to ...so.6.7.2
    if m := re.search(r"libQt\dCore\.so\.(\d+)\.(\d+)", file.name):
        return f"{m.group(1)}.{m.group(2)}"
    if m := _QT_DLL_RE.fullmatch(file.name):
        minor = _dll_minor_version(file)
        if minor is not None:
            return f"{m.group(1)}.{minor}"
    stamp = _qt_build_stamp(file.read_bytes())
    return stamp[0] if stamp else None


def detect_qt_version(executable: str, env: Mapping[str, str] | None = None) -> str | None:
    """Best-effort detection of the Qt version an application uses.

    Args:
        executable: Path to the application.
        env: The environment it runs in, which can say where its Qt is. Defaults to the current
            one.

    Returns:
        A minor version such as ``"6.7"``, or None if it cannot tell.
    """
    report = inspect_binary(executable, env)
    return report.qt_version if report.linkage == "dynamic" else None


def _ldd(executable: str | Path, env: Mapping[str, str]) -> list[str]:
    """What ``ldd`` prints about an executable: where the dynamic loader finds its libraries.

    A link is followed first, as the system does when it runs one. An application finds its Qt
    relative to its own folder, and ``ldd`` takes the folder of the path it is given for that: asked
    about a link in ``/usr/bin`` it found nothing, and the application read as "Qt unknown".

    Args:
        executable: Path to the application.
        env: The environment it runs in, for its ``LD_LIBRARY_PATH``.

    Returns:
        The lines, none for a file that is not a dynamic executable.
    """
    return subprocess.run(["ldd", os.path.realpath(executable)], capture_output=True, text=True,
                          timeout=15, env={**env, "LC_ALL": "C"}).stdout.splitlines()


def qt_library_dir(executable: str, env: Mapping[str, str] | None = None) -> Path | None:
    """The directory an executable loads its QtCore from on Linux, as the dynamic linker sees it.

    The agent links QtWidgets, and QtQuick and QtQml where the kit has them. An application that
    has not loaded one of those itself, as a QML program that starts from QtQml has not, leaves
    the agent's dependency unresolvable: a ``dlopen``'d plugin does not inherit the executable's
    ``RUNPATH``, so Qt drops the plugin in silence. That is the normal case for a Qt from the
    online installer or aqt, which lives outside the system library path. The launcher puts this
    directory on ``LD_LIBRARY_PATH`` to close it.

    Args:
        executable: Path to the application.
        env: The environment it runs in. Defaults to the current one.

    Returns:
        The directory holding the ``libQt<N>Core.so`` the executable resolves, or None when not
        on Linux, and when ``ldd`` cannot say.
    """
    if not sys.platform.startswith("linux"):
        return None
    try:
        core = _qtcore_of(executable, env)
    except Exception:  # noqa: BLE001 - best effort; without it the launch proceeds unchanged
        return None
    return core.file.parent if core and core.file else None


def _dll_minor_version(dll: Path) -> int | None:
    """Read a DLL's FileVersion minor number (Windows only). Placeholder for a PE parser."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        import ctypes.wintypes as wt

        size = ctypes.windll.version.GetFileVersionInfoSizeW(str(dll), None)
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        ctypes.windll.version.GetFileVersionInfoW(str(dll), 0, size, buf)
        value = ctypes.c_void_p()
        length = wt.UINT()
        if not ctypes.windll.version.VerQueryValueW(buf, "\\", ctypes.byref(value),
                                                    ctypes.byref(length)):
            return None
        # VS_FIXEDFILEINFO: [0] signature, [1] struct version, [2] dwFileVersionMS.
        # dwFileVersionMS packs HIWORD=major, LOWORD=minor.
        ffi = ctypes.cast(value, ctypes.POINTER(ctypes.c_uint32 * 4)).contents
        return ffi[2] & 0xFFFF
    except Exception:  # noqa: BLE001
        return None


# ------------------------------------------------------------------ target inspection

#: Qt stamps QLibraryInfo::build() into the binary that carries QtCore -- the shared library for a
#: normal build, the executable itself for a static one. It states the version, the linkage and the
#: compiler outright, which beats inferring any of them:
#:   Qt 6.7.2 (x86_64-little_endian-llp64 static release build; by MSVC 2019)
_QT_BUILD_RE = re.compile(rb"Qt (\d+)\.(\d+)\.(\d+) \(([^\x00]{0,220})")

_COMPILERS = ((b"MSVC 2022", "msvc2022"), (b"MSVC 2019", "msvc2019"),
              (b"MSVC 2017", "msvc2017"), (b"MSVC", "msvc"),
              (b"MinGW", "mingw"), (b"GCC", "gcc"), (b"Clang", "clang"))


@dataclass
class BinaryReport:
    """What a target executable says about whether the agent can be loaded into it.

    Attributes:
        path: The executable inspected.
        qt_version: Qt minor version such as ``"6.7"``, or None if it could not be determined.
        linkage: ``"dynamic"``, ``"static"``, ``"none"`` (no Qt at all) or ``"unknown"``, as for
            a script or an AppImage, which starts the application rather than being it.
        toolchain: Compiler that built Qt, e.g. ``"msvc2019"``, when the binary says so.
        arch: Architecture of the *target*, e.g. ``"x86"``. A 32-bit application on a 64-bit host
            needs a 32-bit agent, so this must never be inferred from the host.
        debug: Whether it uses the debug build of Qt that a kit for MSVC has, into which only a
            debug build of the agent loads.
        injectable: Whether the generic-plugin mechanism can work at all.
        reason: Why not, when ``injectable`` is False, or what else stands in the way.
    """

    path: Path
    qt_version: str | None = None
    linkage: str = "unknown"
    toolchain: str | None = None
    arch: str | None = None
    debug: bool = False
    injectable: bool = False
    reason: str = ""


#: PE COFF machine values worth distinguishing.
_PE_MACHINES = {0x14C: "x86", 0x8664: "x86_64", 0xAA64: "aarch64"}


def _pe_machine(data: bytes) -> str | None:
    """Architecture a PE binary was built for.

    Args:
        data: The first kilobyte of the file is enough.

    Returns:
        ``"x86"``, ``"x86_64"``, ``"aarch64"``, or None if this is not a PE.
    """
    try:
        if data[:2] != b"MZ":
            return None
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        if data[pe:pe + 4] != b"PE\0\0":
            return None
        return _PE_MACHINES.get(struct.unpack_from("<H", data, pe + 4)[0])
    except Exception:  # noqa: BLE001 - inspection is best effort by design
        return None


def target_platform_tag(executable: str) -> str:
    """Platform tag an agent must carry to be loadable into this executable.

    Deliberately not ``current_platform_tag()``: a 32-bit application runs perfectly well on a
    64-bit host, and pointing its user at an x86_64 agent produces a plugin that silently refuses to
    load. Falls back to the host tag when the target cannot be read.

    Args:
        executable: Path to the application binary.

    Returns:
        A tag such as ``"windows-x86"``.
    """
    try:
        arch = _pe_machine(Path(executable).read_bytes()[:0x400])
    except OSError:
        arch = None
    if not arch:
        return current_platform_tag()
    system = current_platform_tag().split("-")[0]
    return f"{system}-{arch}"


def _pe_imported_dlls(data: bytes | mmap.mmap) -> list[str]:
    """DLL names in a PE import table.

    Args:
        data: Whole file contents.

    Returns:
        The imported DLL names, or an empty list if this is not a parseable PE.
    """
    try:
        if data[:2] != b"MZ":
            return []
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        if data[pe:pe + 4] != b"PE\0\0":
            return []
        n_sections = struct.unpack_from("<H", data, pe + 6)[0]
        opt_size = struct.unpack_from("<H", data, pe + 20)[0]
        opt = pe + 24
        pe32plus = struct.unpack_from("<H", data, opt)[0] == 0x20B

        sections = []
        for i in range(n_sections):
            off = opt + opt_size + i * 40
            v_size, v_addr, r_size, r_addr = struct.unpack_from("<IIII", data, off + 8)
            sections.append((v_addr, max(v_size, r_size), r_addr))

        def to_offset(rva: int) -> int | None:
            for v_addr, size, r_addr in sections:
                if v_addr <= rva < v_addr + size:
                    return r_addr + (rva - v_addr)
            return None

        import_rva = struct.unpack_from("<I", data, opt + (112 if pe32plus else 96) + 8)[0]
        cursor = to_offset(import_rva)
        if not cursor:
            return []
        names: list[str] = []
        while len(names) < 512:
            name_rva = struct.unpack_from("<I", data, cursor + 12)[0]
            if name_rva == 0:
                break
            at = to_offset(name_rva)
            if at is None:
                break
            names.append(data[at:data.find(b"\0", at)].decode("latin-1"))
            cursor += 20
        return names
    except Exception:  # noqa: BLE001 - inspection is best effort by design
        return []


def _qt_build_stamp(data: bytes) -> tuple[str, str, str | None] | None:
    """Parse Qt's embedded build string.

    Args:
        data: Whole file contents.

    Returns:
        ``(qt_minor, linkage, toolchain)`` or None when the stamp is absent.
    """
    match = _QT_BUILD_RE.search(data)
    if not match:
        return None
    detail = match.group(4)
    linkage = "static" if b"static" in detail else "dynamic"
    toolchain = next((tag for needle, tag in _COMPILERS if needle in detail), None)
    return f"{int(match.group(1))}.{int(match.group(2))}", linkage, toolchain


def is_script(path: str | Path) -> bool:
    """Whether a file is a script, which starts an application rather than being one.

    Args:
        path: The file.

    Returns:
        True for a batch file, and for a file whose first line names its interpreter.
    """
    path = Path(path)
    if path.suffix.lower() in (".bat", ".cmd"):
        return True
    try:
        with path.open("rb") as handle:
            return handle.read(2) == b"#!"
    except OSError:
        return False


#: What to say about an application that uses the debug build of an MSVC Qt.
_DEBUG_BUILD = (
    "it is a debug build, which uses {core}. Qt built with MSVC lets no release plugin into one "
    "(\"Cannot mix debug and release libraries\"), and the published agents are release builds. "
    "Drive a release build of it instead, or a RelWithDebInfo one, which keeps the debug "
    "information and uses the release Qt. An agent for debug builds is described at "
    "https://sargis2000.github.io/LiberaQt/getting-started/install/#a-debug-build-with-msvc"
)


def _not_found(core: _QtCore) -> str:
    """What to say about an application whose QtCore the system does not find.

    Args:
        core: The library, whose ``file`` is None.

    Returns:
        The reason, starting in lower case and without a full stop at the end.
    """
    if sys.platform == "win32":
        where, variable = "neither beside it nor on PATH", "PATH"
    else:
        where, variable = "not where the system looks for libraries", "LD_LIBRARY_PATH"
    return (f"it uses {core.name}, which is {where}, so its version cannot be told, and as things "
            f"are it could not start either. Name the folder of its Qt libraries in {variable}, "
            f"or for one launch with env={{\"{variable}\": \"...\"}}")


def inspect_binary(executable: str, env: Mapping[str, str] | None = None) -> BinaryReport:
    """Work out whether the agent can be injected into an executable, and why not if it cannot.

    A statically linked Qt is the one case no injection mechanism can rescue: the generic-plugin
    hook does not exist, and loading an agent that brings its own Qt would put two independent
    copies of Qt in one process. Saying that plainly is far more useful than reporting an
    unmatched ABI.

    Args:
        executable: Path to the application binary.
        env: The environment the application runs in, which can say where its Qt is. Defaults to
            the current one.

    Returns:
        What could be determined. Absent evidence is reported as ``"unknown"``, never guessed.
    """
    path = Path(executable)
    report = BinaryReport(path=path)
    if not path.exists():
        report.reason = "file not found"
        return report

    try:
        data = path.read_bytes()
    except OSError as exc:
        report.reason = f"could not read the file: {exc}"
        return report

    report.arch = _pe_machine(data)
    imports = _pe_imported_dlls(data) if sys.platform == "win32" else []
    if imports:
        report.toolchain = ("msvc" if any(n.lower().startswith(("msvcp1", "vcruntime"))
                                          for n in imports)
                            else "mingw" if any("libgcc" in n.lower() or "libstdc++" in n.lower()
                                                for n in imports)
                            else None)

    # A dynamically linked Qt names its Qt libraries as dependencies.
    core = None
    try:
        core = _qtcore_of(path, env)
        if core:
            report.qt_version = _version_of(core)
            report.toolchain = report.toolchain or _toolchain_of(core)
        elif sys.platform.startswith("linux") and (m := _QT_LIB_RE.search(data)):
            # ldd says nothing about a program for another processor.
            report.qt_version = f"{int(m.group(1))}.{int(m.group(2))}"
    except Exception:  # noqa: BLE001 - inspection is best effort by design
        pass
    if core or report.qt_version:
        report.linkage = "dynamic"
        report.injectable = True
        report.debug = bool(core and core.is_debug
                            and (report.toolchain or "").startswith("msvc"))
        if core and core.file is None:
            report.reason = _not_found(core)
        elif core and report.debug:
            report.reason = _DEBUG_BUILD.format(core=core.name)
        return report

    # No Qt dependency. Either Qt is compiled in, or this is not a Qt application at all.
    stamp = _qt_build_stamp(data)
    if stamp:
        report.qt_version, report.linkage, toolchain = stamp
        report.toolchain = toolchain or report.toolchain
        if report.linkage == "static":
            report.reason = (
                "Qt is linked statically into this executable, so it has no plugin loader for "
                "the agent to use, and an agent carrying its own Qt would put two copies of Qt "
                "in one process. No injection mode can work. Linking the agent into the "
                "application (docs/INJECTION.md section 4) would, but that entry point is "
                "declared and not yet implemented."
            )
        return report

    name_it = ("with the application's Qt minor version: launch(..., qt=\"6.7\"), or pytest "
               "--liberaqt-qt 6.7")
    if is_script(path):
        report.reason = ("this is a script, which does not say what Qt the application it starts "
                         f"uses. Name that application instead, or launch the script {name_it}")
    elif data[:4] == b"\x7fELF" and data[8:10] == b"AI":
        report.reason = ("this is an AppImage, which does not say what Qt the application packed "
                         "in it uses. Unpack it with --appimage-extract and name the program in "
                         f"squashfs-root/usr/bin instead, or launch the AppImage {name_it}")
    else:
        report.linkage = "none"
        report.reason = "no Qt could be found in this binary; it may not be a Qt application"
    return report


# ------------------------------------------------------------------ resolution

def search_paths() -> list[Path]:
    """Directories to search for installed agents, highest priority first.

    ``LIBERAQT_AGENT_PATH`` comes first so a locally built agent can shadow a downloaded one,
    which is what CI uses to test the agent it just built.

    Returns:
        The directories to search, which need not exist.
    """
    paths = [cache_dir() / "agents"]
    env = os.environ.get("LIBERAQT_AGENT_PATH")
    if env:
        paths = [Path(p) for p in env.split(os.pathsep) if p] + paths
    paths.append(Path(__file__).resolve().parent / "_agents")
    return paths


def build_for(tag: str, root: Path) -> AgentBuild:
    """Describe the agent a tag names, at a given install prefix.

    For checking bits that are not on the search path yet -- an install in progress has to
    validate the binary it just unpacked, not whichever build with the same tag happens to come
    first on ``LIBERAQT_AGENT_PATH``.

    Args:
        tag: A build tag such as ``"qt6.7-windows-x86_64-mingw"``.
        root: The install prefix holding ``plugins/generic/``.

    Returns:
        The build, which may or may not exist on disk.
    """
    parts = tag.split("-")
    qt = parts[0][2:] if parts[0].startswith("qt") else parts[0]
    plat = "-".join(parts[1:3]) if len(parts) >= 3 else current_platform_tag()
    compiler = "-".join(parts[3:]) or "unknown"      # LLVM's is "llvm-mingw"
    return AgentBuild(qt=qt, platform_tag=plat, compiler=compiler, root=root)


def installed() -> list[AgentBuild]:
    """Find every usable agent on the search path.

    Directories whose plugin binary is missing are skipped, so a half-finished install is invisible
    rather than a confusing failure at launch time. A tag can appear more than once when
    ``LIBERAQT_AGENT_PATH`` shadows the cache; the first occurrence is the one a launch uses, and
    ``effective()`` returns only those.

    Returns:
        The agent builds found, in search-path order. In one directory they are sorted by their
        plugin key, and those that share one come newest first: MSVC 2015 and 2019 builds load
        into the same processes, and there the first on the path is the one that runs. By name
        that was the old local 2015 build, however many releases were installed beside it.
    """
    found: list[AgentBuild] = []
    for base in search_paths():
        if not base.is_dir():
            continue
        builds = [build_for(entry.name, entry) for entry in sorted(base.iterdir())
                  if entry.is_dir() and entry.name.startswith("qt")]
        found += sorted((b for b in builds if b.exists()),
                        key=lambda b: (b.abi_key, -b.library.stat().st_mtime))
    return found


def effective() -> list[AgentBuild]:
    """One build per tag: the one a launch would actually use.

    Returns:
        The first build for each tag in search-path order, so a directory on
        ``LIBERAQT_AGENT_PATH`` wins over the cache copy it shadows.
    """
    seen: set[str] = set()
    out: list[AgentBuild] = []
    for build in installed():
        if str(build) in seen:
            continue
        seen.add(str(build))
        out.append(build)
    return out


def is_cached(build: AgentBuild) -> bool:
    """Whether a build lives in the download cache, as opposed to a directory the user manages.

    Args:
        build: An installed build.

    Returns:
        True when its prefix is directly inside ``<cache>/agents``.
    """
    try:
        return build.root.resolve().parent == (cache_dir() / "agents").resolve()
    except OSError:
        return False


def suggested_tags(qt: str | None, platform_tag: str, toolchain: str | None) -> list[str]:
    """The install tag, or tags, that would serve an application -- for advice to print.

    Advice used to say ``agents install --qt <ver>``, which builds its tag from the *host's*
    platform and a ``gcc`` default: for 32-bit MSVC Libero on 64-bit Windows that asked for
    ``qt5.15-windows-x86_64-gcc``, wrong in architecture and compiler both. Naming the whole tag
    from what the binary itself reports leaves nothing to default.

    Args:
        qt: The application's Qt minor version, or None when the binary does not say.
        platform_tag: The application's platform and architecture, e.g. ``"windows-x86"``.
        toolchain: The compiler its Qt was built with, or None when the binary does not say.

    Returns:
        One tag when the compiler is known, and on Linux, where it makes no difference. On
        Windows with no compiler, one per family, since a guess between MSVC and MinGW is wrong
        half the time and fails in silence.
    """
    minor = qt or "<minor>"
    if platform_tag.startswith("linux-"):
        compilers = ["gcc"]
    elif toolchain:
        # MSVC 2015-2022 are one binary-compatible family, which CI publishes as msvc2019.
        compilers = ["msvc2019" if toolchain.startswith("msvc") else toolchain]
    elif platform_tag.startswith("windows-"):
        compilers = ["msvc2019", "mingw"]
    else:
        compilers = ["gcc"]
    return [f"qt{minor}-{platform_tag}-{c}" for c in compilers]


def _newest_supported_for(qt: str) -> str | None:
    """The newest Qt that agents are published for and that still loads into a host of ``qt``.

    Args:
        qt: The application's Qt minor version.

    Returns:
        A member of ``SUPPORTED_QT``, or None when none of them would load.
    """
    fits = [v for v in SUPPORTED_QT if loads_into(v, qt)]
    return max(fits, key=version_key) if fits else None


def _why_not(agent_qt: str, app_qt: str) -> str:
    """Why an agent built against one Qt version does not load into another, for advice to print.

    Args:
        agent_qt: Qt minor version the agent was built against.
        app_qt: Qt minor version of the application, which ``loads_into()`` refused.

    Returns:
        A clause that starts with a capital and has no full stop.
    """
    if not _same_series(agent_qt, app_qt):
        return "Qt refuses a plugin built against another major version"
    if version_key(agent_qt) > version_key(app_qt):
        return "Qt refuses a plugin built against a newer Qt than the application's"
    change = next(c for c in PRIVATE_API_CHANGES
                  if version_key(agent_qt) < version_key(c) <= version_key(app_qt))
    return (f"Qt {change} renamed a private function the agent calls, so an agent for an older "
            f"version does not load into {change} or newer")


def _on_musl() -> bool:
    """Whether this system's C library is musl, as on Alpine Linux, and not glibc."""
    return "musl" in (sysconfig.get_config_var("SOABI") or "")


def _c_library_of(build: AgentBuild) -> str:
    """The C library a Linux agent was built for, which has to be the system's for it to load."""
    return "musl" if b"libc.musl-" in build.library.read_bytes() else "glibc"


def install_tag_for(executable: str, qt: str | None = None, compiler: str | None = None) -> str:
    """The agent tag to install for an application, read from the application itself.

    ``agents install`` used to build its tag from the *host* and two defaults, Qt 6.7 and gcc, so on
    Windows it could only fail, and for 32-bit Libero on 64-bit Windows it named the wrong
    architecture whatever flags were given. This reads the version, architecture and compiler from
    the binary -- what ``doctor`` and ``resolve()`` read -- so the tag installed is the one a launch
    will look for.

    Args:
        executable: Path to the application under test.
        qt: A Qt minor version to use instead of the detected one. An agent for it has to be one
            that loads into the application: see ``loads_into()``.
        compiler: The toolchain, for a binary that does not say. One from another family than
            the binary reports is refused, since its agent could never load.

    Returns:
        A tag such as ``"qt5.15-windows-x86-msvc2019"``.

    Raises:
        AgentMismatchError: The application cannot take an agent, no published agent fits it, or
            what it does not say has to be supplied.
    """
    report = inspect_binary(executable)
    if not report.path.exists():
        raise AgentMismatchError(f"{executable}: file not found")
    if report.linkage in ("static", "none"):
        raise AgentMismatchError(f"{executable} cannot load an agent", hint=report.reason)
    if report.debug and report.qt_version:
        raise AgentMismatchError(
            f"{executable} cannot load a published agent",
            hint=f"{report.reason[0].upper()}{report.reason[1:]}.")
    target = target_platform_tag(executable)
    if _on_musl():
        raise AgentMismatchError(
            f"no published agent can load into {executable}",
            hint="Agents are published for glibc, and the C library of this system is musl. Build "
                 "one with the system's own Qt:  liberaqt agents build --tag "
                 f"{suggested_tags(qt or report.qt_version, target, report.toolchain)[0]}")

    app_qt = report.qt_version
    if qt:
        if app_qt and not loads_into(qt, app_qt):
            raise AgentMismatchError(
                f"--qt {qt} cannot serve {executable}, which uses Qt {app_qt}",
                hint=f"{_why_not(qt, app_qt)}. No agent would load and no port file appear, with "
                     f"nothing to say why. Leave --qt out.")
        wanted = qt
    elif app_qt:
        wanted = _newest_supported_for(app_qt) or ""
        if not wanted:
            raise AgentMismatchError(
                f"no published agent can load into Qt {app_qt}",
                hint=f"Agents are published for Qt {', '.join(SUPPORTED_QT)}, and one loads only "
                     f"into the same or a newer Qt of its major release. Build one from a "
                     f"matching kit: liberaqt agents kits, then liberaqt agents build --tag <tag>.")
    else:
        because = f"{report.reason[0].upper()}{report.reason[1:]}.\n" if report.reason else ""
        raise AgentMismatchError(
            f"could not read which Qt {executable} uses",
            hint=f"{because}Name its minor version with --qt, e.g. --qt 5.15.")

    toolchain = report.toolchain
    if compiler:
        if toolchain and compiler_family(compiler, target) != compiler_family(toolchain, target):
            raise AgentMismatchError(
                f"--compiler {compiler} cannot serve {executable}, whose Qt was built with "
                f"{toolchain}",
                hint="A plugin from another compiler family will not load into it. Leave "
                     "--compiler out and the right one is used.")
        toolchain = compiler

    tags = suggested_tags(wanted, target, toolchain)
    if len(tags) > 1:
        raise AgentMismatchError(
            f"could not read which compiler built the Qt in {executable}",
            hint="Name it with --compiler msvc2019 or --compiler mingw. The two tags are "
                 + " and ".join(tags) + ".")
    return tags[0]


# ------------------------------------------------------------------ what an agent needs to load

#: What to do about a library an agent needs and an application does not bring.
MISSING_LIBRARY_ADVICE = (
    "The agent runs inside the application and uses the application's Qt, so what it needs has to "
    "be findable there. Add it from the same Qt version and compiler as the application's: on "
    "Linux with the distribution's package or a folder on LD_LIBRARY_PATH, on Windows with a "
    "folder on PATH, both of which launch() takes as env={...}."
)


def load_problems(build: AgentBuild, executable: str,
                  env: Mapping[str, str] | None = None) -> list[str]:
    """What an agent needs and an application's process would not find.

    The system refuses a plugin that needs a library, or a function of one, that is not there. Qt
    then drops the plugin in silence, and all a launch can say is that no agent reported a port.
    But the agent's file names what it needs, and where the application gets its libraries from is
    known, so the reason can be given.

    Args:
        build: The agent.
        executable: Path to the application.
        env: The environment the application runs in. Defaults to the current one.

    Returns:
        One line for each thing that is missing, for the plugin of the build that needs least.
        Empty when one of its plugins finds everything, and when there is no telling.
    """
    look = _missing_on_windows if sys.platform == "win32" else _missing_on_linux
    problems: list[str] = []
    for library in (build.library, build.widgets_library):
        if not library.is_file():
            continue
        try:
            problems = look(library, Path(executable), os.environ if env is None else env)
        except Exception:  # noqa: BLE001 - this only ever explains; it must not fail a launch
            return []
        if not problems:
            return []
    return problems


def _missing_on_windows(library: Path, executable: Path, env: Mapping[str, str]) -> list[str]:
    """The DLLs a plugin imports that a process of ``executable`` would not find.

    Args:
        library: The plugin.
        executable: The application, whose own folder Windows searches first.
        env: The environment of the process, for its ``PATH``.

    Returns:
        One line per DLL. Empty when the application's own QtCore is not found this way either,
        since its libraries then come from somewhere this cannot see.
    """
    with open(library, "rb") as handle:
        arch = _pe_machine(handle.read(0x400))
    folders, _ = _dll_folders(executable, arch, env)
    missing = [name for name in _imported_dlls(library)
               if not name.lower().startswith(("api-ms-win-", "ext-ms-"))
               and _find_dll(name, folders, arch) is None]
    if any(_QT_DLL_RE.fullmatch(name) for name in missing):
        return []
    return [f"{name} is neither beside the application nor on PATH" for name in missing]


def _missing_on_linux(library: Path, executable: Path, env: Mapping[str, str]) -> list[str]:
    """What the dynamic loader does not find for a plugin in a process of ``executable``.

    Args:
        library: The plugin.
        executable: The application, whose Qt the plugin has to use.
        env: The environment of the process, for its ``LD_LIBRARY_PATH``.

    Returns:
        One line per library or library version, or else per function, that is missing. Empty when
        the application's Qt cannot be found.
    """
    qt = qt_library_dir(str(executable), env)
    if qt is None:
        return []
    existing = env.get("LD_LIBRARY_PATH")
    path = f"{qt}{os.pathsep}{existing}" if existing else str(qt)
    done = subprocess.run(["ldd", "-r", str(library)], capture_output=True, text=True, timeout=30,
                          env={**env, "LD_LIBRARY_PATH": path, "LC_ALL": "C"})
    libraries: list[str] = []
    functions: list[str] = []
    for line in (done.stdout + done.stderr).splitlines():
        if m := re.match(r"\s*(\S+) => not found", line):
            found = f"{m.group(1)} was not found"
        elif m := re.search(r"(\S+): version [`'](\S+)' not found", line):
            found = f"{Path(m.group(1)).name} is too old: it has no {m.group(2)}"
        elif m := re.search(r"undefined symbol: ([^\s,]+)", line):
            functions.append(f"no library has the function {m.group(1)}")
            continue
        else:
            continue
        if found not in libraries:
            libraries.append(found)
    # A library that is not there leaves every function it would have brought undefined.
    return libraries or functions[:3]


def _toolchain_of(core: _QtCore) -> str | None:
    """The compiler that built a QtCore, from its build stamp.

    Args:
        core: The library.

    Returns:
        A toolchain name such as ``"gcc"`` or ``"mingw"``, or None when the stamp cannot be read.
    """
    try:
        stamp = _qt_build_stamp(core.file.read_bytes()) if core.file else None
    except OSError:
        return None
    toolchain = stamp[2] if stamp else None
    if _QT_DLL_RE.fullmatch(core.name):
        # A MinGW Qt says "by GCC" or "by Clang", and its agents are tagged with its kit's name.
        return {"gcc": "mingw", "clang": "llvm-mingw"}.get(toolchain or "", toolchain)
    return toolchain


def is_debug_agent(build: AgentBuild) -> bool:
    """Whether an agent was built against the debug build of an MSVC Qt.

    Args:
        build: The agent.

    Returns:
        True when it imports ``Qt6Cored.dll`` rather than ``Qt6Core.dll``.
    """
    return any(m.group(2) for name in _imported_dlls(build.library)
               if (m := _QT_DLL_RE.fullmatch(name)))


def resolve(executable: str, qt: str | None = None,
            env: Mapping[str, str] | None = None) -> AgentBuild:
    """Pick the agent build for this AUT, or raise with actionable instructions.

    Args:
        executable: Path to the application under test, whose Qt build decides the answer.
        qt: Force a Qt minor version instead of detecting one, for a binary detection cannot
            read.
        env: The environment the application runs in, which can say where its Qt is. Defaults to
            the current one.

    Returns:
        The matching installed agent.

    Raises:
        AgentMismatchError: Nothing installed matches, with the tag to build and how to build it.
    """
    report = inspect_binary(executable, env)
    wanted_qt = qt or report.qt_version or ""
    tag = target_platform_tag(executable)
    every = effective()
    candidates = every

    # Only an agent from the application's own compiler family can load into it. This used to
    # match on Qt version and platform alone, so with both a MinGW and an MSVC agent for Qt 5.15
    # x86 installed, Libero -- MSVC -- was handed the MinGW one, whichever sorted first. It still
    # worked, but only because that load failed and Qt fell through to the next key on the list;
    # `doctor` reported the wrong agent outright.
    toolchain = report.toolchain
    wrong_compiler: list[AgentBuild] = []
    if toolchain:
        family = compiler_family(toolchain, tag)
        wrong_compiler = [c for c in every if compiler_family(c.compiler, c.platform_tag) != family]
        candidates = [c for c in every if c not in wrong_compiler]
    # With MSVC a debug build of an application takes a debug build of the agent, and only that.
    wrong_build = [c for c in candidates if is_debug_agent(c) != report.debug]
    candidates = [c for c in candidates if c not in wrong_build]
    # A plugin made for glibc cannot be loaded beside musl, Alpine's C library, nor the other way.
    c_library = "musl" if _on_musl() else "glibc"
    other_c_library = [c for c in candidates
                       if c.platform_tag.startswith("linux-") and _c_library_of(c) != c_library]
    candidates = [c for c in candidates if c not in other_c_library]
    not_here = ", ".join(str(c) for c in other_c_library if c.platform_tag == tag)

    # A script does not say what processor the application it starts was built for, and that need
    # not be the system's: Libero is 32-bit. An agent for another one is as good an answer then,
    # since a launch offers the application every installed agent.
    script = is_script(executable)
    system = tag.split("-")[0]
    tags = [tag] + (sorted({c.platform_tag for c in candidates
                            if c.platform_tag.split("-")[0] == system} - {tag}) if script else [])

    for platform_tag in tags if wanted_qt else []:
        exact = [c for c in candidates if c.qt == wanted_qt and c.platform_tag == platform_tag]
        if exact:
            return exact[0]
        # Otherwise the newest one that can still load. That is never one built against a newer
        # Qt than the application's: Qt refuses it in silence -- the application starts, no agent
        # loads, no port file appears and nothing says why. An older one is let in, up to the
        # version that renamed a private function the agent calls.
        near = [c for c in candidates
                if c.platform_tag == platform_tag and loads_into(c.qt, wanted_qt)]
        if near:
            return max(near, key=lambda c: version_key(c.qt))  # the first of equal ones

    have = ", ".join(str(c) for c in every) or "none"
    if report.debug and report.reason:
        raise AgentMismatchError(
            f"no liberaqt agent for a debug build of Qt {wanted_qt or 'unknown'} on {tag} "
            f"(installed: {have})",
            hint=f"{report.reason[0].upper()}{report.reason[1:]}.",
            data={"detected_qt": wanted_qt or None, "platform": tag, "installed": []},
        )
    # Right in everything but the Qt version, and closest first: worth saying why it was not used.
    other_qt = sorted((c for c in candidates if wanted_qt and c.platform_tag == tag
                       and _same_series(c.qt, wanted_qt)),
                      key=lambda c: version_key(c.qt), reverse=True)
    other_compiler = [str(c) for c in wrong_compiler
                      if c.platform_tag == tag and wanted_qt and c.qt == wanted_qt]
    # Agents are published for three Qt versions, so the tag to install is seldom the
    # application's own: for Qt 6.8 it is the 6.7 one. The tag to build is.
    published = (_newest_supported_for(wanted_qt) if wanted_qt and c_library == "glibc"
                 else None)
    install = suggested_tags(published or wanted_qt, tag, toolchain)
    build = suggested_tags(wanted_qt, tag, toolchain)
    unread = "" if wanted_qt else report.reason
    if unread:
        get = unread[0].upper() + unread[1:] + "."
    elif script:
        get = ("A script does not say what the application it starts is built with. Name that "
               "application, and the agent it needs is read from it:\n"
               "  liberaqt agents install <application>")
    elif wanted_qt and published is None:
        lacking = (f"Qt {wanted_qt}" if c_library == "glibc"
                   else "musl, the C library of this system")
        get = (f"No agent is published for {lacking}. Build one from a matching local Qt "
               f"kit:  liberaqt agents build --tag {build[0] if len(build) == 1 else '<tag>'}")
    elif len(install) == 1:
        get = (f"liberaqt agents install --tag {install[0]}\n"
               "  or build it from a matching local Qt kit:  "
               f"liberaqt agents build --tag {build[0]}")
    else:
        get = ("The binary does not say which compiler built its Qt, so pick the one that did:\n"
               + "".join(f"  liberaqt agents install --tag {t}\n" for t in install)
               + "  or build one from a matching local Qt kit:  liberaqt agents build --tag <tag>")
    raise AgentMismatchError(
        f"no liberaqt agent for Qt {wanted_qt or 'unknown'} on {tag}"
        f"{f' built with {toolchain}' if toolchain and not tag.startswith('linux-') else ''} "
        f"(installed: {have})",
        hint=(
            (f"{', '.join(other_compiler)} {'is' if len(other_compiler) == 1 else 'are'} for the "
             f"right Qt but another compiler, and a plugin cannot load into an application built "
             f"with a different one. Build one with {toolchain}: liberaqt agents kits lists the "
             f"kits.\n" if other_compiler else "")
            + "".join(f"{c} cannot be used: {_why_not(c.qt, wanted_qt)}.\n" for c in other_qt)
            + "".join(f"{c} cannot be used: it is a debug build, for debug builds only.\n"
                      for c in wrong_build if c.platform_tag == tag)
            + (f"{not_here} cannot be used: made for {_c_library_of(other_c_library[0])}, and the "
               f"C library of this system is {c_library}.\n" if not_here else "")
            + get
        ),
        data={"detected_qt": wanted_qt or None, "platform": tag,
              "installed": [str(c) for c in candidates]},
    )
