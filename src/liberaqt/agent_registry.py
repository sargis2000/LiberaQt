# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""Locate the agent binary whose ABI matches the application under test.

A Qt plugin must be built against the same Qt minor version and the same compiler/stdlib as the
host process. Guessing wrong means Qt silently refuses to load the plugin, which produces a
mystifying "agent never connected" failure. So: detect first, fail loudly with a fix command.
"""

from __future__ import annotations

import json
import os
import platform
import re
import struct
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .errors import AgentMismatchError

SUPPORTED_QT = ("6.7", "6.5", "5.15")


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
    def manifest(self) -> dict:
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
        """Whether the installed binary carries its architecture's plugin key.

        A build predating those keys advertises only ``liberaqt``, and one key cannot serve two
        ABIs: Qt binds a key to a single library, so such an agent quietly locks every other
        architecture in the process tree out of loading one. Nothing reports that -- no agent, no
        port file, no error -- so it is worth detecting here rather than in the field.

        Returns:
            True if the key is present, False if it is absent or the file cannot be read.
        """
        try:
            return self.abi_key.encode() in self.library.read_bytes()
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
    return f"liberaqt_{qt.replace('.', '_')}_{bits}_{compiler_family(compiler)}"


def compiler_family(compiler: str) -> str:
    """The family a toolchain belongs to, which is what decides whether a plugin can load.

    MSVC 2015, 2019 and 2022 are one family and binary compatible; MinGW and MSVC are not, since
    they mangle C++ names differently and link different runtimes.

    Args:
        compiler: A toolchain name from a tag or a binary, e.g. ``"msvc2019"``, ``"mingw"``.

    Returns:
        ``"msvc"``, ``"gnu"`` or ``"clang"``.
    """
    return next((f for prefix, f in _COMPILER_FAMILIES if compiler.startswith(prefix)), "gnu")


def abi_key_for(platform_tag: str) -> str:
    """Deprecated: the pointer-size-only key.

    Superseded by :func:`plugin_key_for`, which also separates Qt versions and compilers. Two
    builds of the same bitness but different toolchains collided under this scheme, which stopped
    an MSVC application finding its agent once a MinGW one was installed beside it.

    Args:
        platform_tag: A tag such as ``"windows-x86_64"``.

    Returns:
        ``"liberaqt_64"`` or ``"liberaqt_32"``.
    """
    arch = platform_tag.rsplit("-", 1)[-1].lower()
    return "liberaqt_64" if arch in _ABI64_ARCHES else "liberaqt_32"


def _version_key(qt: str) -> tuple[int, ...]:
    """A Qt minor version as a sortable tuple, so 6.10 orders above 6.9 rather than below it."""
    parts = []
    for piece in qt.split("."):
        parts.append(int(piece) if piece.isdigit() else 0)
    return tuple(parts)


def _same_series(a: str, b: str) -> bool:
    """Whether two Qt versions share a major release, which is the compatibility boundary."""
    return a.split(".")[0] == b.split(".")[0]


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

_QT_LIB_RE = re.compile(r"libQt(\d)(Core)\.so\.(\d+)\.(\d+)", re.I)
_QT_DLL_RE = re.compile(r"Qt(\d)Core\.dll", re.I)


def detect_qt_version(executable: str) -> str | None:
    """Best-effort detection of the Qt version an executable links against.

    Linux: parse ``ldd`` output. Windows: scan the PE import table for ``Qt5Core.dll`` /
    ``Qt6Core.dll`` and, when found, read the version resource of the resolved DLL.
    Returns e.g. ``"6.7"`` or None if it cannot tell.
    """
    exe = Path(executable)
    if not exe.exists():
        return None
    try:
        if sys.platform.startswith("linux"):
            out = subprocess.run(["ldd", str(exe)], capture_output=True, text=True,
                                 timeout=15).stdout
            for line in out.splitlines():
                m = _QT_LIB_RE.search(line)
                if m:
                    return f"{m.group(3)}.{m.group(4)}"
                # The usual case: ldd lists the soname, which carries the *major* version only
                # ("libQt6Core.so.6 => /opt/Qt/6.7.2/gcc_64/lib/libQt6Core.so.6"), so the pattern
                # above never matched and every Linux application read as "Qt unknown". The
                # file the soname resolves to says the rest, and its build stamp always does.
                core = _linux_qtcore(line)
                if core is not None:
                    v = re.search(r"libQt\dCore\.so\.(\d+)\.(\d+)", core.name)
                    if v:
                        return f"{v.group(1)}.{v.group(2)}"
                    stamp = _qt_build_stamp(core.read_bytes())
                    if stamp:
                        return stamp[0]
            # Fall back to reading the SONAME strings directly out of the binary.
            data = exe.read_bytes()
            m = _QT_LIB_RE.search(data.decode("latin-1", "ignore"))
            if m:
                return f"{m.group(3)}.{m.group(4)}"
        elif sys.platform == "win32":
            data = exe.read_bytes().decode("latin-1", "ignore")
            m = _QT_DLL_RE.search(data)
            if m:
                # Major only from the import name; minor comes from the DLL beside the exe.
                major = m.group(1)
                for dll in exe.parent.glob(f"Qt{major}Core.dll"):
                    minor = _dll_minor_version(dll)
                    if minor is not None:
                        return f"{major}.{minor}"
                return f"{major}.?"
    except Exception:  # noqa: BLE001 - detection is best effort by design
        return None
    return None


def _linux_qtcore(ldd_line: str) -> Path | None:
    """The real file behind a QtCore line of ``ldd`` output, symlinks resolved, or None.

    Args:
        ldd_line: One line of ``ldd`` output.

    Returns:
        The resolved library path when the line names a resolved ``libQt<N>Core.so``.
    """
    m = re.search(r"libQt\dCore\.so\S*\s*=>\s*(\S+)", ldd_line)
    if not m:  # "=> not found" falls through below: "not" is not a file
        return None
    real = Path(os.path.realpath(m.group(1)))
    return real if real.is_file() else None


def _linux_toolchain(executable: str) -> str | None:
    """The compiler that built an application's QtCore on Linux, from QtCore's build stamp.

    Args:
        executable: Path to the application.

    Returns:
        A toolchain name such as ``"gcc"``, or None when the stamp cannot be read.
    """
    try:
        out = subprocess.run(["ldd", str(executable)], capture_output=True, text=True,
                             timeout=15).stdout
        for line in out.splitlines():
            core = _linux_qtcore(line)
            if core is not None:
                stamp = _qt_build_stamp(core.read_bytes())
                return stamp[2] if stamp else None
    except Exception:  # noqa: BLE001 - best effort; no toolchain means no compiler preference
        return None
    return None


def qt_library_dir(executable: str) -> Path | None:
    """The directory an executable loads its QtCore from on Linux, as the dynamic linker sees it.

    The agent links QtNetwork (and QtQuick/QtQml where the kit has them). An application that
    never loads one of those itself leaves the agent's dependency unresolvable: a ``dlopen``'d
    plugin does not inherit the executable's ``RUNPATH``, so Qt drops the plugin in silence.
    That is the normal case for a Qt from the online installer or aqt, which lives outside the
    system library path. The launcher puts this directory on ``LD_LIBRARY_PATH`` to close it.

    Args:
        executable: Path to the application.

    Returns:
        The directory holding the ``libQt<N>Core.so`` the executable resolves, or None when not
        on Linux, when ``ldd`` cannot say, or when QtCore comes from the system path anyway.
    """
    if not sys.platform.startswith("linux"):
        return None
    try:
        out = subprocess.run(["ldd", str(executable)], capture_output=True, text=True,
                             timeout=15).stdout
    except Exception:  # noqa: BLE001 - best effort; without it the launch proceeds unchanged
        return None
    for line in out.splitlines():
        m = re.search(r"libQt\dCore\.so\S*\s*=>\s*(\S+)", line)
        if m and m.group(1).startswith("/"):
            return Path(m.group(1)).parent
    return None


def _dll_minor_version(dll: Path) -> int | None:
    """Read a DLL's FileVersion minor number (Windows only). Placeholder for a PE parser."""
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
        linkage: ``"dynamic"``, ``"static"``, ``"none"`` (no Qt at all) or ``"unknown"``.
        toolchain: Compiler that built Qt, e.g. ``"msvc2019"``, when the binary says so.
        arch: Architecture of the *target*, e.g. ``"x86"``. A 32-bit application on a 64-bit host
            needs a 32-bit agent, so this must never be inferred from the host.
        injectable: Whether the generic-plugin mechanism can work at all.
        reason: Why not, when ``injectable`` is False.
    """

    path: Path
    qt_version: str | None = None
    linkage: str = "unknown"
    toolchain: str | None = None
    arch: str | None = None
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

    Deliberately not :func:`current_platform_tag`: a 32-bit application runs perfectly well on a
    64-bit host, and pointing its user at an x86_64 agent produces a plugin that silently refuses
    to load. Falls back to the host tag when the target cannot be read.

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


def _pe_imported_dlls(data: bytes) -> list[str]:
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
        names = []
        while len(names) < 512:
            name_rva = struct.unpack_from("<I", data, cursor + 12)[0]
            if name_rva == 0:
                break
            at = to_offset(name_rva)
            if at is None:
                break
            names.append(data[at:data.index(b"\0", at)].decode("latin-1"))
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


def inspect_binary(executable: str) -> BinaryReport:
    """Work out whether the agent can be injected into an executable, and why not if it cannot.

    A statically linked Qt is the one case no injection mechanism can rescue: the generic-plugin
    hook does not exist, and loading an agent that brings its own Qt would put two independent
    copies of Qt in one process. Saying that plainly is far more useful than reporting an
    unmatched ABI.

    Args:
        executable: Path to the application binary.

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
    linked_qt = detect_qt_version(str(path))
    if linked_qt:
        report.qt_version = linked_qt
        if report.toolchain is None and sys.platform.startswith("linux"):
            report.toolchain = _linux_toolchain(str(path))
        report.linkage = "dynamic"
        report.injectable = True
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
    compiler = parts[3] if len(parts) > 3 else "unknown"
    return AgentBuild(qt=qt, platform_tag=plat, compiler=compiler, root=root)


def installed() -> list[AgentBuild]:
    """Find every usable agent on the search path.

    Directories whose plugin binary is missing are skipped, so a half-finished install is
    invisible rather than a confusing failure at launch time. A tag can appear more than once
    when ``LIBERAQT_AGENT_PATH`` shadows the cache; the first occurrence is the one a launch
    uses, and :func:`effective` returns only those.

    Returns:
        The agent builds found, in search-path order.
    """
    found: list[AgentBuild] = []
    for base in search_paths():
        if not base.is_dir():
            continue
        for entry in sorted(base.iterdir()):
            if not entry.is_dir() or not entry.name.startswith("qt"):
                continue
            build = build_for(entry.name, entry)
            if build.exists():
                found.append(build)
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
        One tag when the compiler is known; on Windows with no compiler, one per family, since a
        guess between MSVC and MinGW is wrong half the time and fails in silence.
    """
    minor = qt or "<minor>"
    if toolchain:
        # MSVC 2015-2022 are one binary-compatible family, which CI publishes as msvc2019.
        compilers = ["msvc2019" if compiler_family(toolchain) == "msvc" else toolchain]
    elif platform_tag.startswith("windows-"):
        compilers = ["msvc2019", "mingw"]
    else:
        compilers = ["gcc"]
    return [f"qt{minor}-{platform_tag}-{c}" for c in compilers]


def _newest_supported_at_or_below(qt: str) -> str | None:
    """The newest Qt that agents are published for which still loads into a host of ``qt``.

    Args:
        qt: The application's Qt minor version.

    Returns:
        A member of :data:`SUPPORTED_QT`, or None when every one is newer or another major.
    """
    fits = [v for v in SUPPORTED_QT if _same_series(v, qt) and _version_key(v) <= _version_key(qt)]
    return max(fits, key=_version_key) if fits else None


def install_tag_for(executable: str, qt: str | None = None, compiler: str | None = None) -> str:
    """The agent tag to install for an application, read from the application itself.

    ``agents install`` used to build its tag from the *host* and two defaults, Qt 6.7 and gcc, so
    on Windows it could only fail, and for 32-bit Libero on 64-bit Windows it named the wrong
    architecture whatever flags were given. This reads the version, architecture and compiler
    from the binary -- what ``doctor`` and :func:`resolve` read -- so the tag installed is the one
    a launch will look for.

    Args:
        executable: Path to the application under test.
        qt: A Qt minor version to use instead of the detected one. It must be one Qt will load
            into the application: the same major release, and no newer.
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

    app_qt = report.qt_version
    if qt:
        if app_qt and not (_same_series(qt, app_qt) and _version_key(qt) <= _version_key(app_qt)):
            raise AgentMismatchError(
                f"--qt {qt} cannot serve {executable}, which uses Qt {app_qt}",
                hint="Qt refuses a plugin built against a newer Qt or another major version, and "
                     "says nothing: no agent loads and no port file appears. Leave --qt out.")
        wanted = qt
    elif app_qt:
        wanted = _newest_supported_at_or_below(app_qt)
        if wanted is None:
            raise AgentMismatchError(
                f"no published agent can load into Qt {app_qt}",
                hint=f"Agents are published for Qt {', '.join(SUPPORTED_QT)}, and one loads only "
                     f"into the same or a newer Qt of its major release. Build one from a "
                     f"matching kit: liberaqt agents kits, then liberaqt agents build --tag <tag>.")
    else:
        raise AgentMismatchError(f"could not read which Qt {executable} uses",
                                 hint="Name its minor version with --qt, e.g. --qt 5.15.")

    toolchain = report.toolchain
    if compiler:
        if toolchain and compiler_family(compiler) != compiler_family(toolchain):
            raise AgentMismatchError(
                f"--compiler {compiler} cannot serve {executable}, whose Qt was built with "
                f"{toolchain}",
                hint="A plugin from another compiler family will not load into it. Leave "
                     "--compiler out and the right one is used.")
        toolchain = compiler

    tags = suggested_tags(wanted, target_platform_tag(executable), toolchain)
    if len(tags) > 1:
        raise AgentMismatchError(
            f"could not read which compiler built the Qt in {executable}",
            hint="Name it with --compiler msvc2019 or --compiler mingw. The two tags are "
                 + " and ".join(tags) + ".")
    return tags[0]


def _binary_toolchain(executable: str) -> str | None:
    """The compiler the application's Qt was built with, or None when the binary does not say.

    Args:
        executable: Path to the application.

    Returns:
        A toolchain name such as ``"msvc"`` or ``"mingw"``, or None.
    """
    try:
        return inspect_binary(executable).toolchain
    except Exception:  # noqa: BLE001 - an unreadable binary just means no compiler preference
        return None


def resolve(executable: str, qt: str | None = None) -> AgentBuild:
    """Pick the agent build for this AUT, or raise with actionable instructions.

    Args:
        executable: Path to the application under test, whose Qt build decides the answer.
        qt: Force a Qt minor version instead of detecting one, for a binary detection cannot
            read.

    Returns:
        The matching installed agent.

    Raises:
        AgentMismatchError: Nothing installed matches, with the tag to build and how to build it.
    """
    wanted_qt = qt or detect_qt_version(executable)
    tag = target_platform_tag(executable)
    every = effective()
    candidates = every

    # Only an agent from the application's own compiler family can load into it. This used to
    # match on Qt version and platform alone, so with both a MinGW and an MSVC agent for Qt 5.15
    # x86 installed, Libero -- MSVC -- was handed the MinGW one, whichever sorted first. It still
    # worked, but only because that load failed and Qt fell through to the next key on the list;
    # `doctor` reported the wrong agent outright.
    toolchain = _binary_toolchain(executable)
    wrong_compiler: list[AgentBuild] = []
    if toolchain:
        family = compiler_family(toolchain)
        wrong_compiler = [c for c in every if compiler_family(c.compiler) != family]
        candidates = [c for c in every if compiler_family(c.compiler) == family]

    if wanted_qt:
        exact = [c for c in candidates if c.qt == wanted_qt and c.platform_tag == tag]
        if exact:
            return exact[0]
        # Fall back only *downwards*. Qt refuses a plugin built against a newer Qt than the host,
        # and refuses it in silence -- the application starts, no agent loads, no port file
        # appears and nothing says why. An older agent of the same major version is accepted,
        # because Qt keeps plugins forward compatible within a major release, so the newest
        # candidate at or below the application's version is the right one to offer.
        near = [c for c in candidates
                if c.platform_tag == tag and _same_series(c.qt, wanted_qt)
                and _version_key(c.qt) <= _version_key(wanted_qt)]
        if near:
            return max(near, key=lambda c: _version_key(c.qt))

    have = ", ".join(str(c) for c in every) or "none"
    if wanted_qt:
        too_new = [str(c) for c in candidates
                   if c.platform_tag == tag and _same_series(c.qt, wanted_qt)
                   and _version_key(c.qt) > _version_key(wanted_qt)]
    else:
        too_new = []
    other_compiler = [str(c) for c in wrong_compiler
                      if c.platform_tag == tag and (not wanted_qt or c.qt == wanted_qt)]
    tags = suggested_tags(wanted_qt, tag, toolchain)
    if len(tags) == 1:
        get = (f"liberaqt agents install --tag {tags[0]}\n"
               "  or build it from a matching local Qt kit:  "
               f"liberaqt agents build --tag {tags[0]}")
    else:
        get = ("The binary does not say which compiler built its Qt, so pick the one that did:\n"
               + "".join(f"  liberaqt agents install --tag {t}\n" for t in tags)
               + "  or build one from a matching local Qt kit:  liberaqt agents build --tag <tag>")
    raise AgentMismatchError(
        f"no liberaqt agent for Qt {wanted_qt or 'unknown'} on {tag}"
        f"{f' built with {toolchain}' if toolchain else ''} (installed: {have})",
        hint=(
            (f"{', '.join(other_compiler)} is for the right Qt but another compiler, and a plugin "
             f"cannot load into an application built with a different one. Build one with "
             f"{toolchain}: liberaqt agents kits lists the kits.\n" if other_compiler else "")
            + (f"{', '.join(too_new)} is built against a newer Qt than this application, and Qt "
               f"refuses such a plugin without a word. Build one for {wanted_qt} instead.\n"
               if too_new else "")
            + get
        ),
        data={"detected_qt": wanted_qt, "platform": tag,
              "installed": [str(c) for c in candidates]},
    )
