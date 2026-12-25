"""The agent's source hash: what CMake stamps into a build, and what the live suites compare it to.

Two implementations must agree byte for byte -- ``agent/cmake/source_hash.cmake`` at configure
time and ``liberaqt.agent_build.source_hash`` in the checkout -- or every agent would be reported
as built from other sources. The first draft of the CMake half globbed nothing when handed a
relative directory and hashed ``CMakeLists.txt`` alone; only running both caught it.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from liberaqt.agent_build import source_hash

ROOT = Path(__file__).resolve().parents[2]
AGENT = ROOT / "agent"
SCRIPT = AGENT / "cmake" / "source_hash.cmake"

#: Content CMake could plausibly mangle: list separators, variable syntax, brackets, backslashes.
AWKWARD = 'auto s = QStringLiteral("a;b;${NOT_A_VAR}[[x]]\\\\n\\t");  // ;; \\\n#if X\n'


def _tree(root: Path, newline: str = "\n") -> Path:
    (root / "src").mkdir(parents=True)
    (root / "cmake").mkdir()
    (root / "CMakeLists.txt").write_bytes(f"project(x){newline}".encode())
    (root / "src" / "a.cpp").write_bytes(AWKWARD.replace("\n", newline).encode())
    (root / "src" / "b.h").write_bytes(f"#pragma once{newline}".encode())
    (root / "cmake" / "x.cmake").write_bytes(f"set(A 1){newline}".encode())
    return root


def _cmake_hash(agent: Path | str, cwd: Path | None = None) -> str:
    done = subprocess.run(["cmake", f"-DAGENT_DIR={agent}", "-P", str(SCRIPT)], cwd=cwd,
                          capture_output=True, text=True, timeout=60, check=True)
    return (done.stdout + done.stderr).strip().splitlines()[-1]


def test_line_endings_do_not_change_the_hash(tmp_path):
    assert source_hash(_tree(tmp_path / "lf")) == source_hash(_tree(tmp_path / "crlf", "\r\n"))


def test_content_and_names_change_the_hash(tmp_path):
    agent = _tree(tmp_path / "a")
    before = source_hash(agent)
    (agent / "src" / "b.h").write_text("#pragma once\n// edited\n")
    edited = source_hash(agent)
    (agent / "src" / "b.h").rename(agent / "src" / "c.h")
    assert len({before, edited, source_hash(agent)}) == 3


def test_files_outside_the_hashed_set_do_not_count(tmp_path):
    agent = _tree(tmp_path / "a")
    before = source_hash(agent)
    (agent / "CMakePresets.json").write_text("{}")
    (agent / "preload").mkdir()
    (agent / "preload" / "README.md").write_text("x")
    assert source_hash(agent) == before


@pytest.mark.skipif(shutil.which("cmake") is None, reason="needs cmake on PATH")
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_cmake_and_python_agree_on_awkward_content(tmp_path, newline):
    agent = _tree(tmp_path / "a", newline)
    assert _cmake_hash(agent) == source_hash(agent)


@pytest.mark.skipif(shutil.which("cmake") is None, reason="needs cmake on PATH")
def test_cmake_and_python_agree_on_the_real_agent():
    assert _cmake_hash(AGENT) == source_hash(AGENT)


@pytest.mark.skipif(shutil.which("cmake") is None, reason="needs cmake on PATH")
def test_cmake_accepts_a_relative_agent_directory():
    assert _cmake_hash("agent", cwd=ROOT) == source_hash(AGENT)


def test_the_manifest_template_carries_the_hash():
    assert '"source_hash": "@LIBERAQT_SOURCE_HASH@"' in (
        AGENT / "src" / "liberaqt_agent.json.in").read_text("utf-8")
