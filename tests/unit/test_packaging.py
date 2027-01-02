"""What a release depends on and nothing else here would notice until the day of one.

CI builds the package and checks its contents (``.github/scripts/check_dist.py``). These are the
parts that need no build: where the version comes from, a README that also has to work as PyPI's
page, the names PyPI knows the upload by, and the version numbers written into the documentation.
"""

from __future__ import annotations

import importlib.metadata
import re
import subprocess
import sys
from pathlib import Path

import pytest
from packaging.version import Version

import liberaqt
from liberaqt import agent_build

ROOT = Path(__file__).resolve().parents[2]


def test_the_version_is_the_installed_packages():
    assert liberaqt.__version__ == importlib.metadata.version("liberaqt")


def test_a_source_tree_that_was_never_installed_still_has_a_version(monkeypatch):
    def not_installed(name):
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "version", not_installed)
    assert liberaqt._installed_version() == "0.0"


def test_the_command_is_there_without_its_folder_on_the_path():
    """Where pip puts it, the shell may not look, and pip only warns of that."""
    done = subprocess.run([sys.executable, "-m", "liberaqt", "--version"], text=True,
                          capture_output=True, timeout=60)
    assert done.stdout.split() == ["liberaqt", liberaqt.__version__], done.stderr


def test_every_readme_link_works_on_pypi():
    """PyPI shows the README as the project's page, where a path into the repository is dead."""
    text = (ROOT / "README.md").read_text("utf-8")
    targets = re.findall(r"\]\(([^)\s]+)", text)
    assert targets, "no links found; has the README changed format?"
    assert [t for t in targets if not t.startswith(("https://", "#"))] == []


def test_the_upload_has_the_names_pypi_trusts():
    """PyPI accepts an upload from this file and this environment, and refuses any other.

    Both are written down in the project's settings on PyPI, so a rename here would be found out by
    the next release. PyPI also refuses a job that runs inside a reusable workflow.
    """
    yaml = pytest.importorskip("yaml")
    path = ROOT / ".github" / "workflows" / "release.yml"
    workflow = yaml.safe_load(path.read_text("utf-8"))
    upload = workflow["jobs"]["upload"]
    assert upload["environment"]["name"] == "pypi"
    assert upload["permissions"] == {"id-token": "write"}
    assert any(step.get("uses", "").startswith("pypa/gh-action-pypi-publish@")
               for step in upload["steps"])
    assert set(workflow[True]) == {"workflow_dispatch"}     # YAML 1.1 reads the key `on` as True
    assert "gh workflow run release.yml" in (path.parent / "ci.yml").read_text("utf-8")


def test_what_others_wrote_runs_by_commit_and_may_only_read():
    """Who may have a hand in what users download.

    A tag or a branch of an action can be moved by whoever holds it. And a job may do what its
    token allows, with every tool and package that it installs at work in it.
    """
    yaml = pytest.importorskip("yaml")
    workflows = list((ROOT / ".github" / "workflows").glob("*.yml"))
    assert workflows
    for path in workflows:
        workflow = yaml.safe_load(path.read_text("utf-8"))
        assert workflow.get("permissions") == {"contents": "read"}, path.name
        for step in (step for job in workflow["jobs"].values() for step in job["steps"]):
            action, _, version = step.get("uses", "").partition("@")
            if action and not action.startswith("actions/"):
                assert re.fullmatch("[0-9a-f]{40}", version), f"{path.name}: {step['uses']}"
            if action == "actions/checkout":
                assert step.get("with", {}).get("persist-credentials") is False, path.name


def test_nothing_private_is_in_the_repository():
    """The repository is public, and so is every version of a file, for good.

    A path into somebody's home folder, which a pasted output brings along, names a person. The
    others open something. GitHub stops most tokens as they are pushed, and such a path never.
    """
    listed = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                            cwd=ROOT, capture_output=True)
    if listed.returncode:
        pytest.skip("not a checkout of the repository")
    private = re.compile(
        rb"[\\/](?:Users|home)[\\/]+(?!(?:Public|you|user|runner)\b)[A-Za-z][\w.-]*"
        rb"|-----BEGIN [A-Z ]*PRIVATE KEY"
        rb"|\b(?:gh[opsru]_|github_pat_|pypi-Ag|sk-ant-|xox[abp]-|AKIA)[\w-]{16}")
    files = [ROOT / name for name in listed.stdout.decode().split("\0") if name]
    found = [f"{path.relative_to(ROOT)}: {hit.group().decode()}" for path in files if path.is_file()
             for hit in private.finditer(path.read_bytes())]
    assert found == []


def test_the_documentation_pins_one_release():
    """The package and the agent archives are pinned by hand, on two pages and spelled two ways."""
    text = "\n".join(page.read_text("utf-8") for page in (ROOT / "docs").rglob("*.md"))
    packages = re.findall(r"liberaqt\[yaml\]==([\w.]+\w)", text)
    tags = re.findall(r"releases/download/(v[\w.-]+\w)", text)
    assert packages and tags, "no pins found; have the pages changed how they install?"
    assert len({Version(pin) for pin in [*packages, *tags]}) == 1, [*packages, *tags]


def test_a_build_without_the_sources_says_where_to_get_them(tmp_path, monkeypatch):
    """Everyone who installed from PyPI is in this position."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(agent_build, "__file__", str(tmp_path / "lib/liberaqt/agent_build.py"))
    with pytest.raises(agent_build.AgentBuildError, match="github.com/sargis2000/LiberaQt"):
        agent_build.source_dir()
