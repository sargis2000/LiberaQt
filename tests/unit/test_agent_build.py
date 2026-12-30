"""Discovering Qt kits and planning an agent build.

All of it against a fabricated Qt tree, so it needs no Qt, no compiler and no network. The parts
worth pinning are the ones that fail *silently* when wrong: a kit read as the wrong architecture
installs an agent under a tag that lies about it, and a MinGW chosen by version-as-text links an
agent against a different standard library than the Qt it must load beside.
"""

import subprocess
import tempfile
from pathlib import Path

import pytest

from liberaqt import agent_build, agent_registry, cli
from liberaqt.agent_build import (
    AgentBuildError,
    BuildPlan,
    QtKit,
    discover_kits,
    find_kit,
    find_mingw,
    parse_kit_dir,
    plan_build,
    qt_minor,
    run_plan,
)


def _make_kit(root: Path, version: str, kit: str) -> Path:
    path = root / version / kit
    (path / "lib" / "cmake").mkdir(parents=True)
    (path / "bin").mkdir(parents=True, exist_ok=True)
    return path


def _make_mingw(tools: Path, name: str) -> Path:
    path = tools / name / "bin"
    path.mkdir(parents=True)
    (path / "g++.exe").write_text("")
    return path


# ------------------------------------------------------------------ reading a kit name


@pytest.mark.parametrize("name, expected", [
    ("msvc2019", ("msvc2019", "x86")),          # Qt names 32-bit without a suffix
    ("msvc2019_64", ("msvc2019", "x86_64")),
    ("msvc2022_64", ("msvc2022", "x86_64")),
    ("msvc2019_arm64", ("msvc2019", "aarch64")),
    ("mingw_64", ("mingw", "x86_64")),
    ("mingw81_64", ("mingw", "x86_64")),
    ("mingw81_32", ("mingw", "x86")),
    ("llvm-mingw_64", ("llvm-mingw", "x86_64")),
    ("gcc_64", ("gcc", "x86_64")),
    ("gcc_arm64", ("gcc", "aarch64")),
])
def test_desktop_kits_are_recognised(name, expected):
    assert parse_kit_dir(name) == expected


def test_the_unsuffixed_msvc_kit_is_32_bit():
    """The single most common way to install an agent under a tag that lies about it."""
    assert parse_kit_dir("msvc2019")[1] == "x86"
    assert parse_kit_dir("msvc2019_64")[1] == "x86_64"


@pytest.mark.parametrize("name", [
    "android_arm64_v8a", "wasm_multithread", "winrt_x64_msvc2019", "Src", "sha1s.txt",
])
def test_non_desktop_kits_are_skipped(name):
    assert parse_kit_dir(name) is None


@pytest.mark.parametrize("version, expected", [
    ("6.7.3", "6.7"), ("5.15.0", "5.15"), ("6.5.9", "6.5"), ("6.7", "6.7"),
])
def test_the_patch_level_is_dropped(version, expected):
    """A plugin matches the Qt *minor* version, so 6.7.3 and 6.7.1 share one agent."""
    assert qt_minor(version) == expected


# ------------------------------------------------------------------ discovery


@pytest.fixture
def qt_root(tmp_path):
    root = tmp_path / "Qt"
    _make_kit(root, "6.7.3", "mingw_64")
    _make_kit(root, "6.7.3", "msvc2019_64")
    _make_kit(root, "6.7.3", "android_arm64_v8a")
    _make_kit(root, "5.15.0", "msvc2019")
    (root / "5.15.0" / "half_removed").mkdir(parents=True)     # no lib/cmake
    return root


def test_every_desktop_kit_is_found(qt_root):
    tags = {k.tag for k in discover_kits([qt_root])}
    assert "qt6.7-windows-x86_64-mingw" in tags or "qt6.7-linux-x86_64-mingw" in tags
    assert len(tags) == 3, tags


def test_kits_are_listed_in_the_order_of_their_versions(tmp_path):
    """As text, 6.10 comes before 6.5."""
    for version in ("6.10.1", "6.5.3", "6.9.0"):
        _make_kit(tmp_path, version, "gcc_64")
    assert [k.qt for k in discover_kits([tmp_path])] == ["6.5", "6.9", "6.10"]


def test_a_kit_without_cmake_files_is_ignored(qt_root):
    """A half-removed kit would otherwise become a build that cannot configure."""
    assert all("half_removed" not in str(k.prefix) for k in discover_kits([qt_root]))


def test_a_missing_root_is_not_an_error(tmp_path):
    assert discover_kits([tmp_path / "nowhere"]) == []


def test_find_kit_narrows_to_one(qt_root):
    kit = find_kit(qt="5.15", roots=[qt_root])
    assert kit.qt == "5.15"
    assert kit.arch == "x86"


def test_find_kit_refuses_an_ambiguous_request(qt_root):
    with pytest.raises(AgentBuildError, match="kits match"):
        find_kit(qt="6.7", roots=[qt_root])


def test_find_kit_lists_what_exists_when_nothing_matches(qt_root):
    with pytest.raises(AgentBuildError) as excinfo:
        find_kit(qt="6.5", roots=[qt_root])
    assert "6.7" in str(excinfo.value), "the error must show what is actually installed"


def test_an_agent_for_arm_carries_the_tag_a_launch_looks_for(tmp_path, monkeypatch):
    """It was named after the kit, linux-arm64, and a launch on ARM looks for linux-aarch64."""
    monkeypatch.setattr(agent_build.sys, "platform", "linux")
    monkeypatch.setattr(agent_registry.platform, "machine", lambda: "aarch64")
    _make_kit(tmp_path, "6.7.3", "gcc_arm64")
    (kit,) = discover_kits([tmp_path])
    assert kit.platform_tag == agent_registry.current_platform_tag()


# ------------------------------------------------------------------ a distribution's own Qt


@pytest.fixture
def distribution(tmp_path, monkeypatch):
    """The library folder of an Ubuntu 24.04 with both its Qt versions, on x86_64."""
    monkeypatch.setattr(agent_build.sys, "platform", "linux")
    monkeypatch.setattr(agent_registry.platform, "machine", lambda: "x86_64")
    for name in ("libQt5Core.so.5", "libQt5Core.so.5.15", "libQt5Core.so.5.15.13",
                 "libQt6Core.so.6", "libQt6Core.so.6.4.2"):
        (tmp_path / name).write_text("")
    (tmp_path / "cmake" / "Qt5").mkdir(parents=True)
    (tmp_path / "cmake" / "Qt6").mkdir()
    monkeypatch.setattr(agent_build, "DEFAULT_QT_ROOTS", ())
    monkeypatch.setattr(agent_build, "SYSTEM_LIBRARY_DIRS", (tmp_path / "missing", tmp_path))
    return tmp_path


def test_the_qt_of_the_distribution_is_a_kit(distribution):
    """No agent is published for its Qt 6.4, and `agents build`, advised instead, found no kit."""
    assert [k.tag for k in discover_kits()] == ["qt5.15-linux-x86_64-gcc", "qt6.4-linux-x86_64-gcc"]


def test_qt_s_own_kit_is_built_with_before_the_distribution_s(distribution, monkeypatch):
    """One tag for two kits would leave `agents build --tag` nothing to choose by."""
    kit = _make_kit(distribution / "Qt", "5.15.2", "gcc_64")
    monkeypatch.setattr(agent_build, "DEFAULT_QT_ROOTS", (distribution / "Qt",))
    assert find_kit(tag="qt5.15-linux-x86_64-gcc").prefix == kit
    assert find_kit(tag="qt6.4-linux-x86_64-gcc").prefix == Path("/usr")


def test_a_distribution_s_qt_without_its_development_files_is_no_kit(distribution):
    (distribution / "cmake" / "Qt6").rmdir()
    assert [k.qt for k in discover_kits()] == ["5.15"]


def test_only_linux_is_searched_for_a_distribution_s_qt(distribution, monkeypatch):
    monkeypatch.setattr(agent_build.sys, "platform", "win32")
    assert discover_kits() == []


def test_a_build_with_the_distribution_s_qt_says_which(distribution, tmp_path):
    """Both versions are under /usr, where CMake took Qt 5 for a build named qt6.4."""
    (tmp_path / "CMakeLists.txt").write_text("project(x)")
    plan = plan_build(find_kit(tag="qt6.4-linux-x86_64-gcc"), tmp_path)
    assert f"-DQT_DIR={(distribution / 'cmake' / 'Qt6').as_posix()}" in plan.steps[0]


def test_a_missing_kit_says_what_makes_the_distribution_s_qt_one(distribution):
    (distribution / "cmake" / "Qt6").rmdir()
    with pytest.raises(AgentBuildError) as excinfo:
        find_kit(tag="qt6.4-linux-x86_64-gcc")
    assert "qt6-base-private-dev" in excinfo.value.hint


# ------------------------------------------------------------------ choosing a MinGW


def test_the_newest_mingw_is_chosen_numerically(tmp_path):
    """Sorting these as text picks 8.1 over 11.2, because '8' > '1'.

    That mismatch is not a build error: it links the agent against a different libstdc++ than the
    Qt it has to load beside.
    """
    tools = tmp_path / "Tools"
    _make_mingw(tools, "mingw810_64")
    _make_mingw(tools, "mingw1120_64")
    kit = QtKit(prefix=tmp_path / "6.7.3" / "mingw_64", qt="6.7",
                platform_tag="windows-x86_64", compiler="mingw")
    assert find_mingw(kit, tools_root=tools).parent.name == "mingw1120_64"


def test_a_versioned_kit_takes_its_own_toolchain(tmp_path):
    """Qt 5.15's mingw81 kit was built with MinGW 8.1 and must not be built with 11.2."""
    tools = tmp_path / "Tools"
    _make_mingw(tools, "mingw810_64")
    _make_mingw(tools, "mingw1120_64")
    kit = QtKit(prefix=tmp_path / "5.15.0" / "mingw81_64", qt="5.15",
                platform_tag="windows-x86_64", compiler="mingw")
    assert find_mingw(kit, tools_root=tools).parent.name == "mingw810_64"


def test_a_versioned_kit_with_no_matching_toolchain_is_refused(tmp_path):
    """Refusing beats silently substituting an incompatible compiler."""
    tools = tmp_path / "Tools"
    _make_mingw(tools, "mingw1120_64")
    kit = QtKit(prefix=tmp_path / "5.15.0" / "mingw81_64", qt="5.15",
                platform_tag="windows-x86_64", compiler="mingw")
    assert find_mingw(kit, tools_root=tools) is None


def test_bitness_is_respected(tmp_path):
    tools = tmp_path / "Tools"
    _make_mingw(tools, "mingw810_64")
    _make_mingw(tools, "mingw810_32")
    kit = QtKit(prefix=tmp_path / "5.15.0" / "mingw81_32", qt="5.15",
                platform_tag="windows-x86", compiler="mingw")
    assert find_mingw(kit, tools_root=tools).parent.name == "mingw810_32"


def test_llvm_s_mingw_builds_its_own_kit_and_no_other(tmp_path):
    """Its kit was built with GCC's, which failed to link: another compiler, another library."""
    tools = tmp_path / "Tools"
    _make_mingw(tools, "llvm-mingw1706_64")
    llvm = QtKit(prefix=tmp_path / "6.7.3" / "llvm-mingw_64", qt="6.7",
                 platform_tag="windows-x86_64", compiler="llvm-mingw")
    gcc = QtKit(prefix=tmp_path / "6.7.3" / "mingw_64", qt="6.7",
                platform_tag="windows-x86_64", compiler="mingw")
    assert find_mingw(gcc, tools_root=tools) is None

    _make_mingw(tools, "mingw1120_64")
    assert find_mingw(llvm, tools_root=tools).parent.name == "llvm-mingw1706_64"
    assert find_mingw(gcc, tools_root=tools).parent.name == "mingw1120_64"


# ------------------------------------------------------------------ the plan


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "agent"
    path.mkdir()
    (path / "CMakeLists.txt").write_text("")
    return path


def test_each_abi_gets_its_own_build_directory(source, tmp_path, monkeypatch):
    """Two configurations cannot share one build directory."""
    monkeypatch.setattr(agent_registry, "cache_dir", lambda: tmp_path / "cache")
    tools = tmp_path / "Tools"
    _make_mingw(tools, "mingw1120_64")
    kit = QtKit(prefix=tmp_path / "6.7.3" / "mingw_64", qt="6.7",
                platform_tag="windows-x86_64", compiler="mingw")
    monkeypatch.setattr("liberaqt.agent_build.find_mingw", lambda k, tools_root=None: tools /
                        "mingw1120_64" / "bin")

    plan = plan_build(kit, source)
    assert kit.tag in str(plan.build_dir)


def test_the_install_prefix_is_the_tag_the_kit_describes(source, tmp_path, monkeypatch):
    """Derived, never taken on trust: a mismatched tag is invisible after the fact."""
    monkeypatch.setattr(agent_registry, "cache_dir", lambda: tmp_path / "cache")
    tools = tmp_path / "Tools"
    _make_mingw(tools, "mingw1120_64")
    monkeypatch.setattr("liberaqt.agent_build.find_mingw", lambda k, tools_root=None: tools /
                        "mingw1120_64" / "bin")
    kit = QtKit(prefix=tmp_path / "6.7.3" / "mingw_64", qt="6.7",
                platform_tag="windows-x86_64", compiler="mingw")

    plan = plan_build(kit, source)
    assert plan.prefix == tmp_path / "cache" / "agents" / "qt6.7-windows-x86_64-mingw"


def test_ninja_is_always_the_generator(source, tmp_path, monkeypatch):
    """The MinGW Makefiles generator chokes on drive-letter colons."""
    monkeypatch.setattr(agent_registry, "cache_dir", lambda: tmp_path / "cache")
    tools = tmp_path / "Tools"
    _make_mingw(tools, "mingw1120_64")
    monkeypatch.setattr("liberaqt.agent_build.find_mingw", lambda k, tools_root=None: tools /
                        "mingw1120_64" / "bin")
    kit = QtKit(prefix=tmp_path / "6.7.3" / "mingw_64", qt="6.7",
                platform_tag="windows-x86_64", compiler="mingw")

    flat = " ".join(" ".join(step) for step in plan_build(kit, source).steps)
    assert "-G Ninja" in flat


def test_an_msvc_build_runs_everything_inside_one_vcvars_shell(source, tmp_path, monkeypatch):
    """Every step has to happen inside one shell.

    ``vcvarsall`` sets the environment for the shell it runs in, so splitting the steps loses it,
    and it cannot be invoked from PowerShell at all.
    """
    monkeypatch.setattr(agent_registry, "cache_dir", lambda: tmp_path / "cache")
    vcvars = tmp_path / "vcvarsall.bat"
    vcvars.write_text("")
    monkeypatch.setattr("liberaqt.agent_build.find_vcvarsall", lambda: vcvars)
    kit = QtKit(prefix=tmp_path / "5.15.0" / "msvc2019", qt="5.15",
                platform_tag="windows-x86", compiler="msvc2019")

    plan = plan_build(kit, source)
    assert plan.steps == [], "an MSVC build runs from a script, not an argument list"
    assert plan.script is not None
    assert "vcvarsall" in plan.script
    assert " x86 " in plan.script, "32-bit kits must ask vcvarsall for x86"
    assert plan.script.count("cmake") == 3, "configure, build and install in the one shell"
    assert plan.script.count("exit /b 1") == 4, "every step must stop the script when it fails"


def test_a_64_bit_msvc_kit_asks_vcvars_for_x64(source, tmp_path, monkeypatch):
    monkeypatch.setattr(agent_registry, "cache_dir", lambda: tmp_path / "cache")
    vcvars = tmp_path / "vcvarsall.bat"
    vcvars.write_text("")
    monkeypatch.setattr("liberaqt.agent_build.find_vcvarsall", lambda: vcvars)
    kit = QtKit(prefix=tmp_path / "5.15.0" / "msvc2019_64", qt="5.15",
                platform_tag="windows-x86_64", compiler="msvc2019")

    assert " x64 " in plan_build(kit, source).script


def test_the_batch_script_quotes_the_vcvarsall_path_plainly(source, tmp_path, monkeypatch):
    r"""The path must be quoted plainly, not escaped.

    Quoting through an argument list does not survive: cmd re-parses it and the quotes come back
    escaped as ``\"``, which it then cannot find. A file avoids that second parse entirely.
    """
    monkeypatch.setattr(agent_registry, "cache_dir", lambda: tmp_path / "cache")
    vcvars = tmp_path / "Program Files" / "vcvarsall.bat"
    vcvars.parent.mkdir(parents=True)
    vcvars.write_text("")
    monkeypatch.setattr("liberaqt.agent_build.find_vcvarsall", lambda: vcvars)
    kit = QtKit(prefix=tmp_path / "5.15.0" / "msvc2019", qt="5.15",
                platform_tag="windows-x86", compiler="msvc2019")

    script = plan_build(kit, source).script
    assert f'call "{vcvars}"' in script
    assert '\\"' not in script, "an escaped quote means the path will not be found"


def test_msvc_without_visual_studio_says_so(source, tmp_path, monkeypatch):
    monkeypatch.setattr(agent_registry, "cache_dir", lambda: tmp_path / "cache")
    monkeypatch.setattr("liberaqt.agent_build.find_vcvarsall", lambda: None)
    kit = QtKit(prefix=tmp_path / "5.15.0" / "msvc2019", qt="5.15",
                platform_tag="windows-x86", compiler="msvc2019")

    with pytest.raises(AgentBuildError, match="Visual Studio"):
        plan_build(kit, source)


# ------------------------------------------------------------------ running a plan
#
# What a build installed has to be checked where it was installed. It used to be looked up by its
# tag on the search path instead, which finds whichever copy comes first: with --prefix that was
# the cache's older build, reported as the one just installed ("installed -> <the cache>"), and a
# build into the cache was checked through the LIBERAQT_AGENT_PATH copy that shadows it.

MINGW = QtKit(prefix=Path("C:/Qt/6.7.3/mingw_64"), qt="6.7", platform_tag="windows-x86_64",
              compiler="mingw")


def _install_agent(prefix: Path, key: bool = True) -> Path:
    """Put an agent binary for MINGW's tag at ``prefix``, with or without its plugin key."""
    build = agent_registry.build_for(MINGW.tag, prefix)
    build.library.parent.mkdir(parents=True, exist_ok=True)
    build.library.write_bytes(b"\0" + (build.abi_key.encode() if key else b"liberaqt") + b"\0")
    return prefix


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A cache holding a good build of MINGW's tag, cmake on PATH, nothing shadowing the cache."""
    monkeypatch.setattr(agent_registry, "cache_dir", lambda: tmp_path / "cache")
    monkeypatch.delenv("LIBERAQT_AGENT_PATH", raising=False)
    monkeypatch.setattr(agent_build.shutil, "which", lambda name: f"C:/tools/{name}.exe")
    mkdtemp = tempfile.mkdtemp
    monkeypatch.setattr(agent_build.tempfile, "mkdtemp",
                        lambda prefix="": mkdtemp(prefix=prefix, dir=tmp_path))
    _install_agent(tmp_path / "cache" / "agents" / MINGW.tag)
    return tmp_path


def _plan(prefix: Path, script: bool) -> BuildPlan:
    """A plan for MINGW, run as an argument list or, as for MSVC, from a batch script."""
    install = ["cmake", "--install", "build", "--prefix", str(prefix)]
    if script:
        text = f"@echo off\r\n{subprocess.list2cmdline(install)} || exit /b 1\r\n"
        return BuildPlan(kit=MINGW, build_dir=Path("build"), prefix=prefix, steps=[], env={},
                         script=text)
    return BuildPlan(kit=MINGW, build_dir=Path("build"), prefix=prefix, steps=[install], env={})


def _cmake_installs(monkeypatch, prefix: Path | None, key: bool = True) -> None:
    """Every command succeeds, and installs an agent at ``prefix`` (or nowhere, for None)."""

    def run(command, env=None, check=False):
        if prefix is not None:
            _install_agent(prefix, key=key)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(agent_build.subprocess, "run", run)


@pytest.mark.parametrize("script", [False, True], ids=["steps", "script"])
def test_the_build_is_checked_where_it_was_installed(machine, monkeypatch, script):
    """A binary without its plugin key at --prefix passed, because the cache's copy was checked."""
    prefix = machine / "elsewhere" / MINGW.tag
    _cmake_installs(monkeypatch, prefix, key=False)

    with pytest.raises(AgentBuildError, match="plugin key"):
        run_plan(_plan(prefix, script), echo=False)


@pytest.mark.parametrize("script", [False, True], ids=["steps", "script"])
def test_the_prefix_reported_is_the_one_installed_into(machine, monkeypatch, script):
    """`installed -> <the cache>` was printed for a build that went to --prefix."""
    prefix = machine / "elsewhere" / MINGW.tag
    _cmake_installs(monkeypatch, prefix)

    assert run_plan(_plan(prefix, script), echo=False) == prefix


def test_the_script_is_kept_only_for_a_build_that_failed(machine, monkeypatch):
    """The message names it then. Every other MSVC build used to leave its folder behind too."""
    plan = _plan(machine / "elsewhere" / MINGW.tag, script=True)
    _cmake_installs(monkeypatch, plan.prefix)
    run_plan(plan, echo=False)
    assert not list(machine.glob("liberaqt-build-*"))

    monkeypatch.setattr(agent_build.subprocess, "run",
                        lambda command, **kwargs: subprocess.CompletedProcess(command, 1))
    with pytest.raises(AgentBuildError) as excinfo:
        run_plan(plan, echo=False)
    [folder] = machine.glob("liberaqt-build-*")
    assert str(folder / "build.bat") in excinfo.value.hint
    assert (folder / "build.bat").read_text(encoding="utf-8")


def test_a_prefix_nothing_reached_is_refused(machine, monkeypatch):
    """A successful exit from cmake is not an agent; the cache's copy used to answer for it."""
    prefix = machine / "elsewhere" / MINGW.tag
    _cmake_installs(monkeypatch, None)

    with pytest.raises(AgentBuildError, match="nothing was installed"):
        run_plan(_plan(prefix, script=False), echo=False)


@pytest.mark.parametrize("script", [False, True], ids=["steps", "script"])
@pytest.mark.parametrize("platform, said, not_said", [("win32", "locked DLL", "apt install"),
                                                      ("linux", "apt install", "DLL")])
def test_a_failed_build_names_what_usually_stops_it_there(machine, monkeypatch, platform, said,
                                                          not_said, script):
    """On Linux too it blamed a locked DLL, for a compiler or a header that was not installed."""
    monkeypatch.setattr(agent_build.sys, "platform", platform)
    monkeypatch.setattr(agent_build.subprocess, "run",
                        lambda command, **kwargs: subprocess.CompletedProcess(command, 1))

    with pytest.raises(AgentBuildError) as excinfo:
        run_plan(_plan(machine / MINGW.tag, script), echo=False)
    assert said in excinfo.value.hint and not_said not in excinfo.value.hint


def test_a_failed_build_with_the_distribution_s_qt_names_its_private_headers(machine, distribution,
                                                                             monkeypatch):
    """They are a package of their own, and the build stops at a header without them."""
    monkeypatch.setattr(agent_build.subprocess, "run",
                        lambda command, **kwargs: subprocess.CompletedProcess(command, 1))
    plan = plan_build(find_kit(tag="qt5.15-linux-x86_64-gcc"), machine, prefix=machine / "x")
    with pytest.raises(AgentBuildError) as excinfo:
        run_plan(plan, echo=False)
    assert "qtbase5-private-dev" in excinfo.value.hint


def test_a_build_into_the_cache_is_not_checked_through_a_copy_shadowing_it(machine, monkeypatch):
    """LIBERAQT_AGENT_PATH comes first on the search path, so its copy was the one checked."""
    shadow = machine / "shadow"
    _install_agent(shadow / MINGW.tag)
    monkeypatch.setenv("LIBERAQT_AGENT_PATH", str(shadow))
    cache = machine / "cache" / "agents" / MINGW.tag
    _cmake_installs(monkeypatch, cache, key=False)

    with pytest.raises(AgentBuildError, match="plugin key"):
        run_plan(_plan(cache, script=False), echo=False)


# ------------------------------------------------------------------ the build command


@pytest.fixture
def msvc(machine, source, monkeypatch):
    """`agents build` pointed at a 32-bit MSVC kit, with Visual Studio present."""
    kit = QtKit(prefix=machine / "5.15.0" / "msvc2019", qt="5.15", platform_tag="windows-x86",
                compiler="msvc2019")
    vcvars = machine / "vcvarsall.bat"
    vcvars.write_text("")
    monkeypatch.setattr(agent_build, "find_vcvarsall", lambda: vcvars)
    monkeypatch.setattr(agent_build, "find_kit", lambda **kw: kit)
    monkeypatch.setattr(agent_build, "source_dir", lambda explicit=None: source)
    return kit


def test_a_dry_run_shows_the_commands_of_an_msvc_build(msvc, capsys):
    """It printed the tag and nothing else: an MSVC build's commands are in its batch script."""
    assert cli.main(["agents", "build", "--tag", msvc.tag, "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "vcvarsall.bat" in out
    assert "cmake --install" in out


def test_one_prefix_for_every_kit_is_refused(machine, source, monkeypatch, capsys):
    """`--all --prefix X` installed every kit into X, each over the last."""
    kits = [MINGW, QtKit(prefix=Path("C:/Qt/6.5.3/mingw_64"), qt="6.5",
                         platform_tag="windows-x86_64", compiler="mingw")]
    monkeypatch.setattr(agent_build, "discover_kits", lambda: kits)
    monkeypatch.setattr(agent_build, "source_dir", lambda explicit=None: source)
    monkeypatch.setattr(agent_build, "find_mingw", lambda kit, tools_root=None: machine / "bin")

    assert cli.main(["agents", "build", "--all", "--prefix", str(machine / "x"), "--dry-run"]) == 2
    assert "--prefix" in capsys.readouterr().out


def test_the_build_command_says_which_copy_a_launch_will_load(machine, source, monkeypatch,
                                                              capsys):
    """Built to --prefix, the agent is not the one a launch loads: the cache's copy still is."""
    prefix = machine / "elsewhere" / MINGW.tag
    monkeypatch.setattr(agent_build, "find_kit", lambda **kw: MINGW)
    monkeypatch.setattr(agent_build, "source_dir", lambda explicit=None: source)
    monkeypatch.setattr(agent_build, "find_mingw", lambda kit, tools_root=None: machine / "bin")
    _cmake_installs(monkeypatch, prefix)

    assert cli.main(["agents", "build", "--tag", MINGW.tag, "--prefix", str(prefix)]) == 0
    out = capsys.readouterr().out
    assert f"installed -> {prefix}" in out
    assert str(machine / "cache" / "agents" / MINGW.tag) in out.split("installed ->")[1]
    assert f"LIBERAQT_AGENT_PATH={prefix.parent}" in out


def test_the_build_command_says_when_a_launch_loads_the_new_build(machine, source, monkeypatch,
                                                                   capsys):
    """Into the cache, with nothing shadowing it, the new build is the one a launch loads."""
    cache = machine / "cache" / "agents" / MINGW.tag
    monkeypatch.setattr(agent_build, "find_kit", lambda **kw: MINGW)
    monkeypatch.setattr(agent_build, "source_dir", lambda explicit=None: source)
    monkeypatch.setattr(agent_build, "find_mingw", lambda kit, tools_root=None: machine / "bin")
    _cmake_installs(monkeypatch, cache)

    assert cli.main(["agents", "build", "--tag", MINGW.tag]) == 0
    assert "a launch will load it" in capsys.readouterr().out
