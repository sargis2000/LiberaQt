"""What has to be right about a release, found out before one is made rather than after.

PyPI takes a version once, and GitHub shows whatever a release was published with. So these pin the
parts that nobody looks at until they are public: which agents a client downloads, what the page of
a release says, which version the documentation tells people to install, and that the command line
explains itself.
"""

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest
from packaging.version import Version

import liberaqt
from liberaqt import LiberaQt, agent_install, agent_registry, cli, launcher

ROOT = Path(__file__).resolve().parents[2]
RELEASES = "https://github.com/sargis2000/LiberaQt/releases"


# ------------------------------------------------------------------ which agents a client downloads


@pytest.mark.parametrize("version, tag", [
    ("0.1.0", "v0.1.0"), ("1.12.3", "v1.12.3"), ("0.1.0.dev10", "v0.1.0-dev.10"),
    ("0.2.0a1", "v0.2.0-alpha.1"), ("0.2.0b2", "v0.2.0-beta.2"), ("0.2.0rc1", "v0.2.0-rc.1"),
])
def test_a_released_version_names_the_tag_it_came_from(version, tag):
    assert agent_install.release_tag(version) == tag
    assert Version(tag) == Version(version), "the build reads the tag back as another version"


@pytest.mark.parametrize("version", ["0.0", "0.1.0+gbaf91ac", "0.1.0.dev10+gbaf91ac",
                                     "0.1.0.dev10+gbaf91ac.d20261231", "0.1.0.post1", "0.1", ""])
def test_a_version_nobody_released_names_no_tag(version):
    assert agent_install.release_tag(version) == ""


@pytest.mark.parametrize("version, where", [
    ("0.1.0", f"{RELEASES}/download/v0.1.0"),
    ("0.2.0.dev1", f"{RELEASES}/download/v0.2.0-dev.1"),
    ("0.1.0+gbaf91ac", f"{RELEASES}/latest/download"),      # installed from a commit
    ("0.0", f"{RELEASES}/latest/download"),                 # sources without a version
])
def test_a_client_downloads_the_agents_of_its_own_release(monkeypatch, version, where):
    """It took the newest ones, so a development version reached everybody who had not asked."""
    monkeypatch.delenv(agent_install.BASE_URL_ENV, raising=False)
    monkeypatch.setattr(liberaqt, "__version__", version)
    assert agent_install.resolve_base_url() == where


# --------------------------------------------------------------- what is said of older agents


def _install(cache, tag, key, **manifest):
    prefix = cache / "agents" / tag
    (prefix / "plugins" / "generic").mkdir(parents=True)
    (prefix / "plugins" / "generic" / "liberaqt.dll").write_bytes(b".." + key + b"..")
    (prefix / agent_registry.MANIFEST_NAME).write_text(json.dumps({"schema": 1, **manifest}))


@pytest.fixture
def agents(tmp_path, monkeypatch):
    """Three installed agents: from an older release, from this one, and built here."""
    cache = tmp_path / "cache"
    monkeypatch.setenv("LIBERAQT_CACHE", str(cache))
    monkeypatch.delenv("LIBERAQT_AGENT_PATH", raising=False)
    _install(cache, "qt5.15-windows-x86-msvc2019", b"liberaqt_5_15_32_msvc",
             revision="v0.1.0-dev.9", archive_sha256="a" * 64)
    _install(cache, "qt6.5-windows-x86_64-mingw", b"liberaqt_6_5_64_gnu",
             revision="v0.1.0", archive_sha256="b" * 64)
    _install(cache, "qt6.7-windows-x86_64-mingw", b"liberaqt_6_7_64_gnu",
             revision="v0.0.9-3-gabc")


def test_doctor_names_an_agent_that_came_with_another_release(agents, monkeypatch, capsys):
    """Upgrading the package leaves the agents as they are, and so every mistake fixed in them."""
    monkeypatch.setattr(cli, "__version__", "0.1.0")
    assert cli.main(["doctor"]) == 0
    out = capsys.readouterr().out
    marked = [line.split()[1] for line in out.splitlines() if "[from " in line]
    assert marked == ["qt5.15-windows-x86-msvc2019"], out
    assert "[from v0.1.0-dev.9]" in out
    assert "\n  liberaqt agents update\n" in out, "on a line of its own, so that it can be copied"


def test_doctor_believes_the_address_an_agent_came_from(tmp_path, monkeypatch, capsys):
    """A commit that was a candidate first has two tags, and git may stamp the agent with either."""
    monkeypatch.setenv("LIBERAQT_CACHE", str(tmp_path))
    monkeypatch.delenv("LIBERAQT_AGENT_PATH", raising=False)
    monkeypatch.setattr(cli, "__version__", "0.1.0")
    _install(tmp_path, "qt6.7-windows-x86_64-mingw", b"liberaqt_6_7_64_gnu",
             revision="v0.1.0-rc.1", archive_sha256="a" * 64,
             source=f"{agent_install.RELEASES_URL}/download/v0.1.0/qt6.7-windows-x86_64-mingw.zip")
    assert cli.main(["doctor"]) == 0
    assert "[from " not in capsys.readouterr().out


def test_doctor_has_nothing_to_compare_when_the_client_was_never_released(agents, monkeypatch,
                                                                         capsys):
    monkeypatch.setattr(cli, "__version__", "0.1.0.dev10+gbaf91ac")
    assert cli.main(["doctor"]) == 0
    assert "[from " not in capsys.readouterr().out


@pytest.mark.parametrize("version, tag, said", [
    ("0.1.0", "qt5.15-windows-x86-msvc2019", True),
    ("0.1.0", "qt6.5-windows-x86_64-mingw", False),             # of the same release
    ("0.1.0", "qt6.7-windows-x86_64-mingw", False),             # built here
    ("0.1.0+gbaf91ac", "qt5.15-windows-x86-msvc2019", False),   # a client that nobody released
])
def test_a_launch_warns_of_an_agent_that_came_with_another_release(agents, monkeypatch, recwarn,
                                                                   version, tag, said):
    """Only doctor did, and whoever upgrades the package runs the tests first."""
    build = next(b for b in agent_registry.installed() if str(b) == tag)
    monkeypatch.setattr(liberaqt, "__version__", version)
    monkeypatch.setattr(agent_registry, "resolve", lambda *args, **options: build)
    monkeypatch.setattr(launcher, "build_environment", lambda *args: 1 / 0)     # far enough
    with LiberaQt() as lq, pytest.raises(ZeroDivisionError):
        lq.launch(sys.executable)
    if not said:
        assert not recwarn.list
        return
    warning = recwarn.pop(UserWarning)
    assert str(warning.message) == (
        "the agent qt5.15-windows-x86-msvc2019 came with v0.1.0-dev.9, and this client with v0.1.0."
        " They are only tested together: run `liberaqt agents update`")
    assert warning.filename == __file__, "it points at the line that launched the application"


# ------------------------------------------------------------------ the page of a release


def _script():
    spec = importlib.util.spec_from_file_location(
        "release_notes", ROOT / ".github" / "scripts" / "release_notes.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CHANGELOG = """# Changelog

## 0.3.0 (not released yet)

- What comes next.

## 0.2.0 (2027-01-31)

- **New:** a thing, see [the guide](https://example.org/guide/).

## 0.1.0 (2027-01-02)

The first one.
"""


@pytest.fixture
def notes(tmp_path, monkeypatch, capsys):
    """Runs the script on a small documentation of its own: (exit status, printed, complained)."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "plugins").mkdir()
    (tmp_path / "agent").mkdir()
    (tmp_path / "agent" / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.16)\n"
        "project(liberaqt_agent LANGUAGES CXX VERSION 0.2.0)\n")
    (tmp_path / "README.md").write_text('pip install "liberaqt[yaml]"\n')
    (tmp_path / "docs" / "ci.md").write_text('pip install "liberaqt[yaml]==0.2.0"\n')
    (tmp_path / "docs" / "CHANGELOG.md").write_text(CHANGELOG)
    monkeypatch.chdir(tmp_path)

    def run(tag, changelog=None):
        if changelog is not None:
            (tmp_path / "docs" / "CHANGELOG.md").write_text(changelog)
        monkeypatch.setattr(sys, "argv", ["release_notes.py", tag])
        status = _script().main()
        return (status, *capsys.readouterr())
    return run


def test_a_final_release_shows_its_section_and_how_to_install_it(notes):
    status, text, _ = notes("v0.2.0")
    assert status == 0
    assert "a thing, see [the guide]" in text and 'pip install "liberaqt[yaml]==0.2.0"' in text
    assert "The first one." not in text and "What comes next." not in text


@pytest.mark.parametrize("tag, changelog, complaint", [
    ("v0.4.0", None, "no section '## 0.4.0"),
    ("v0.3.0", None, "'not released yet' for 0.3.0"),
    ("v0.1.0", None, "docs/ci.md: still says to install 0.2.0"),
    ("v0.1.0", None, "agent/CMakeLists.txt: the agent calls itself 0.2.0"),
    ("v0.2.0", CHANGELOG.replace("https://example.org/", ""), "the link to guide/"),
    ("0.2.0", None, "is no release tag"),
])
def test_a_final_release_is_refused_until_it_is_described(notes, tag, changelog, complaint):
    status, text, problems = notes(tag, changelog)
    assert status == 1 and complaint in problems
    assert text == "", "a refused release must not look as if it had notes"


def test_a_development_version_needs_no_day_and_says_what_it_is(notes):
    status, text, _ = notes("v0.3.0-dev.2")
    assert status == 0
    assert "development version" in text and "==0.3.0.dev2" in text and "What comes next." in text
    assert notes("v0.9.0-rc.1")[0] == 0, "nothing is written about it yet, which is no mistake"


def test_the_page_of_a_release_ends_no_line_within_a_sentence(notes):
    """GitHub ends one there wherever the text does, and the changelog is wrapped like any file."""
    _, text, _ = notes("v0.2.0", """# Changelog

## 0.2.0 (2027-01-31)

One sentence
over two lines.

### New

- **A thing**, see
  [the guide](https://example.org/guide/).
- Another one
  1. with a step
     of its own

| It was | It is |
|---|---|
| `a` | `b` |

```
first
second
```
And a word
after it.
""")
    assert text.startswith("""One sentence over two lines.

### New

- **A thing**, see [the guide](https://example.org/guide/).
- Another one
  1. with a step of its own

| It was | It is |
|---|---|
| `a` | `b` |

```
first
second
```
And a word after it.

## Install it

```
pip install "liberaqt[yaml]==0.2.0"
liberaqt agents install path/to/your-app
```

The files below are the agents, one for each""")


def test_the_changelog_loses_nothing_when_its_lines_are_joined():
    text = (ROOT / "docs" / "CHANGELOG.md").read_text(encoding="utf-8")
    joined = _script().unwrap(text)
    assert joined.split() == text.split() and joined.count("\n") < text.count("\n")
    assert _script().unwrap(joined) == joined


def test_the_pages_all_name_one_version(monkeypatch):
    """The install page and the CI guide are changed by hand for each release, and can drift."""
    monkeypatch.chdir(ROOT)
    pins = _script().pins()
    assert len(pins) == 1, pins


def test_the_changelog_is_in_order(monkeypatch):
    monkeypatch.chdir(ROOT)
    text = (ROOT / "docs" / "CHANGELOG.md").read_text(encoding="utf-8")
    versions = [Version(number) for number in _script().sections(text)]
    assert versions and versions == sorted(versions, reverse=True)
    # A heading the script does not understand would be left out of its release without a word.
    assert len(re.findall(r"^## ", text, re.MULTILINE)) == len(versions)


# ------------------------------------------------------------------ the command line


def _undocumented(parser, name="liberaqt"):
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            described = {choice.dest for choice in action._choices_actions}
            for command, sub in action.choices.items():
                if command not in described:
                    yield f"{name} {command}"
                yield from _undocumented(sub, f"{name} {command}")
        elif action.help is None:
            yield f"{name} {'/'.join(action.option_strings) or action.dest}"


def test_every_command_and_option_has_a_help_text():
    assert list(_undocumented(cli.build_parser())) == []


def test_the_guide_describes_every_command_and_no_other():
    """``record`` was offered by the command line and described there, and could only fail."""
    page = (ROOT / "docs" / "guide" / "cli.md").read_text(encoding="utf-8")
    commands = next(a for a in cli.build_parser()._actions
                    if isinstance(a, argparse._SubParsersAction)).choices
    assert set(re.findall(r"^## ([a-z]+)$", page, re.MULTILINE)) == set(commands)
