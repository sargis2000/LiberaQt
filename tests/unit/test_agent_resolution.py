# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""Choosing an agent for an application, and refusing the ones that cannot load.

A plugin built against a *newer* Qt than the host is refused, and refused without a word. The
application starts, no agent loads, no port file appears and nothing anywhere says why. So the
fallback may only ever look downwards. An earlier version took any agent in the same major series,
which meant a Qt 6.5 application was handed the 6.7 agent and failed in exactly that silent way.

Downwards has a floor. Qt promises that a plugin built against an older minor version loads, but
for its public interface, and the agent links a private function that 6.7 renamed. This file once
held the promise to be enough and pinned "6.5 into a 6.7 host is fine", which nobody had tried: on
Windows no agent loads, and on Linux it loaded, answered, and ended the application at the first
click.
"""

import os
from pathlib import Path

import pytest

from liberaqt import agent_registry
from liberaqt.agent_registry import AgentBuild
from liberaqt.errors import AgentMismatchError


def _build(tmp_path, qt, compiler="mingw", arch="x86_64", platform="windows", needs=b""):
    tag = f"qt{qt}-{platform}-{arch}-{compiler}"
    build = AgentBuild(qt=qt, platform_tag=f"{platform}-{arch}", compiler=compiler,
                       root=tmp_path / tag)
    build.library.parent.mkdir(parents=True, exist_ok=True)
    build.library.write_bytes(b"..." + build.abi_key.encode() + b"..." + needs)
    return build


def _application(qt, toolchain=None):
    """An ``inspect_binary`` that finds this Qt in whatever it is given."""
    return lambda exe, env=None: agent_registry.BinaryReport(
        path=Path(exe), qt_version=qt, toolchain=toolchain,
        linkage="dynamic" if qt else "unknown", injectable=bool(qt))


@pytest.fixture
def resolve_for(tmp_path, monkeypatch):
    """Resolve against a fabricated set of installed agents, for a stated application Qt."""
    def run(app_qt, installed_versions, arch="x86_64", app_arch=None):
        builds = [_build(tmp_path, v, arch=arch) for v in installed_versions]
        target = app_arch or arch
        monkeypatch.setattr(agent_registry, "installed", lambda: builds)
        monkeypatch.setattr(agent_registry, "inspect_binary", _application(app_qt))
        monkeypatch.setattr(agent_registry, "target_platform_tag", lambda exe: f"windows-{target}")
        return agent_registry.resolve("app.exe")
    return run


# ------------------------------------------------------------------ the exact match


def test_an_exact_match_wins(resolve_for):
    assert resolve_for("6.5", ["6.5", "6.7"]).qt == "6.5"


# ------------------------------------------------------------------ falling back downwards


@pytest.mark.parametrize("app_qt, agent_qt", [
    ("6.6", "6.5"), ("6.8", "6.7"), ("6.9", "6.7"), ("6.10", "6.7"), ("6.11", "6.7"),
    ("6.12", "6.7"), ("6.13", "6.7")])
def test_an_older_agent_is_offered_because_qt_accepts_it(resolve_for, app_qt, agent_qt):
    """Each of these was loaded into that Qt and driven, through the whole live suite."""
    assert resolve_for(app_qt, [agent_qt]).qt == agent_qt


def test_the_newest_agent_at_or_below_the_application_is_chosen(resolve_for):
    assert resolve_for("6.6", ["6.2", "6.5"]).qt == "6.5"
    assert resolve_for("6.10", ["6.5", "6.7", "6.8"]).qt == "6.8"


@pytest.mark.parametrize("app_qt, agent_qt", [("6.7", "6.5"), ("6.7", "6.6"), ("6.10", "6.5")])
def test_an_agent_from_before_a_private_api_change_is_not_offered(resolve_for, app_qt, agent_qt):
    """6.7 renamed the function that activates a window, and every agent calls it."""
    with pytest.raises(AgentMismatchError) as excinfo:
        resolve_for(app_qt, [agent_qt])
    message = str(excinfo.value)
    assert f"qt{agent_qt}-windows-x86_64-mingw cannot be used" in message
    assert "Qt 6.7 renamed a private function" in message


def test_a_newer_agent_is_never_offered(resolve_for):
    """The regression this file exists for: 6.7 into a 6.5 host is refused by Qt, silently."""
    with pytest.raises(AgentMismatchError):
        resolve_for("6.5", ["6.7"])


def test_the_refusal_explains_why_the_newer_agent_was_not_used(resolve_for):
    """"Install one" is unhelpful when an agent is sitting right there, apparently matching."""
    with pytest.raises(AgentMismatchError) as excinfo:
        resolve_for("6.5", ["6.7"])
    message = str(excinfo.value)
    assert "qt6.7-windows-x86_64-mingw" in message
    assert "newer Qt" in message


def test_the_major_version_is_a_hard_boundary(resolve_for):
    """A Qt 5 agent cannot serve a Qt 6 application however the numbers compare."""
    with pytest.raises(AgentMismatchError):
        resolve_for("6.5", ["5.15"])


def test_minor_versions_are_compared_numerically(resolve_for):
    """Textually, "6.10" sorts below "6.9"; it must not be treated as older."""
    assert resolve_for("6.10", ["6.9", "6.10"]).qt == "6.10"
    with pytest.raises(AgentMismatchError):
        resolve_for("6.9", ["6.10"])


def test_a_different_architecture_is_not_a_candidate(resolve_for):
    """A 64-bit agent cannot load into a 32-bit application, whatever the Qt versions say."""
    with pytest.raises(AgentMismatchError):
        resolve_for("6.7", ["6.7"], arch="x86_64", app_arch="x86")


# ------------------------------------------------------------------ behind a script


@pytest.fixture
def resolve_script(tmp_path, monkeypatch):
    """Resolve for a script on 64-bit Windows, which says nothing of what it starts."""
    script = tmp_path / "start.bat"
    script.write_text("@app.exe %*\n", encoding="utf-8")

    def run(qt, *agents):
        builds = [_build(tmp_path, v, compiler, arch) for v, compiler, arch in agents]
        monkeypatch.setattr(agent_registry, "installed", lambda: builds)
        monkeypatch.setattr(agent_registry, "current_platform_tag", lambda: "windows-x86_64")
        return agent_registry.resolve(str(script), qt=qt)
    return run


def test_a_script_may_start_a_32_bit_application(resolve_script):
    """Libero is one, and starting it with a script was refused with its agent installed."""
    assert resolve_script("5.15", ("5.15", "msvc2019", "x86")).platform_tag == "windows-x86"


def test_behind_a_script_an_agent_for_this_system_comes_first(resolve_script):
    both = [("5.15", "msvc2019", "x86"), ("5.15", "msvc2019", "x86_64")]
    assert resolve_script("5.15", *both).platform_tag == "windows-x86_64"


def test_a_script_without_a_fitting_agent_is_told_to_name_the_application(resolve_script):
    """The tags it offered were all for a 64-bit application, one for each compiler."""
    with pytest.raises(AgentMismatchError) as excinfo:
        resolve_script("6.7", ("5.15", "msvc2019", "x86"))
    assert "liberaqt agents install <application>" in str(excinfo.value)
    assert "--tag" not in str(excinfo.value)


# ------------------------------------------------------------------ the supported list


def test_the_cli_accepts_the_versions_agents_exist_for():
    """SUPPORTED_QT only validates --qt, but rejecting a version you can build for is a wall."""
    assert "6.5" in agent_registry.SUPPORTED_QT
    assert "6.7" in agent_registry.SUPPORTED_QT
    assert "5.15" in agent_registry.SUPPORTED_QT


def test_an_unreadable_application_still_reports_what_is_installed(tmp_path, monkeypatch):
    """Detection can fail; the error must still be actionable rather than empty."""
    builds = [_build(tmp_path, "6.7")]
    monkeypatch.setattr(agent_registry, "installed", lambda: builds)
    monkeypatch.setattr(agent_registry, "inspect_binary", _application(None))
    monkeypatch.setattr(agent_registry, "target_platform_tag", lambda exe: "windows-x86_64")
    with pytest.raises(AgentMismatchError) as excinfo:
        agent_registry.resolve(str(Path("app.exe")))
    assert "qt6.7-windows-x86_64-mingw" in str(excinfo.value)


# ------------------------------------------------------------------ the compiler has to match


@pytest.fixture
def resolve_compilers(tmp_path, monkeypatch):
    """Resolve for an application built with a stated toolchain, among agents of several."""
    def run(app_toolchain, compilers, qt="5.15", arch="x86", platform="windows"):
        builds = [_build(tmp_path, qt, compiler=c, arch=arch, platform=platform)
                  for c in compilers]
        monkeypatch.setattr(agent_registry, "installed", lambda: builds)
        monkeypatch.setattr(agent_registry, "inspect_binary", _application(qt, app_toolchain))
        monkeypatch.setattr(agent_registry, "target_platform_tag",
                            lambda exe: f"{platform}-{arch}")
        return agent_registry.resolve("app.exe")
    return run


def test_an_msvc_application_gets_the_msvc_agent_even_when_mingw_sorts_first(resolve_compilers):
    """Libero is MSVC; it was handed the MinGW agent for its Qt and bitness instead.

    Whichever sorted first won, and Libero loaded an agent at all only because that load failed.
    """
    assert resolve_compilers("msvc", ["mingw", "msvc2019"]).compiler == "msvc2019"


def test_a_mingw_application_gets_the_mingw_agent(resolve_compilers):
    assert resolve_compilers("mingw", ["mingw", "msvc2019"]).compiler == "mingw"


def test_msvc_versions_are_one_family(resolve_compilers):
    """2015, 2019 and 2022 are binary compatible, so any of them serves an MSVC application."""
    assert resolve_compilers("msvc", ["msvc2015"]).compiler == "msvc2015"


@pytest.mark.parametrize("newer, older", [("msvc2015", "msvc2019"), ("msvc2019", "msvc2015")])
def test_of_two_agents_that_fit_equally_the_newer_one_is_used(tmp_path, monkeypatch, newer, older):
    """It was the first by name, so an old local msvc2015 build won over the new msvc2019 release.

    Both answer to one plugin key, so for a child process it is their order on the path that
    decides, and ``installed()`` gives it.
    """
    for compiler, made in ((newer, 2_000_000_000), (older, 1_000_000_000)):
        os.utime(_build(tmp_path, "5.15", compiler=compiler).library, (made, made))
    monkeypatch.setattr(agent_registry, "search_paths", lambda: [tmp_path])
    monkeypatch.setattr(agent_registry, "inspect_binary", _application("5.15", "msvc"))
    monkeypatch.setattr(agent_registry, "target_platform_tag", lambda exe: "windows-x86_64")
    assert agent_registry.resolve("app.exe").compiler == newer
    assert [build.compiler for build in agent_registry.installed()] == [newer, older]


def test_only_the_wrong_compiler_is_a_refusal_that_says_so(resolve_compilers):
    with pytest.raises(AgentMismatchError) as excinfo:
        resolve_compilers("msvc", ["mingw"])
    text = str(excinfo.value)
    assert "another compiler" in text
    assert "qt5.15-windows-x86-mingw" in text


def test_an_unreadable_binary_keeps_the_old_behaviour(resolve_compilers):
    """No toolchain in the stamp means no compiler preference, not a refusal."""
    assert resolve_compilers(None, ["mingw"]).compiler == "mingw"


def test_on_linux_the_compiler_does_not_matter(resolve_compilers):
    """OpenMandriva builds its Qt with Clang, and its applications were refused for it.

    The published agent, built with GCC, loads into them and drives them. Windows is different:
    a MinGW agent has nothing in common there with an application built with LLVM's MinGW.
    """
    linux = {"qt": "6.7", "arch": "x86_64", "platform": "linux"}
    assert resolve_compilers("clang", ["gcc"], **linux).compiler == "gcc"
    assert resolve_compilers("gcc", ["clang"], **linux).compiler == "clang"
    with pytest.raises(AgentMismatchError, match="another compiler"):
        resolve_compilers("llvm-mingw", ["mingw"], qt="6.7", arch="x86_64")


# ------------------------------------------------------------------ the C library has to match

GLIBC, MUSL = b"\0libc.so.6\0", b"\0libc.musl-x86_64.so.1\0"


@pytest.fixture
def resolve_on(tmp_path, monkeypatch):
    """Resolve for a Qt 6.12 application on Alpine Linux or elsewhere, among the agents given."""
    def run(system, agents):
        builds = [_build(tmp_path / str(n), qt, "gcc", platform="linux", needs=needs)
                  for n, (qt, needs) in enumerate(agents)]
        monkeypatch.setattr(agent_registry, "_on_musl", lambda: system is MUSL)
        monkeypatch.setattr(agent_registry, "installed", lambda: builds)
        monkeypatch.setattr(agent_registry, "inspect_binary", _application("6.12", "gcc"))
        monkeypatch.setattr(agent_registry, "target_platform_tag", lambda exe: "linux-x86_64")
        return agent_registry.resolve("app")
    return run


def test_on_alpine_a_published_agent_is_not_taken_for_one_that_loads(resolve_on):
    """``doctor`` said OK there, and the launch waited out its timeout and listed four guesses.

    Alpine's C library is musl, and a plugin made for glibc cannot be loaded beside it.
    """
    with pytest.raises(AgentMismatchError) as excinfo:
        resolve_on(MUSL, [("6.7", GLIBC)])
    text = str(excinfo.value)
    assert "qt6.7-linux-x86_64-gcc cannot be used: made for glibc" in text
    assert "No agent is published for musl" in text
    assert "liberaqt agents build --tag qt6.12-linux-x86_64-gcc" in text
    assert "agents install" not in text


def test_on_alpine_an_agent_built_there_is_taken(resolve_on):
    assert resolve_on(MUSL, [("6.7", GLIBC), ("6.12", MUSL)]).qt == "6.12"


def test_an_agent_built_on_alpine_is_not_taken_elsewhere(resolve_on):
    """A folder of agents can be shared between machines."""
    assert resolve_on(GLIBC, [("6.12", MUSL), ("6.7", GLIBC)]).qt == "6.7"
    with pytest.raises(AgentMismatchError, match="cannot be used: made for musl"):
        resolve_on(GLIBC, [("6.12", MUSL)])


# ------------------------------------------------------------------ the advice names the agent


def _refusal(resolve_compilers, toolchain, qt="5.15", arch="x86", platform="windows"):
    with pytest.raises(AgentMismatchError) as excinfo:
        resolve_compilers(toolchain, [], qt=qt, arch=arch, platform=platform)
    return str(excinfo.value)


def test_the_refusal_names_the_exact_tag_to_install(resolve_compilers):
    """Libero is 32-bit MSVC Qt 5.15; the advice was ``agents install --qt 5.15``.

    That command builds its tag from the *host's* platform and a ``gcc`` default compiler, so on
    a 64-bit Windows machine it asked for ``qt5.15-windows-x86_64-gcc`` -- wrong architecture and
    wrong compiler, for a tag nothing ever publishes.
    """
    text = _refusal(resolve_compilers, "msvc")
    assert "liberaqt agents install --tag qt5.15-windows-x86-msvc2019" in text
    assert "--qt" not in text


def test_the_refusal_names_the_tag_for_a_mingw_application(resolve_compilers):
    text = _refusal(resolve_compilers, "mingw", qt="6.7", arch="x86_64")
    assert "liberaqt agents install --tag qt6.7-windows-x86_64-mingw" in text
    assert "liberaqt agents build --tag qt6.7-windows-x86_64-mingw" in text


def test_the_refusal_names_a_tag_that_is_published(resolve_compilers):
    """Agents exist for three Qt versions, and the advice named the application's own.

    For a Qt 6.8 application it said ``agents install --tag qt6.8-...``, which answers "nothing
    published". The agent for 6.7 is the one that serves it; only a build would be a 6.8 one.
    """
    text = _refusal(resolve_compilers, "gcc", qt="6.8", arch="x86_64")
    assert "liberaqt agents install --tag qt6.7-windows-x86_64-gcc" in text
    assert "liberaqt agents build --tag qt6.8-windows-x86_64-gcc" in text


def test_the_refusal_on_linux_names_the_agent_there_is(resolve_compilers):
    """There is one for each version there, whatever compiler the application's Qt names."""
    text = _refusal(resolve_compilers, "clang", qt="6.9", arch="x86_64", platform="linux")
    assert "liberaqt agents install --tag qt6.7-linux-x86_64-gcc" in text
    assert "liberaqt agents build --tag qt6.9-linux-x86_64-gcc" in text
    assert "clang" not in text


def test_the_refusal_says_when_nothing_is_published(resolve_compilers):
    """Ubuntu 22.04 and 24.04 ship Qt 6.2 and 6.4, older than any published Qt 6 agent."""
    text = _refusal(resolve_compilers, "gcc", qt="6.4", arch="x86_64")
    assert "No agent is published for Qt 6.4" in text
    assert "liberaqt agents build --tag qt6.4-windows-x86_64-gcc" in text
    assert "agents install" not in text


def test_the_build_advice_never_installs_under_a_tag_the_registry_misreads(resolve_compilers):
    """The cmake recipe installed under ``...-local``, a tag the registry misreads.

    The registry reads the compiler from the tag and ``local`` falls back to GNU, so an MSVC build
    was asked for ``liberaqt_5_15_32_gnu`` while it advertised ``..._msvc`` -- and ``doctor`` then
    called the fresh build STALE.
    """
    assert "-local" not in _refusal(resolve_compilers, "msvc")


def test_an_unknown_compiler_offers_both_windows_choices_rather_than_guessing(resolve_compilers):
    text = _refusal(resolve_compilers, None, qt="6.7", arch="x86_64")
    assert "qt6.7-windows-x86_64-msvc2019" in text
    assert "qt6.7-windows-x86_64-mingw" in text


def test_install_from_parts_refuses_to_guess_a_windows_compiler(monkeypatch, capsys):
    """On Windows, ``agents install --qt`` must ask for the compiler instead of assuming gcc.

    ``--compiler`` defaulted to ``gcc``, which no Windows agent is ever built with, so the command
    could only fail -- after a download attempt, with a message about the URL rather than the
    missing choice.
    """
    from liberaqt import agent_install, cli

    monkeypatch.setattr(agent_registry, "current_platform_tag", lambda: "windows-x86_64")
    monkeypatch.setattr(agent_install, "install", lambda *a, **k: pytest.fail("should not fetch"))
    assert cli.main(["agents", "install", "--qt", "6.7"]) == 2
    out = capsys.readouterr().out
    assert "--compiler" in out and "msvc2019" in out and "mingw" in out


# ------------------------------------------------------------------ install reads the application


@pytest.fixture
def install_for(tmp_path, monkeypatch):
    """Run ``agents install <app>`` for an application reporting a stated Qt, compiler and arch.

    Nothing is fetched: the install is captured, and resolution afterwards finds what it put in.
    """
    from liberaqt import agent_install, cli

    app = tmp_path / "app.exe"
    app.write_bytes(b"MZ")
    fetched = []

    def run(qt, toolchain, arch="x86_64", *flags, linkage="dynamic", platform="windows"):
        report = agent_registry.BinaryReport(path=app, qt_version=qt, linkage=linkage,
                                             toolchain=toolchain, arch=arch,
                                             reason="Qt is compiled into this binary")
        monkeypatch.setattr(agent_registry, "inspect_binary", lambda exe, env=None: report)
        monkeypatch.setattr(agent_registry, "target_platform_tag",
                            lambda exe: f"{platform}-{arch}")

        def of(tag):
            qt_, system, arch_, compiler = tag[2:].split("-", 3)
            return _build(tmp_path / "cache", qt_, compiler, arch_, system)

        def fake_install(tag, **kwargs):
            fetched.append(tag)
            return of(tag).root

        monkeypatch.setattr(agent_install, "install", fake_install)
        monkeypatch.setattr(agent_registry, "installed", lambda: [of(t) for t in fetched])
        fetched.clear()
        code = cli.main(["agents", "install", str(app), *flags])
        return code, fetched[0] if fetched else None
    return run


def test_install_reads_libero_from_its_binary(install_for, capsys):
    """Libero: 32-bit MSVC Qt 5.15 on 64-bit Windows -- every default the old form had was wrong.

    ``agents install`` built its tag from the host and defaults of Qt 6.7 and gcc, so it asked for
    ``qt6.7-windows-x86_64-gcc``: wrong version, architecture and compiler, a tag never published.
    """
    assert install_for("5.15", "msvc", "x86") == (0, "qt5.15-windows-x86-msvc2019")
    assert "will load it" in capsys.readouterr().out


def test_install_reads_a_mingw_application(install_for):
    assert install_for("6.7", "mingw") == (0, "qt6.7-windows-x86_64-mingw")


@pytest.mark.parametrize("flags", [(), ("--compiler", "gcc")])
def test_install_gets_a_clang_application_on_linux_the_agent_there_is(install_for, flags):
    """It asked for ``qt6.7-linux-x86_64-clang``, which nobody publishes."""
    assert install_for("6.9", "clang", "x86_64", *flags, platform="linux") \
        == (0, "qt6.7-linux-x86_64-gcc")


def test_install_fetches_nothing_that_cannot_load_on_alpine(install_for, monkeypatch, capsys):
    monkeypatch.setattr(agent_registry, "_on_musl", lambda: True)
    assert install_for("6.12", "gcc", platform="linux") == (2, None)
    out = capsys.readouterr().out
    assert "musl" in out and "agents build --tag qt6.12-linux-x86_64-gcc" in out


@pytest.mark.parametrize("app_qt, agent_qt", [("6.6", "6.5"), ("6.8", "6.7"), ("6.10", "6.7")])
def test_a_qt_with_no_agent_of_its_own_gets_the_newest_one_that_loads(install_for, app_qt,
                                                                       agent_qt):
    """Only downwards, as in resolve(): Qt refuses a plugin built against a newer Qt in silence."""
    assert install_for(app_qt, "mingw") == (0, f"qt{agent_qt}-windows-x86_64-mingw")


@pytest.mark.parametrize("app_qt", ["6.4", "5.12"])
def test_a_qt_older_than_every_agent_is_refused_before_fetching(install_for, app_qt, capsys):
    assert install_for(app_qt, "mingw") == (2, None)
    assert "agents build" in capsys.readouterr().out


def test_a_static_application_is_refused_with_the_reason(install_for, capsys):
    assert install_for("6.7", "msvc", linkage="static") == (2, None)
    assert "compiled into" in capsys.readouterr().out


def test_an_unnamed_windows_compiler_is_asked_for_not_guessed(install_for, capsys):
    assert install_for("6.7", None) == (2, None)
    out = capsys.readouterr().out
    assert "qt6.7-windows-x86_64-msvc2019" in out and "qt6.7-windows-x86_64-mingw" in out
    assert install_for("6.7", None, "x86_64", "--compiler", "mingw") == (
        0, "qt6.7-windows-x86_64-mingw")


def test_a_compiler_the_binary_contradicts_is_refused(install_for, capsys):
    """An agent from another compiler family can never load, so installing one is no help."""
    assert install_for("5.15", "msvc", "x86", "--compiler", "mingw") == (2, None)
    assert "another compiler family" in capsys.readouterr().out


def test_an_older_qt_may_be_asked_for_but_never_a_newer_one(install_for, capsys):
    assert install_for("6.6", "mingw", "x86_64", "--qt", "6.5") == (
        0, "qt6.5-windows-x86_64-mingw")
    assert install_for("6.5", "mingw", "x86_64", "--qt", "6.7") == (2, None)
    assert "newer Qt" in capsys.readouterr().out
    assert install_for("6.7", "mingw", "x86_64", "--qt", "6.5") == (2, None)
    assert "Qt 6.7 renamed a private function" in capsys.readouterr().out


def test_an_unreadable_qt_version_is_asked_for(install_for, capsys):
    assert install_for(None, "msvc", "x86") == (2, None)
    assert "--qt" in capsys.readouterr().out
    assert install_for(None, "msvc", "x86", "--qt", "5.15") == (0, "qt5.15-windows-x86-msvc2019")
    assert "qt='5.15'" in capsys.readouterr().out   # launch() needs it too


def test_an_application_and_a_tag_together_are_refused(install_for):
    assert install_for("6.7", "mingw", "x86_64", "--tag", "qt6.7-windows-x86_64-mingw") == (
        2, None)


def test_a_missing_application_is_refused(tmp_path, monkeypatch, capsys):
    from liberaqt import agent_install, cli

    monkeypatch.setattr(agent_install, "install", lambda *a, **k: pytest.fail("should not fetch"))
    assert cli.main(["agents", "install", str(tmp_path / "nope.exe")]) == 2
    assert "file not found" in capsys.readouterr().out
