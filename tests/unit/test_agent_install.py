"""Installing an agent from an archive.

Everything here runs against a zip built in a temp directory, so it needs no network and no Qt --
which is the point: the install path is the one piece of plumbing a user hits before anything else
works, and it should be provable without the thing it installs.
"""

import ctypes
import hashlib
import io
import os
import sys
import zipfile
from contextlib import contextmanager
from pathlib import Path

import pytest

from liberaqt import agent_install, agent_registry, cli
from liberaqt.agent_install import AgentInstallError, archive_name, install, resolve_base_url

TAG = "qt5.15-windows-x86_64-msvc2019"


def _archive(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, body in members.items():
            archive.writestr(name, body)
    return buffer.getvalue()


def _good_archive(key: bytes = b"liberaqt_5_15_64_msvc", prefix: str = "") -> bytes:
    return _archive({
        f"{prefix}plugins/generic/liberaqt.dll": b"..liberaqt.." + key + b"..",
        f"{prefix}licenses/NOTICE": b"what it uses",
    })


@pytest.fixture
def cache(tmp_path, monkeypatch):
    """Point the registry's cache at a temp directory."""
    monkeypatch.setattr(agent_registry, "cache_dir", lambda: tmp_path / "cache")
    monkeypatch.setattr(agent_registry, "search_paths", lambda: [tmp_path / "cache" / "agents"])
    return tmp_path


def _write(path, data):
    path.write_bytes(data)
    return str(path)


# ------------------------------------------------------------------ the happy path


def test_an_archive_is_unpacked_into_the_tagged_prefix(cache, tmp_path):
    source = _write(tmp_path / "a.zip", _good_archive())
    prefix = install(TAG, source=source)
    assert prefix == cache / "cache" / "agents" / TAG
    assert (prefix / "plugins" / "generic" / "liberaqt.dll").is_file()


def test_a_wrapping_top_level_directory_is_stripped(cache, tmp_path):
    """Release tooling usually wraps everything in one folder; that must not nest the prefix."""
    source = _write(tmp_path / "a.zip", _good_archive(prefix=f"{TAG}/"))
    prefix = install(TAG, source=source)
    assert (prefix / "plugins" / "generic" / "liberaqt.dll").is_file()


def test_reinstalling_replaces_what_was_there(cache, tmp_path):
    source = _write(tmp_path / "a.zip", _good_archive())
    install(TAG, source=source)
    stale = cache / "cache" / "agents" / TAG / "leftover.txt"
    stale.write_text("from the previous install")
    install(TAG, source=source)
    assert not stale.exists(), "a reinstall must not leave the old tree behind"


# ------------------------------------------------------------------ verification


def test_a_matching_checksum_is_accepted(cache, tmp_path):
    data = _good_archive()
    source = _write(tmp_path / "a.zip", data)
    (tmp_path / "a.zip.sha256").write_text(f"{hashlib.sha256(data).hexdigest()}  a.zip")
    assert install(TAG, source=source).is_dir()


def test_a_wrong_checksum_refuses_the_install(cache, tmp_path):
    source = _write(tmp_path / "a.zip", _good_archive())
    (tmp_path / "a.zip.sha256").write_text("0" * 64)
    with pytest.raises(AgentInstallError, match="checksum mismatch"):
        install(TAG, source=source)
    assert not (cache / "cache" / "agents" / TAG).exists()


def test_a_missing_checksum_is_not_fatal(cache, tmp_path):
    """Not every host publishes one, and refusing would push people around this entirely."""
    source = _write(tmp_path / "a.zip", _good_archive())
    assert install(TAG, source=source).is_dir()


def test_an_agent_without_its_abi_key_is_rejected(cache, tmp_path):
    """The failure this whole mechanism exists to prevent, caught at install time."""
    source = _write(tmp_path / "a.zip", _good_archive(key=b"nothing"))
    with pytest.raises(AgentInstallError, match="liberaqt_5_15_64_msvc"):
        install(TAG, source=source)


def test_an_archive_for_the_wrong_layout_is_rejected(cache, tmp_path):
    source = _write(tmp_path / "a.zip", _archive({"readme.txt": b"no plugin here"}))
    with pytest.raises(AgentInstallError, match="plugins/generic"):
        install(TAG, source=source)


def test_a_corrupt_archive_says_so(cache, tmp_path):
    source = _write(tmp_path / "a.zip", b"this is not a zip file")
    with pytest.raises(AgentInstallError, match="zip"):
        install(TAG, source=source)


def test_a_member_escaping_the_prefix_is_refused(cache, tmp_path):
    """An archive is remote input; `..` in a member name must not write outside the prefix."""
    source = _write(tmp_path / "a.zip", _archive({"../escaped.txt": b"nope"}))
    with pytest.raises(AgentInstallError, match="unsafe path"):
        install(TAG, source=source)


# ------------------------------------------------------------------ where it looks


def test_the_base_url_supplies_the_archive_name(cache, tmp_path, monkeypatch):
    (tmp_path / "host").mkdir()
    _write(tmp_path / "host" / archive_name(TAG), _good_archive())
    assert install(TAG, base_url=str(tmp_path / "host")).is_dir()


def test_the_environment_supplies_the_base_url(cache, tmp_path, monkeypatch):
    (tmp_path / "host").mkdir()
    _write(tmp_path / "host" / archive_name(TAG), _good_archive())
    monkeypatch.setenv("LIBERAQT_AGENT_BASE_URL", str(tmp_path / "host"))
    assert install(TAG).is_dir()


def test_an_unpublished_abi_says_how_to_build_it(cache, monkeypatch, tmp_path):
    """Not every ABI has a runner to build it on, so the default URL will 404 for some.

    The message has to name the way forward rather than just reporting an HTTP error: building
    from a local Qt kit is the answer for exactly the ABIs CI cannot publish.
    """
    # An empty local directory stands in for the releases page: nothing is published there.
    monkeypatch.setenv("LIBERAQT_AGENT_BASE_URL", str(tmp_path))
    with pytest.raises(AgentInstallError) as excinfo:
        install(TAG)
    text = str(excinfo.value)
    assert "liberaqt agents build" in text, "the message must name the way forward"
    assert TAG in text
    assert "LIBERAQT_AGENT_BASE_URL" in text


def test_the_default_location_is_the_public_releases_page(monkeypatch):
    """With nothing configured, an install should reach published builds rather than refuse."""
    monkeypatch.delenv("LIBERAQT_AGENT_BASE_URL", raising=False)
    assert resolve_base_url().startswith("https://github.com/sargis2000/LiberaQt/releases")


def test_the_environment_beats_the_default(monkeypatch):
    monkeypatch.setenv("LIBERAQT_AGENT_BASE_URL", "https://inside.example/agents/")
    assert resolve_base_url() == "https://inside.example/agents"


def test_an_explicit_base_url_beats_both(monkeypatch):
    monkeypatch.setenv("LIBERAQT_AGENT_BASE_URL", "https://inside.example/agents")
    assert resolve_base_url("https://other.example/x/") == "https://other.example/x"


def test_a_missing_archive_is_reported_not_swallowed(cache, tmp_path):
    with pytest.raises(AgentInstallError, match="could not read"):
        install(TAG, source=str(tmp_path / "nothing.zip"))


# ------------------------------------------------------------------ found by the QA pass


def test_a_refused_install_leaves_nothing_behind(cache, tmp_path):
    """Refused used to mean "raised" -- the bits stayed, stamped, and doctor vouched for them."""
    source = _write(tmp_path / "a.zip", _good_archive(key=b"liberaqt_6_7_64_gnu"))
    with pytest.raises(AgentInstallError):
        install(TAG, source=source)
    agents = cache / "cache" / "agents"
    assert not (agents / TAG).exists()
    assert agent_registry.installed() == [], "nothing refused may be visible to a launch"


def test_a_refused_reinstall_keeps_the_working_agent(cache, tmp_path):
    """The old prefix was removed before the new bits were checked, so refusing destroyed it."""
    good = _write(tmp_path / "good.zip", _good_archive())
    prefix = install(TAG, source=good)
    working = (prefix / "plugins" / "generic" / "liberaqt.dll").read_bytes()

    bad = _write(tmp_path / "bad.zip", _good_archive(key=b"liberaqt_6_7_64_gnu"))
    with pytest.raises(AgentInstallError):
        install(TAG, source=bad)

    assert (prefix / "plugins" / "generic" / "liberaqt.dll").read_bytes() == working


def test_a_refused_install_gets_no_provenance_stamp(cache, tmp_path):
    source = _write(tmp_path / "a.zip", _good_archive(key=b"nothing"))
    with pytest.raises(AgentInstallError):
        install(TAG, source=source)
    assert not (cache / "cache" / "agents" / TAG / agent_registry.MANIFEST_NAME).exists()


def test_no_staging_directory_is_left_behind(cache, tmp_path):
    source = _write(tmp_path / "a.zip", _good_archive(key=b"nothing"))
    with pytest.raises(AgentInstallError):
        install(TAG, source=source)
    install(TAG, source=_write(tmp_path / "b.zip", _good_archive()))
    leftovers = [p.name for p in (cache / "cache" / "agents").iterdir() if p.name.startswith(".")]
    assert not leftovers, f"staging left behind: {leftovers}"


def test_what_is_checked_is_what_was_unpacked(cache, tmp_path, monkeypatch):
    """A copy on LIBERAQT_AGENT_PATH with the same tag must not stand in for the new bits."""
    shadow = tmp_path / "mine" / TAG / "plugins" / "generic"
    shadow.mkdir(parents=True)
    (shadow / "liberaqt.dll").write_bytes(b"..liberaqt_5_15_64_msvc..")
    monkeypatch.setattr(agent_registry, "search_paths",
                        lambda: [tmp_path / "mine", cache / "cache" / "agents"])

    source = _write(tmp_path / "a.zip", _good_archive(key=b"nothing"))
    with pytest.raises(AgentInstallError, match="does not carry"):
        install(TAG, source=source)


@pytest.mark.parametrize("tag", [
    "../../pwned",
    "qt6.7-windows-x86_64-mingw/../../pwned",
    "qt6.7-windows-x86_64-..",
    "..",
    "not-a-tag",
    r"qt6.7-windows-x86_64-mingw\..\x",
])
def test_a_tag_that_is_not_tag_shaped_is_refused(cache, tmp_path, tag):
    """The tag becomes a directory name; `--tag ../../pwned` unpacked outside the cache."""
    source = _write(tmp_path / "a.zip", _good_archive())
    with pytest.raises(AgentInstallError, match="not a build tag"):
        install(tag, source=source)
    assert not (tmp_path / "pwned").exists()


def test_a_real_tag_with_a_hyphenated_compiler_is_accepted(cache):
    from liberaqt.agent_install import install_prefix

    tag = "qt6.7-windows-x86_64-llvm-mingw"
    assert install_prefix(tag).name == tag


def test_a_checksum_that_is_not_a_checksum_says_so(cache, tmp_path):
    """An HTML error page served as .sha256 used to read as "the download is corrupt"."""
    source = _write(tmp_path / "a.zip", _good_archive())
    (tmp_path / "a.zip.sha256").write_text("<!DOCTYPE html><title>Not Found</title>")
    with pytest.raises(AgentInstallError, match="not a sha256 checksum"):
        install(TAG, source=source)


def test_a_mislabelled_manifest_is_refused(cache, tmp_path):
    archive = _archive({
        "plugins/generic/liberaqt.dll": b"..liberaqt_5_15_64_msvc..",
        "liberaqt-agent.json": b'{"schema": 1, "plugin_key": "liberaqt_6_7_64_gnu"}',
    })
    with pytest.raises(AgentInstallError, match="manifest for liberaqt_6_7_64_gnu"):
        install(TAG, source=_write(tmp_path / "a.zip", archive))


# ------------------------------------------------------------------ while a program uses the agent

only_windows = pytest.mark.skipif(sys.platform != "win32",
                                  reason="only Windows refuses to delete a loaded library")


def _real_archive(mark: bytes) -> bytes:
    """An agent whose library Windows can really load: one of its own, with the key added."""
    library = Path(os.environ["SystemRoot"], "System32", "version.dll").read_bytes()
    return _archive({
        "licenses/NOTICE": mark,
        "plugins/generic/liberaqt.dll": library + b"liberaqt_5_15_64_msvc" + mark,
    })


@contextmanager
def _in_use(prefix):
    """Have the installed library loaded, as an application under test has it."""
    from _ctypes import FreeLibrary

    library = ctypes.WinDLL(str(prefix / "plugins" / "generic" / "liberaqt.dll"))
    try:
        yield
    finally:
        FreeLibrary(library._handle)


def _files(prefix) -> dict[str, bytes]:
    return {path.relative_to(prefix).as_posix(): path.read_bytes()
            for path in prefix.rglob("*") if path.is_file()}


@only_windows
def test_an_agent_in_use_is_replaced_whole(cache, tmp_path):
    """Deleting the old one stopped at the loaded library: half an agent, and a traceback."""
    new = _write(tmp_path / "new.zip", _real_archive(b"new"))
    prefix = install(TAG, source=_write(tmp_path / "old.zip", _real_archive(b"old")))
    with _in_use(prefix):
        assert install(TAG, source=new) == prefix
        assert all(body.endswith(b"new") for name, body in _files(prefix).items()
                   if name != agent_registry.MANIFEST_NAME)
        assert [str(build) for build in agent_registry.installed()] == [TAG]

    # What could not be deleted while it was loaded goes with the next install.
    install(TAG, source=new)
    assert [path.name for path in prefix.parent.iterdir()] == [TAG]


@only_windows
def test_an_agent_in_use_can_be_removed(cache, tmp_path, capsys):
    prefix = install(TAG, source=_write(tmp_path / "a.zip", _real_archive(b"old")))
    with _in_use(prefix):
        assert cli.main(["agents", "remove", TAG]) == 0
        assert not prefix.exists() and agent_registry.installed() == []


@pytest.mark.parametrize("command", ["install", "remove"])
def test_an_agent_that_cannot_be_moved_is_left_whole(cache, tmp_path, monkeypatch, capsys, command):
    """A file of it that is open, in an editor or a scanner, stops the rename on Windows."""
    source = _write(tmp_path / "a.zip", _good_archive())
    prefix = install(TAG, source=source)
    before = _files(prefix)

    def refuse(old, new):
        raise PermissionError(13, "Permission denied", str(old))

    monkeypatch.setattr(agent_install.os, "rename", refuse)
    arguments = [TAG] if command == "remove" else ["--tag", TAG, "--from", source]
    assert cli.main(["agents", command, *arguments]) != 0
    said = "".join(capsys.readouterr())
    assert "Permission denied" in said and "Nothing was changed" in said
    assert _files(prefix) == before
    assert [path.name for path in prefix.parent.iterdir()] == [TAG]


def test_the_old_agent_comes_back_when_the_new_one_cannot_be_written(cache, tmp_path, monkeypatch):
    source = _write(tmp_path / "a.zip", _good_archive())
    prefix = install(TAG, source=source)
    before = _files(prefix)
    rename, refused = os.rename, []

    def once_refused(old, new):
        if Path(new) == prefix and not refused:
            refused.append(old)
            raise PermissionError(13, "Permission denied", str(old))
        rename(old, new)

    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(agent_install.os, "rename", once_refused)
    monkeypatch.setattr(agent_install.shutil, "copytree", full)
    with pytest.raises(AgentInstallError, match="No space left"):
        install(TAG, source=source)
    assert refused and _files(prefix) == before


def test_only_the_cache_is_removed_from(cache, tmp_path, monkeypatch, capsys):
    """A folder on LIBERAQT_AGENT_PATH is the user's; remove took the first copy it found there."""
    mine = tmp_path / "mine" / TAG
    (mine / "plugins" / "generic").mkdir(parents=True)
    (mine / "plugins" / "generic" / "liberaqt.dll").write_bytes(b"..liberaqt_5_15_64_msvc..")
    monkeypatch.setattr(agent_registry, "search_paths",
                        lambda: [tmp_path / "mine", cache / "cache" / "agents"])
    cached = install(TAG, source=_write(tmp_path / "a.zip", _good_archive()))

    assert cli.main(["agents", "remove", TAG]) == 0
    assert mine.is_dir() and not cached.exists()
    assert cli.main(["agents", "remove", TAG]) == 1
    assert mine.is_dir() and str(tmp_path / "mine") in capsys.readouterr().out
