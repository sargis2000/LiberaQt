# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""What an agent needs from the application it is loaded into, and saying when it is not there.

The agent that drives QML links Qt Quick. A widgets application is normally shipped without it, so
no agent could load into one, on Windows or on Linux: the system refused the plugin, Qt said
nothing, and the launch ended as "did not report a port". Each build now has a second plugin
without Qt Quick, and what is still missing is named.
"""

import os
import types
from pathlib import Path

import pytest

from liberaqt import agent_registry, cli
from liberaqt.launcher import generic_plugin_specs


def _agent(root, tag="qt6.7-windows-x86_64-mingw", widgets=True):
    build = agent_registry.build_for(tag, root / tag)
    build.library.parent.mkdir(parents=True)
    build.library.write_bytes(b"full")
    if widgets:
        build.widgets_library.write_bytes(b"widgets")
    return build


# ------------------------------------------------------------------ asking Qt for both


def test_both_plugins_of_a_build_are_asked_for_the_full_one_first(tmp_path, monkeypatch):
    """Qt tries the keys in order, and the agent that loads first is the only one that works."""
    chosen = _agent(tmp_path)
    other = _agent(tmp_path, "qt5.15-windows-x86-msvc2019")
    monkeypatch.setattr(agent_registry, "installed", lambda: [other, chosen])
    assert generic_plugin_specs(chosen) == [
        "liberaqt_6_7_64_gnu", "liberaqt_6_7_64_gnu_widgets",
        "liberaqt_5_15_32_msvc", "liberaqt_5_15_32_msvc_widgets", "liberaqt"]


def test_an_agent_from_before_the_second_plugin_is_asked_for_once(tmp_path, monkeypatch):
    build = _agent(tmp_path, widgets=False)
    monkeypatch.setattr(agent_registry, "installed", lambda: [build])
    assert generic_plugin_specs(build) == ["liberaqt_6_7_64_gnu", "liberaqt"]


@pytest.mark.parametrize("tag, name", [
    ("qt6.7-windows-x86_64-mingw", "liberaqt_widgets.dll"),
    ("qt6.7-linux-x86_64-gcc", "libliberaqt_widgets.so")])
def test_the_second_plugin_has_the_name_cmake_gives_it(tmp_path, tag, name):
    assert agent_registry.build_for(tag, tmp_path).widgets_library.name == name


# ------------------------------------------------------------------ Windows


@pytest.fixture
def windows(tmp_path, monkeypatch):
    """An application folder with these DLLs, and a full and a widgets plugin that import those.

    Only names matter here, so every file is an x86_64 one and the import tables are given.
    """
    imports = {b"full": ["Qt6Core.dll", "Qt6Gui.dll", "Qt6Widgets.dll", "Qt6Quick.dll",
                         "KERNEL32.dll", "api-ms-win-crt-heap-l1-1-0.dll"],
               b"widgets": ["Qt6Core.dll", "Qt6Gui.dll", "Qt6Widgets.dll", "KERNEL32.dll"]}
    monkeypatch.setattr(agent_registry.sys, "platform", "win32")
    monkeypatch.setattr(agent_registry, "_pe_machine", lambda data: "x86_64")
    monkeypatch.setattr(agent_registry, "_imported_dlls",
                        lambda file: imports[Path(file).read_bytes()])
    system = tmp_path / "Windows" / "System32"
    system.mkdir(parents=True)
    (system / "KERNEL32.dll").write_bytes(b"")

    def run(ships, on_path=(), widgets=True):
        app, extra = tmp_path / "app", tmp_path / "extra"
        for folder, names in ((app, ships), (extra, on_path)):
            folder.mkdir()
            for name in names:
                (folder / name).write_bytes(b"")
        env = {"SystemRoot": str(tmp_path / "Windows"),
               "Path": os.pathsep.join([str(tmp_path / "nowhere"), str(extra)])}
        return agent_registry.load_problems(_agent(tmp_path, widgets=widgets),
                                            str(app / "app.exe"), env)
    return run


WIDGETS_APP = ["Qt6Core.dll", "Qt6Gui.dll", "Qt6Widgets.dll"]
#: A program with a Qt Quick interface only. Its Qt Quick may be further away than the agent looks.
WITHOUT_WIDGETS = ["Qt6Core.dll", "Qt6Gui.dll"]


def test_a_widgets_application_without_qt_quick_can_be_driven(windows):
    """What a widgets program has loaded itself is all that the second plugin needs."""
    assert windows(WIDGETS_APP) == []


def test_without_the_second_plugin_the_missing_library_is_named(windows):
    """Every agent up to 0.1.0-dev.8."""
    assert windows(WIDGETS_APP, widgets=False) == [
        "Qt6Quick.dll is neither beside the application nor on PATH"]


def test_only_what_the_smaller_plugin_lacks_is_reported(windows):
    """Asking for QtQuick would be wrong advice when QtWidgets alone is enough."""
    assert windows(WITHOUT_WIDGETS) == [
        "Qt6Widgets.dll is neither beside the application nor on PATH"]


def test_a_qml_program_without_qt_widgets_is_told_so(windows):
    """Both plugins need QtWidgets, which a Qt Quick program has no reason to ship."""
    assert windows([*WITHOUT_WIDGETS, "Qt6Quick.dll"]) == [
        "Qt6Widgets.dll is neither beside the application nor on PATH"]


def test_a_folder_on_path_counts(windows):
    assert windows(WITHOUT_WIDGETS, on_path=["Qt6Widgets.dll"]) == []


def test_an_application_whose_own_qt_is_out_of_sight_is_not_judged(windows):
    """Something else sets it up, a script perhaps, so nothing can be said about the rest."""
    assert windows([]) == []


# ------------------------------------------------------------------ Linux


@pytest.fixture
def linux(tmp_path, monkeypatch):
    """What ``ldd -r`` prints for the full and for the widgets plugin."""
    ran = []

    def run(full, widgets=None):
        build = _agent(tmp_path, "qt6.7-linux-x86_64-gcc", widgets=widgets is not None)
        printed = {str(build.library): full, str(build.widgets_library): widgets}

        def ldd(command, **kwargs):
            ran.append((command, kwargs["env"]))
            return types.SimpleNamespace(stdout=printed[command[-1]], stderr="")

        monkeypatch.setattr(agent_registry.sys, "platform", "linux")
        monkeypatch.setattr(agent_registry, "qt_library_dir",
                            lambda exe, env=None: Path("/opt/app/lib"))
        monkeypatch.setattr(agent_registry.subprocess, "run", ldd)
        return agent_registry.load_problems(build, "/opt/app/bin/app",
                                            {"LD_LIBRARY_PATH": "/theirs"})
    run.ran = ran
    return run


# As printed for agents of 0.1.0-dev.8 on Ubuntu 20.04, and for one of Qt 6.5 beside a Qt 6.7.
NO_QUICK = ("\tlibQt6Quick.so.6 => not found\n"
            "\tlibQt6Core.so.6 => /opt/app/lib/libQt6Core.so.6 (0x00007f0a1b800000)\n"
            "undefined symbol: _ZN10QQuickItem16staticMetaObjectE\t(/a/libliberaqt.so)\n")
OLD_GLIBC = ("/a/libliberaqt.so: /lib/x86_64-linux-gnu/libc.so.6: version `GLIBC_2.32' not found "
             "(required by /a/libliberaqt.so)\n"
             "\tlibc.so.6 => /lib/x86_64-linux-gnu/libc.so.6 (0x00007f0a1b400000)\n")
OLD_QT = ("\tlibQt6Core.so.6 => /opt/app/lib/libQt6Core.so.6 (0x00007f0a1b800000)\n"
          "undefined symbol: _ZN22QWindowSystemInterface21handleWindowActivatedEv, version "
          "Qt_6_PRIVATE_API\t(/a/libliberaqt.so)\n")
COMPLETE = "\tlibQt6Core.so.6 => /opt/app/lib/libQt6Core.so.6 (0x00007f0a1b800000)\n"


def test_a_library_the_loader_does_not_find_is_named(linux):
    """And not the hundred functions that go missing with it."""
    assert linux(NO_QUICK) == ["libQt6Quick.so.6 was not found"]


def test_the_second_plugin_is_enough(linux):
    assert linux(NO_QUICK, COMPLETE) == []


def test_a_system_older_than_the_agent_is_named(linux):
    assert linux(OLD_GLIBC) == ["libc.so.6 is too old: it has no GLIBC_2.32"]


def test_a_function_the_applications_qt_no_longer_has_is_named(linux):
    assert linux(OLD_QT) == [
        "no library has the function _ZN22QWindowSystemInterface21handleWindowActivatedEv"]


def test_the_loader_is_asked_with_the_applications_libraries(linux):
    """As launch() starts it: the application's Qt first, then what the environment names."""
    linux(COMPLETE)
    command, env = linux.ran[0]
    assert command[:2] == ["ldd", "-r"]
    assert env["LD_LIBRARY_PATH"].split(os.pathsep) == [str(Path("/opt/app/lib")), "/theirs"]


def test_a_check_that_fails_says_nothing(linux, monkeypatch):
    """It only explains a failure, so it must not be able to cause one."""
    def no_ldd(*args, **kwargs):
        raise FileNotFoundError("ldd")

    linux(COMPLETE)
    monkeypatch.setattr(agent_registry.subprocess, "run", no_ldd)
    build = agent_registry.build_for("qt6.7-linux-x86_64-gcc", Path(linux.ran[0][0][-1]).parents[2])
    assert build.exists()
    assert agent_registry.load_problems(build, "/opt/app/bin/app") == []


# ------------------------------------------------------------------ links and scripts


def test_an_application_behind_a_link_is_read_where_it_really_is(tmp_path, monkeypatch):
    """``/usr/bin/app`` is usually a link, and ldd looks for ``$ORIGIN/../lib`` beside the link.

    It found no Qt there, so the application was refused as "Qt unknown".
    """
    real, link = tmp_path / "opt" / "bin" / "app", tmp_path / "usr" / "bin" / "app"
    core = "/opt/app/lib/libQt6Core.so.6.7.2"
    for path in (real, link):
        path.parent.mkdir(parents=True)
        path.write_bytes(b"\x7fELF")
    real_realpath = os.path.realpath
    monkeypatch.setattr(agent_registry.os.path, "realpath",
                        lambda p: str(real) if str(p) == str(link) else real_realpath(p))
    monkeypatch.setattr(agent_registry.sys, "platform", "linux")

    def ldd(command, **kwargs):
        found = f"{core} (0x1)" if command[-1] == str(real) else "not found"
        return types.SimpleNamespace(stdout=f"\tlibQt6Core.so.6 => {found}\n")

    monkeypatch.setattr(agent_registry.subprocess, "run", ldd)
    assert agent_registry.detect_qt_version(str(link)) == "6.7"
    assert agent_registry.qt_library_dir(str(link)) == Path(core).parent


#: Files that start an application rather than being one, with the word for each.
WRAPPERS = pytest.mark.parametrize("name, content, word", [
    ("start.sh", b"#!/bin/sh\nexec ./app\n", "a script"),
    ("start.bat", b"@app.exe\n", "a script"),
    ("App.AppImage", b"\x7fELF\x02\x01\x01\x00AI\x02" + bytes(200), "an AppImage"),
], ids=["shell", "batch", "appimage"])


@WRAPPERS
def test_what_only_starts_an_application_is_not_called_one_without_qt(tmp_path, monkeypatch, capsys,
                                                                      name, content, word):
    """It says nothing about the Qt of the application, which the user can.

    An AppImage is the usual way to ship one for Linux. Both it and a script were said to be no
    Qt application perhaps, and by `doctor` to be NOT INSTRUMENTABLE, and both can be driven.
    """
    file = tmp_path / name
    file.write_bytes(content)
    monkeypatch.setattr(agent_registry, "installed", lambda: [_agent(tmp_path)])
    with pytest.raises(agent_registry.AgentMismatchError) as excinfo:
        agent_registry.resolve(str(file))
    assert cli._report_target(str(file)) is False, "nothing was checked, so it cannot say yes"
    doctor = " ".join(capsys.readouterr().out.split())
    assert "CANNOT TELL" in doctor and "NOT INSTRUMENTABLE" not in doctor
    for message in (doctor, str(excinfo.value)):
        assert f"his is {word}" in message and "may not be a Qt application" not in message
        assert 'qt="6.7"' in message and "--liberaqt-qt" in message


@WRAPPERS
def test_the_agent_for_it_can_be_installed_once_its_qt_is_named(tmp_path, name, content, word):
    """It was refused as something that cannot load an agent, whatever --qt said."""
    file = tmp_path / name
    file.write_bytes(content)
    compiler = "msvc2019" if os.name == "nt" else "gcc"
    tag = agent_registry.install_tag_for(str(file), qt="5.15", compiler=compiler)
    assert tag == f"qt5.15-{agent_registry.current_platform_tag()}-{compiler}"
    with pytest.raises(agent_registry.AgentMismatchError) as excinfo:
        agent_registry.install_tag_for(str(file), compiler=compiler)
    assert f"This is {word}" in str(excinfo.value) and "--qt 5.15" in str(excinfo.value)
