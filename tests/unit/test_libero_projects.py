"""What the Libero page objects may delete, and which processes they may end, without Libero.

The suites that write projects clear those of earlier runs first. The census once emptied its whole
folder, and somebody had one of the projects in it open in their own Libero.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import time
from pathlib import Path

import pytest

LIBERO_UI = Path(__file__).parents[1] / "e2e" / "libero" / "libero_ui.py"


@pytest.fixture
def libero_ui(monkeypatch):
    """The page objects, on a machine where one Libero has one project open."""
    spec = importlib.util.spec_from_file_location("libero_ui_for_unit_tests", LIBERO_UI)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)      # its dataclasses look it up there
    spec.loader.exec_module(module)

    titles = {11: [], 12: []}
    monkeypatch.setattr(module, "processes",
                        lambda: {11: (1, "Libero.exe"), 12: (1, "explorer.exe")})
    monkeypatch.setattr(module, "window_titles", lambda pid: titles[pid])
    module.shown_by_libero, module.shown_by_explorer = titles[11], titles[12]
    return module


def _projects(folder: Path, *names: str) -> None:
    for name in names:
        (folder / name / "component").mkdir(parents=True)
        (folder / name / f"{name}.prjx").write_text("made by an earlier run")


def test_old_projects_go_and_reports_stay(libero_ui, tmp_path):
    """A report is what a run of an hour leaves behind; a project is only in the way."""
    _projects(tmp_path, "cores_1", "cores_2")
    (tmp_path / "cores_1_cores.json").write_text("{}")

    libero_ui.clear_projects(tmp_path)

    assert [p.name for p in tmp_path.iterdir()] == ["cores_1_cores.json"]


def test_a_project_open_in_a_libero_stays(libero_ui, tmp_path):
    """Whoever opened it. Windows does not care about case in a path, and neither may this."""
    _projects(tmp_path, "cores_1", "cores_12")
    opened = str(tmp_path / "cores_12").upper()
    libero_ui.shown_by_libero.append(f"Libero - {opened}\\cores_12.prjx*")

    libero_ui.clear_projects(tmp_path)

    # cores_1 went: the name of the open project begins with it, and it is another project.
    assert [p.name for p in tmp_path.iterdir()] == ["cores_12"]
    assert (tmp_path / "cores_12" / "cores_12.prjx").exists()


def test_another_program_showing_the_folder_keeps_nothing(libero_ui, tmp_path):
    """The rule is about a project in use, not about a file manager standing in the folder."""
    _projects(tmp_path, "cores_1")
    libero_ui.shown_by_explorer.append(f"{tmp_path}\\cores_1\\component")

    libero_ui.clear_projects(tmp_path)

    assert not list(tmp_path.iterdir())


def test_the_folder_is_made_when_there_is_none(libero_ui, tmp_path):
    """The first run on a machine has nothing to clear."""
    libero_ui.clear_projects(tmp_path / "new" / "lqt_cores")
    assert (tmp_path / "new" / "lqt_cores").is_dir()


def test_only_what_this_run_started_is_a_child_of_its_libero(libero_ui, monkeypatch):
    """The children are killed, and Windows gives a dead parent's id to somebody else."""
    monkeypatch.setattr(libero_ui, "processes", lambda: {
        11: (1, "Libero.exe"),
        21: (11, "coreconfig.exe"),
        22: (11, "browser.exe"),         # its parent had the id 11 yesterday
        23: (12, "coreconfig.exe"),      # of another Libero
    })
    began = libero_ui._RUN_BEGAN
    monkeypatch.setattr(libero_ui, "started",
                        {21: began + 60, 22: began - 86400, 23: began + 60}.get)

    assert libero_ui.children(11) == {21: "coreconfig.exe"}


@pytest.mark.skipif(sys.platform != "win32", reason="asks Windows")
def test_windows_says_when_a_process_started(libero_ui):
    """Of this one: before now, and not in 1601."""
    assert time.time() - 86400 < libero_ui.started(os.getpid()) <= time.time()
    assert libero_ui.started(0) == 0, "one that may not be asked counts as nobody's child"
