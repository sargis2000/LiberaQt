"""Target inspection: telling "no agent for this ABI" apart from "cannot be instrumented".

The parsers take bytes rather than paths precisely so this runs with no Qt and no real binaries.
"""

import types
from pathlib import Path

import pytest

from liberaqt.agent_registry import (
    _pe_imported_dlls,
    _pe_machine,
    _qt_build_stamp,
    current_platform_tag,
    inspect_binary,
    target_platform_tag,
)


def stamp(detail):
    """A Qt build string as it appears in a binary, NUL-terminated."""
    return b"\x00\x00Qt 6.7.2 (" + detail.encode() + b")\x00padding"


def test_static_build_string_is_recognised():
    """The exact stamp carried by Microchip's Libero installer."""
    assert _qt_build_stamp(
        stamp("x86_64-little_endian-llp64 static release build; by MSVC 2019")
    ) == ("6.7", "static", "msvc2019")


def test_shared_build_string_is_recognised():
    assert _qt_build_stamp(
        stamp("x86_64-little_endian-llp64 shared (dynamic) release build; by GCC 11.2.0")
    ) == ("6.7", "dynamic", "gcc")


def test_mingw_is_distinguished_from_plain_gcc():
    _, _, toolchain = _qt_build_stamp(stamp("shared (dynamic) release build; by MinGW 11.2.0"))
    assert toolchain == "mingw"


def test_qt5_build_string():
    assert _qt_build_stamp(stamp("x86 static build; by MSVC 2017").replace(b"6.7.2", b"5.15.2")) \
        == ("5.15", "static", "msvc2017")


def test_no_stamp_at_all():
    assert _qt_build_stamp(b"an ordinary file with no Qt in it") is None


def test_version_without_a_build_stamp_is_not_mistaken_for_one():
    """A bare version number in some unrelated string must not be read as a Qt build."""
    assert _qt_build_stamp(b"Qt 6.7.2 without the parenthesised detail") is None


def test_pe_parser_rejects_non_pe_input():
    assert _pe_imported_dlls(b"") == []
    assert _pe_imported_dlls(b"#!/bin/sh\necho hello\n") == []
    assert _pe_imported_dlls(b"MZ" + b"\x00" * 200) == []


def test_missing_file_is_reported_not_guessed():
    report = inspect_binary("no/such/binary.exe")
    assert not report.injectable
    assert report.reason == "file not found"
    assert report.qt_version is None


def test_a_non_qt_file_is_reported_as_such(tmp_path):
    target = tmp_path / "plain.exe"
    target.write_bytes(b"MZ" + b"\x00" * 4096)
    report = inspect_binary(str(target))
    assert not report.injectable
    assert report.linkage == "none"
    assert "may not be a Qt application" in report.reason


def test_a_static_qt_binary_is_never_injectable(tmp_path):
    """The whole point: this must not be reported as a mere ABI mismatch."""
    target = tmp_path / "installer.exe"
    target.write_bytes(b"MZ" + b"\x00" * 512 +
                       stamp("x86_64-little_endian-llp64 static release build; by MSVC 2019"))
    report = inspect_binary(str(target))
    assert report.linkage == "static"
    assert report.qt_version == "6.7"
    assert report.toolchain == "msvc2019"
    assert not report.injectable
    assert "statically" in report.reason


def pe_header(machine):
    """Minimal PE far enough for the machine field to be readable."""
    data = bytearray(b"MZ" + b"\x00" * 0x3E)
    data[0x3C:0x40] = (0x40).to_bytes(4, "little")
    data += b"PE\x00\x00" + machine.to_bytes(2, "little") + b"\x00" * 64
    return bytes(data)


def test_machine_field_distinguishes_32_and_64_bit():
    assert _pe_machine(pe_header(0x14C)) == "x86"
    assert _pe_machine(pe_header(0x8664)) == "x86_64"
    assert _pe_machine(pe_header(0xAA64)) == "aarch64"


def test_machine_field_of_a_non_pe():
    assert _pe_machine(b"not a binary") is None


def test_target_tag_follows_the_binary_not_the_host(tmp_path):
    """A 32-bit AUT on a 64-bit host needs a 32-bit agent -- Libero is exactly this case."""
    target = tmp_path / "libero.exe"
    target.write_bytes(pe_header(0x14C))
    assert target_platform_tag(str(target)).endswith("-x86")


def test_target_tag_falls_back_to_the_host_when_unreadable():
    assert target_platform_tag("no/such/file.exe") == current_platform_tag()


def test_arch_is_reported_for_a_32_bit_target(tmp_path):
    target = tmp_path / "app.exe"
    target.write_bytes(pe_header(0x14C) + b"\x00" * 512 +
                       stamp("i386-little_endian-ilp32 shared (dynamic) release build; "
                             "by MSVC 2019"))
    assert inspect_binary(str(target)).arch == "x86"


# ------------------------------------------------------------------ Linux: the soname has no minor


def _linux_app(tmp_path, monkeypatch, core_name, core_bytes=b"\x7fELF"):
    """An application whose ldd output names QtCore the way every real Linux Qt does.

    ldd prints the *soname* path, ``.../libQt6Core.so.6``, a symlink to the real file
    (``libQt6Core.so.6.7.2``). Symlinks need privileges on Windows, so realpath is mapped.
    """
    from liberaqt import agent_registry

    lib = tmp_path / "Qt" / "lib"
    lib.mkdir(parents=True)
    real = lib / core_name
    real.write_bytes(core_bytes)
    soname = lib / "libQt6Core.so.6"
    exe = tmp_path / "Qt" / "bin" / "assistant"
    exe.parent.mkdir()
    exe.write_bytes(b"\x7fELF")
    ldd = (f"\tlibQt6Widgets.so.6 => {lib}/libQt6Widgets.so.6 (0x00007f0a1c000000)\n"
           f"\tlibQt6Core.so.6 => {soname} (0x00007f0a1b800000)\n")
    monkeypatch.setattr(agent_registry.sys, "platform", "linux")
    monkeypatch.setattr(agent_registry.subprocess, "run",
                        lambda *a, **k: types.SimpleNamespace(stdout=ldd))
    real_realpath = agent_registry.os.path.realpath
    monkeypatch.setattr(agent_registry.os.path, "realpath",
                        lambda p: str(real) if str(p) == str(soname) else real_realpath(p))
    return agent_registry, str(exe)


def test_a_linux_soname_without_the_minor_still_yields_the_version(tmp_path, monkeypatch):
    """The version comes from the file the soname resolves to, not the soname.

    ldd prints ``libQt6Core.so.6`` -- major only -- so every Linux application read as
    "Qt unknown" and was refused, Qt's own Assistant included (CI's first Linux smoke run).
    The file it resolves to, ``libQt6Core.so.6.7.2``, carries the rest.
    """
    registry, exe = _linux_app(tmp_path, monkeypatch, "libQt6Core.so.6.7.2")
    assert registry.detect_qt_version(exe) == "6.7"


_STAMP = (b"\x00Qt 6.5.3 (x86_64-little_endian-lp64 shared (dynamic) release build; "
          b"by GCC 10.3.1 20210422 (Red Hat 10.3.1-1))\x00")


def test_with_no_version_in_any_file_name_the_build_stamp_decides(tmp_path, monkeypatch):
    registry, exe = _linux_app(tmp_path, monkeypatch, "libQt6Core.so.6", _STAMP)
    assert registry.detect_qt_version(exe) == "6.5"


def test_a_linux_application_reports_its_compiler_from_qtcore(tmp_path, monkeypatch):
    """Without it resolve() had no compiler to match on Linux at all."""
    registry, exe = _linux_app(tmp_path, monkeypatch, "libQt6Core.so.6", _STAMP)
    report = registry.inspect_binary(exe)
    assert (report.qt_version, report.linkage, report.toolchain) == ("6.5", "dynamic", "gcc")


# ------------------------------------------------------------------ where a Windows program's Qt is

RELEASE = (b"\x00Qt 6.7.3 (x86_64-little_endian-llp64 shared (dynamic) release build; "
           b"by MSVC 2019)\x00")
BY_GCC = RELEASE.replace(b"MSVC 2019", b"GCC 11.2.0")
BY_CLANG = RELEASE.replace(b"MSVC 2019", b"Clang 17.0.3")


@pytest.fixture
def program(tmp_path, monkeypatch):
    """A folder with a program in it, another one that is on ``PATH``, and what each file imports.

    Every file is an x86_64 one, and the import tables are given. ``make`` takes what lies in the
    two folders as ``{file: what it imports}`` and returns the program and its environment.
    """
    from liberaqt import agent_registry

    imports = {}
    app, on_path, system = tmp_path / "app", tmp_path / "Qt" / "bin", tmp_path / "Win" / "System32"
    for folder in (app, on_path, system):
        folder.mkdir(parents=True)
    monkeypatch.setattr(agent_registry.sys, "platform", "win32")
    monkeypatch.setattr(agent_registry, "_pe_machine", lambda data: "x86_64")
    monkeypatch.setattr(agent_registry, "_imported_dlls",
                        lambda file: imports.get(Path(file).name, []))

    def make(beside, elsewhere=(), stamp=RELEASE, in_windows=("KERNEL32.dll",)):
        for folder, files in ((app, beside), (on_path, elsewhere), (system, in_windows)):
            for name in files:
                (folder / name).write_bytes(stamp if "Core" in name else b"MZ")
                if isinstance(files, dict):
                    imports[name] = files[name]
        return str(app / "app.exe"), {"SystemRoot": str(tmp_path / "Win"), "Path": str(on_path)}

    return make


def test_a_program_that_was_just_built_finds_its_qt_on_path(program):
    """It was refused as using Qt "6.?", with the advice to build an agent for that."""
    exe, env = program({"app.exe": ["Qt6Widgets.dll", "Qt6Core.dll", "VCRUNTIME140.dll"]},
                       {"Qt6Core.dll": []})
    report = inspect_binary(exe, env)
    assert (report.qt_version, report.linkage, report.toolchain) == ("6.7", "dynamic", "msvc2019")
    assert report.injectable and not report.debug and not report.reason


def test_a_program_whose_code_is_in_a_library_is_a_qt_application_too(program):
    """Large applications are built like that. It "may not be a Qt application", it said."""
    exe, env = program({"app.exe": ["core.dll", "VCRUNTIME140.dll"], "core.dll": ["more.dll"],
                        "more.dll": ["Qt6Core.dll"], "Qt6Core.dll": []})
    assert inspect_binary(exe, env).qt_version == "6.7"


def test_what_windows_itself_uses_is_not_followed(program):
    """Nor could it lead to a Qt that the program loads: its own folder and PATH can."""
    exe, env = program({"app.exe": ["shell.dll"]}, {"Qt6Core.dll": []},
                       in_windows={"shell.dll": ["Qt6Core.dll"]})
    assert inspect_binary(exe, env).linkage == "none"


def test_a_qt_that_is_loaded_by_name_still_counts(program):
    """A delay-loaded library is in another table than the imported ones."""
    exe, env = program({"app.exe": []}, {"Qt6Core.dll": []})
    Path(exe).write_bytes(b"MZ ... Qt6Core.dll ...")
    assert inspect_binary(exe, env).qt_version == "6.7"


@pytest.mark.parametrize("stamp, kit", [(BY_GCC, "mingw"), (BY_CLANG, "llvm-mingw")],
                         ids=["gcc", "clang"])
def test_a_mingw_qt_is_called_what_its_agents_are(program, stamp, kit):
    """It says it was built "by GCC" or "by Clang", and the tag of its kit says neither.

    An application of the LLVM kit was told to run
    ``liberaqt agents build --tag qt6.7-windows-x86_64-clang``, for which there is no kit.
    """
    exe, env = program({"app.exe": ["Qt6Core.dll"], "Qt6Core.dll": []}, stamp=stamp)
    assert inspect_binary(exe, env).toolchain == kit


def test_a_qt_that_is_nowhere_is_said_to_be(program, monkeypatch):
    """The program could not start either, and which variable to set is all there is to say."""
    from liberaqt import agent_registry

    monkeypatch.setattr(agent_registry, "installed", lambda: [])
    exe, env = program({"app.exe": ["Qt6Core.dll", "VCRUNTIME140.dll"]})
    report = inspect_binary(exe, env)
    assert report.linkage == "dynamic" and report.qt_version is None
    assert "Qt6Core.dll, which is neither beside it nor on PATH" in report.reason
    with pytest.raises(agent_registry.AgentMismatchError, match="neither beside it nor on PATH"):
        agent_registry.resolve(exe, env=env)


@pytest.fixture
def agents(tmp_path, monkeypatch):
    """Two agents for one Qt and compiler, a release and a debug build."""
    from liberaqt import agent_registry

    builds = {}
    for name in ("release", "debug"):
        build = agent_registry.build_for("qt6.7-windows-x86_64-msvc2019", tmp_path / name)
        build.library.parent.mkdir(parents=True)
        build.library.write_bytes(b"MZ")
        builds[name] = build
    looked = agent_registry._imported_dlls
    monkeypatch.setattr(agent_registry, "_imported_dlls", lambda file: (
        ["Qt6Cored.dll"] if file == builds["debug"].library
        else ["Qt6Core.dll"] if file == builds["release"].library else looked(file)))
    monkeypatch.setattr(agent_registry, "target_platform_tag", lambda exe: "windows-x86_64")
    return builds


@pytest.mark.parametrize("name, core", [("debug", "Qt6Cored.dll"), ("release", "Qt6Core.dll")])
def test_a_debug_build_and_a_release_build_each_take_their_own_agent(program, agents, monkeypatch,
                                                                     name, core):
    """Qt built with MSVC refuses the other one: "Cannot mix debug and release libraries".

    A debug build said nothing of the kind. It "may not be a Qt application", and with the version
    named by hand the launch ended as "did not report a port".
    """
    from liberaqt import agent_registry

    exe, env = program({"app.exe": [core, "VCRUNTIME140D.dll"], core: []})
    monkeypatch.setattr(agent_registry, "effective", lambda: list(agents.values()))
    assert agent_registry.resolve(exe, env=env) is agents[name]

    other = agents["debug" if name == "release" else "release"]
    monkeypatch.setattr(agent_registry, "effective", lambda: [other])
    with pytest.raises(agent_registry.AgentMismatchError) as excinfo:
        agent_registry.resolve(exe, env=env)
    assert "debug build" in str(excinfo.value)
    assert ("Drive a release build of it" in str(excinfo.value)) is (name == "debug")


def test_no_published_agent_is_installed_for_a_debug_build(program, monkeypatch):
    """It would only fail later, and with no reason given."""
    from liberaqt import agent_registry

    exe, env = program({"app.exe": ["Qt6Cored.dll", "VCRUNTIME140D.dll"], "Qt6Cored.dll": []})
    monkeypatch.setenv("PATH", env["Path"])
    with pytest.raises(agent_registry.AgentMismatchError, match="It is a debug build"):
        agent_registry.install_tag_for(exe)


# ------------------------------------------------------------------ the application's environment


def test_an_applications_qt_is_looked_for_in_its_own_environment(tmp_path, monkeypatch):
    """``launch(env={"LD_LIBRARY_PATH": ...})`` started applications whose Qt it could not see."""
    registry, exe = _linux_app(tmp_path, monkeypatch, "libQt6Core.so.6", _STAMP)
    found = registry.subprocess.run().stdout

    def ldd(command, **kwargs):
        theirs = kwargs["env"].get("LD_LIBRARY_PATH") == "/opt/theirs"
        return types.SimpleNamespace(stdout=found if theirs else "\tlibQt6Core.so.6 => not found\n")

    monkeypatch.setattr(registry.subprocess, "run", ldd)
    monkeypatch.delenv("LD_LIBRARY_PATH", raising=False)
    assert registry.detect_qt_version(exe, {"LD_LIBRARY_PATH": "/opt/theirs"}) == "6.5"
    assert registry.qt_library_dir(exe, {"LD_LIBRARY_PATH": "/opt/theirs"}) is not None

    report = registry.inspect_binary(exe)
    assert report.linkage == "dynamic", "it was said that it may not be a Qt application"
    assert "libQt6Core.so.6, which is not where the system looks" in report.reason
    assert "LD_LIBRARY_PATH" in report.reason
