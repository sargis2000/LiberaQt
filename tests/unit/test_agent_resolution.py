# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""Choosing an agent for an application, and refusing the ones that cannot load.

Qt keeps plugins forward compatible within a major release: one built against 6.5 loads into 6.5,
6.6 and 6.7. The reverse does not hold -- a plugin built against a *newer* Qt than the host is
refused, and refused without a word. The application starts, no agent loads, no port file appears
and nothing anywhere says why.

So the fallback may only ever look downwards. An earlier version took any agent in the same major
series, which meant a Qt 6.5 application was handed the 6.7 agent and failed in exactly that
silent way.
"""

from pathlib import Path

import pytest

from liberaqt import agent_registry
from liberaqt.agent_registry import AgentBuild
from liberaqt.errors import AgentMismatchError


def _build(tmp_path, qt, compiler="mingw", arch="x86_64"):
    tag = f"qt{qt}-windows-{arch}-{compiler}"
    build = AgentBuild(qt=qt, platform_tag=f"windows-{arch}", compiler=compiler,
                       root=tmp_path / tag)
    build.library.parent.mkdir(parents=True, exist_ok=True)
    build.library.write_bytes(b"..." + build.abi_key.encode() + b"...")
    return build


@pytest.fixture
def resolve_for(tmp_path, monkeypatch):
    """Resolve against a fabricated set of installed agents, for a stated application Qt."""
    def run(app_qt, installed_versions, arch="x86_64", app_arch=None):
        builds = [_build(tmp_path, v, arch=arch) for v in installed_versions]
        target = app_arch or arch
        monkeypatch.setattr(agent_registry, "installed", lambda: builds)
        monkeypatch.setattr(agent_registry, "detect_qt_version", lambda exe: app_qt)
        monkeypatch.setattr(agent_registry, "target_platform_tag", lambda exe: f"windows-{target}")
        return agent_registry.resolve("app.exe")
    return run


# ------------------------------------------------------------------ the exact match


def test_an_exact_match_wins(resolve_for):
    assert resolve_for("6.5", ["6.5", "6.7"]).qt == "6.5"


# ------------------------------------------------------------------ falling back downwards


def test_an_older_agent_is_offered_because_qt_accepts_it(resolve_for):
    """6.5 into a 6.7 host is fine: plugins are forward compatible within a major release."""
    assert resolve_for("6.7", ["6.5"]).qt == "6.5"


def test_the_newest_agent_at_or_below_the_application_is_chosen(resolve_for):
    assert resolve_for("6.7", ["6.2", "6.5"]).qt == "6.5"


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
    monkeypatch.setattr(agent_registry, "detect_qt_version", lambda exe: None)
    monkeypatch.setattr(agent_registry, "target_platform_tag", lambda exe: "windows-x86_64")
    with pytest.raises(AgentMismatchError) as excinfo:
        agent_registry.resolve(str(Path("app.exe")))
    assert "qt6.7-windows-x86_64-mingw" in str(excinfo.value)


# ------------------------------------------------------------------ the compiler has to match


@pytest.fixture
def resolve_compilers(tmp_path, monkeypatch):
    """Resolve for an application built with a stated toolchain, among agents of several."""
    def run(app_toolchain, compilers, qt="5.15", arch="x86"):
        builds = [_build(tmp_path, qt, compiler=c, arch=arch) for c in compilers]
        monkeypatch.setattr(agent_registry, "installed", lambda: builds)
        monkeypatch.setattr(agent_registry, "detect_qt_version", lambda exe: qt)
        monkeypatch.setattr(agent_registry, "target_platform_tag", lambda exe: f"windows-{arch}")
        monkeypatch.setattr(agent_registry, "_binary_toolchain", lambda exe: app_toolchain)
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


def test_only_the_wrong_compiler_is_a_refusal_that_says_so(resolve_compilers):
    with pytest.raises(AgentMismatchError) as excinfo:
        resolve_compilers("msvc", ["mingw"])
    text = str(excinfo.value)
    assert "another compiler" in text
    assert "qt5.15-windows-x86-mingw" in text


def test_an_unreadable_binary_keeps_the_old_behaviour(resolve_compilers):
    """No toolchain in the stamp means no compiler preference, not a refusal."""
    assert resolve_compilers(None, ["mingw"]).compiler == "mingw"


# ------------------------------------------------------------------ the advice names the agent


def _refusal(resolve_compilers, toolchain, qt="5.15", arch="x86"):
    with pytest.raises(AgentMismatchError) as excinfo:
        resolve_compilers(toolchain, [], qt=qt, arch=arch)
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

    def run(qt, toolchain, arch="x86_64", *flags, linkage="dynamic"):
        report = agent_registry.BinaryReport(path=app, qt_version=qt, linkage=linkage,
                                             toolchain=toolchain, arch=arch,
                                             reason="Qt is compiled into this binary")
        monkeypatch.setattr(agent_registry, "inspect_binary", lambda exe: report)
        monkeypatch.setattr(agent_registry, "target_platform_tag", lambda exe: f"windows-{arch}")

        def fake_install(tag, **kwargs):
            fetched.append(tag)
            qt_, plat, arch_, compiler = tag[2:].split("-")
            return _build(tmp_path / "cache", qt_, compiler=compiler, arch=arch_).root

        monkeypatch.setattr(agent_install, "install", fake_install)
        monkeypatch.setattr(agent_registry, "installed",
                            lambda: [_build(tmp_path / "cache", *t[2:].split("-")[::3],
                                            arch=t.split("-")[2]) for t in fetched])
        monkeypatch.setattr(agent_registry, "detect_qt_version", lambda exe: qt)
        monkeypatch.setattr(agent_registry, "_binary_toolchain", lambda exe: toolchain)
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
    assert install_for("6.7", "mingw", "x86_64", "--qt", "6.5") == (
        0, "qt6.5-windows-x86_64-mingw")
    assert install_for("6.5", "mingw", "x86_64", "--qt", "6.7") == (2, None)
    assert "newer Qt" in capsys.readouterr().out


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
