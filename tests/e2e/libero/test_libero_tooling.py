"""The tools around the library, run against Libero: doctor, inspect, and the pytest plugin.

Each one is run the way a user runs it -- the ``liberaqt`` command in a subprocess, the plugin in
an inner pytest session pointed at Libero with ``--liberaqt-exe`` -- because each had only ever
met Qt's own tools, and two of them failed on Libero the first time they met it:

* **inspect gave up on a busy application.** It waited 5 s for idle after launching, and Libero
  is busy for longer than that while it starts: "UI did not become idle within 5000 ms", nothing
  inspected. It now waits ``--timeout`` (60 s) and inspects a still-busy application anyway.
* **inspect died on, or silently skipped, a window that closed.** Libero opens with a splash
  screen and then an update prompt. A window read after it closed ended ``--validate`` as stale,
  and a listing whose every window had closed printed nothing and exited 0. Windows that close
  are now skipped, the list is read again, and a listing that shows nothing exits 1.

What is on screen right after launch varies between runs -- splash, roll effect, prompt -- so
these assert what each tool must do whatever it finds, not which window it found.
"""

from __future__ import annotations

import glob
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from liberaqt.session import ObjectMap

pytest_plugins = ["pytester"]

LIBERO_GLOB = "C:/Microchip/Libero_SoC_*/Libero_SoC/Designer/bin/libero.exe"
OBJECTS = Path(__file__).with_name("objects.yaml")

#: The user's profile as it is before pytester points HOME and USERPROFILE at an empty folder.
#: Libero started with no profile blocks its GUI thread for minutes -- measured: every command
#: timed out for over 110 s -- which a user's own suite never meets.
REAL_PROFILE = {key: os.environ[key] for key in ("USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA")
                if key in os.environ}


@pytest.fixture(scope="module", autouse=True)
def _asked_for_by_path(request):
    """Refuse to launch Libero unless the live-suite gate let this file through."""
    consented = getattr(request.config, "_liberaqt_live_consent", frozenset())
    if Path(request.node.path).resolve() not in consented:
        pytest.skip("Libero runs only when asked for by path: pytest tests/e2e/libero")


@pytest.fixture(scope="module")
def libero_exe() -> str:
    found = sorted(glob.glob(LIBERO_GLOB))
    if not found:
        pytest.skip("Libero is not installed")
    return found[-1]


def _cli(*args: str, timeout: float = 300.0) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "liberaqt.cli", *args], capture_output=True,
                          text=True, timeout=timeout)


def test_doctor_names_the_agent_libero_needs(libero_exe):
    result = _cli("doctor", libero_exe, timeout=60.0)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "detected Qt: 5.15, msvc, x86" in result.stdout
    assert "matching agent: qt5.15-windows-x86-msvc2019" in result.stdout


def test_inspect_validates_the_object_map_to_the_end(libero_exe):
    started = time.monotonic()
    result = _cli("inspect", libero_exe, "--validate", str(OBJECTS))
    entries = len(list(ObjectMap.load(str(OBJECTS)).items()))
    assert result.returncode in (0, 1), result.stdout + result.stderr
    assert "error:" not in result.stdout + result.stderr, result.stderr
    assert f"/{entries} entries resolve uniquely" in result.stdout, result.stdout[-500:]
    assert time.monotonic() - started < 240.0


def test_inspect_shows_a_window_and_exits(libero_exe):
    started = time.monotonic()
    result = _cli("inspect", libero_exe, "--depth", "2")
    assert result.returncode == 0, result.stdout[-500:] + result.stderr
    assert "=== <Window" in result.stdout
    # A window with children gets a selector table; a splash screen has none, and says so.
    assert "objects:" in result.stdout, result.stdout[-500:]
    assert time.monotonic() - started < 240.0


INNER = '''
import pytest
from liberaqt.waits import wait_until


def test_the_fixture_launches_libero(app_session):
    assert app_session.qt_version.startswith("5.15")
    wait_until(lambda: app_session.windows, timeout=60.0, description="a Libero window")


def test_a_failure_leaves_its_evidence(app_session):
    wait_until(lambda: app_session.windows, timeout=60.0, description="a Libero window")
    assert False, "deliberate, to make the plugin write its diagnostics"
'''


def test_the_pytest_plugin_drives_libero_and_keeps_the_evidence(pytester, libero_exe,
                                                                monkeypatch):
    """The plugin in an inner session, as a user's own suite would run it.

    Its fixtures launch Libero, and a failure writes a picture of each window and the protocol
    history to liberaqt-trace/, named after the test. How many windows there are is chance, so soon
    after the start: once it was a menu rolling open beside the "Information" question.
    """
    for key, value in REAL_PROFILE.items():
        monkeypatch.setenv(key, value)
    pytester.makeini("[pytest]\n")        # the run's root -- and its trace folder -- is here
    pytester.makepyfile(test_inner=INNER)
    result = pytester.runpytest_subprocess(f"--liberaqt-exe={libero_exe}", "-p", "no:cacheprovider",
                                           timeout=300)
    result.assert_outcomes(passed=1, failed=1)
    trace = pytester.path / "liberaqt-trace"
    stem = "test_inner.py_test_a_failure_leaves_its_evidence"
    assert (trace / f"{stem}.jsonl").stat().st_size > 0, sorted(p.name for p in trace.iterdir())
    pictures = sorted(trace.glob(f"{stem}*.png"))
    assert pictures, sorted(p.name for p in trace.iterdir())
    assert all(p.read_bytes().startswith(b"\x89PNG") for p in pictures), pictures
