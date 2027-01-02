"""Every IP core in Libero's Catalog: downloaded, instantiated, promoted, and generated.

One project, one SmartDesign, then a loop over every core the Catalog lists, each driven through
Libero's own UI by the page objects in ``libero_ui.py``:

1. **download** it from its context menu if it is not in the vault yet -- only when
   ``LIBERAQT_LIBERO_DOWNLOAD=1`` asks for it; otherwise such a core is skipped and listed;
2. **instantiate** it -- "Instantiate in top_sd", the component name accepted, OK pressed in its
   configurator -- which generates the core's component (its manifest must appear) and puts an
   instance on the canvas (read back out of NLview);
3. **promote** every pin of the instance to the top level -- Ctrl+click them all, then Promote to
   Top Level from one -- and check a top-level port exists for each;
4. **generate** the SmartDesign, and check Libero says it succeeded and rewrote the manifest;
5. **delete** the instance and its ports from the canvas, so the next core starts from an empty
   design.

Step 5 runs whatever happened to the others: a failed core left on the canvas would fail every
later generation with it. **If Libero exits** -- it is a 32-bit process, and a long session of
generations can exhaust it -- the test relaunches it with a fresh project and retries that core
once; every exit is reported with the core it happened on and the memory Libero had used, which
is recorded after every core. A core's failure is recorded and the loop moves on, because the point
is the census -- **one bad core does not stop the loop**. Every core gets a row: pass, fail with
the step and the root cause, or unsupported with the reason; a core the Catalog lists twice (once
per repository, until a download merges them) runs once and is recorded as a duplicate. The rows
are written to ``<project dir>/<project>_cores.json`` after every core, so an interrupted run
leaves its evidence, and the test fails at the end with one table of everything that failed.

**Unsupported, unlicensed and slow are not failed.** CoreDDS's configurator is
``CoreDDSConfigurator.exe``, a plain Win32 program no agent can enter; it is reported, with the
process named. Some cores need an HDL license this machine's Libero license does not include:
Libero warns of an "unavailable HDL license" after the configurator's OK, and when switching to
the best available license still cannot generate the core (CorePCIF), it is reported as
unlicensed. Neither fails the test. Some cores are just slow (CoreAXI4Interconnect 3.0.130:
50-78 s), so every core records its seconds per step and the summary lists the slowest.

What looks like a defect in Libero itself is not worked around here: the census records it and
moves on, and ``LIBERO_DEFECTS.md`` beside this file, which git ignores, collects them for review.

Setting ``LIBERAQT_LIBERO_CORES`` to comma-separated, case-insensitive name substrings restricts
the loop to the cores whose names contain one of them -- for developing without waiting for the
whole Catalog::

    LIBERAQT_LIBERO_CORES="ahbltoaxi,and2,ram1k18"

Unset, every core in the vault runs. Cores that are not in the vault are skipped and listed,
because downloading the whole Catalog adds up on disk; ``LIBERAQT_LIBERO_DOWNLOAD=1`` downloads
them first (142 cores took about 0.8 GB of vault). Run it explicitly, by path::

    python -m pytest tests/e2e/libero/test_libero_cores.py -v -s
"""

from __future__ import annotations

import json
import os
import time
import traceback
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pytest
from libero_ui import (
    LiberoApp,
    LiberoStepError,
    Unlicensed,
    UnsupportedCore,
    children,
    clear_projects,
    kill,
    memory_mb,
    say,
)

from liberaqt import LiberaQt, LiberaQtError


@pytest.fixture(scope="module", autouse=True)
def _asked_for_by_path(request):
    """Refuse to launch Libero unless the live-suite gate let this file through.

    tests/conftest.py decides that and records it on the config as `_liberaqt_live_consent`.
    When it is absent, no gate ran at all -- `--noconftest` switches every conftest off -- and
    the alternative to skipping is launching Libero and writing a project to disk. Module-scoped
    and autouse, so it runs before any fixture here that starts the application.
    """
    consented = getattr(request.config, "_liberaqt_live_consent", frozenset())
    if Path(request.node.path).resolve() not in consented:
        pytest.skip("Libero runs only when asked for by path: pytest tests/e2e/libero")


#: Writes a Libero project to a fixed path outside any tmp dir, downloads cores into the vault,
#: and runs for a long time.
pytestmark = [pytest.mark.writes_disk, pytest.mark.slow]

#: Short on purpose: Libero answers a long project path with a modal warning that blocks
#: everything after it, and pytest's tmp_path is far too deep.
PROJECT_DIR = Path(r"C:\Users\Public\lqt_cores")

#: Unique per run. Libero refuses a name that already exists, and says so three steps later.
PROJECT_NAME = f"cores_{os.getpid()}"

#: The device family decides which cores the Catalog offers at all. The same SmartFusion2 part as
#: the other Libero modules, so a result here is comparable with theirs.
PART = "M2S005-1TQ144"

SMARTDESIGN = "top_sd"

#: Comma-separated, case-insensitive name substrings; unset means every core.
CORES_ENV = "LIBERAQT_LIBERO_CORES"

#: Set to 1 to download the cores that are not in the vault yet. Off by default: the whole Catalog
#: adds up on disk, and the vault is shared with every other Libero project on the machine.
DOWNLOAD_ENV = "LIBERAQT_LIBERO_DOWNLOAD"


# ------------------------------------------------------------------ results


@dataclass
class CoreResult:
    """What happened to one Catalog row.

    A failure's ``step`` is how far it got: ``address``, ``menu``, ``download``, ``create``,
    ``configure``, ``generate core``, ``instantiate``, ``promote``, ``generate``, ``delete``, or
    ``cleanup`` (something it left behind).
    """

    name: str
    version: str
    category: str
    path: str
    outcome: str = "pass"       # pass | fail | unlicensed | unsupported | duplicate | skipped
    step: str = ""
    reason: str = ""
    notes: str = ""             # what it took beyond a plain run, e.g. a different HDL license
    downloaded: bool = False
    instance: str = ""
    pins: int = 0
    libero_mb: int = 0          # Libero's private memory after the core
    seconds: float = 0.0
    #: Seconds per step, the one that failed included: some cores are slow, and a number says
    #: which step is slow where a timeout only says that one ran out.
    steps: dict = field(default_factory=dict)


def _table(results: list[CoreResult], width: int | None = None) -> str:
    rows = [("core", "version", "outcome", "step", "secs", "reason")]
    for r in results:
        rows.append((r.name, r.version, r.outcome.upper(), r.step, f"{r.seconds:.1f}",
                     r.reason[:width] if width else r.reason))
    widths = [max(len(row[i]) for row in rows) for i in range(5)]
    return "\n".join(
        "  ".join(cell.ljust(widths[i]) if i < 5 else cell for i, cell in enumerate(row))
        for row in rows
    )


def _slowest(result: CoreResult) -> str:
    if not result.steps:
        return "-"
    step = max(result.steps, key=result.steps.get)
    return f"{step} {result.steps[step]:.1f}s"


def _slow_table(results: list[CoreResult], count: int = 10) -> str:
    """The slowest cores that passed, and where their time went. Slow is not failed.

    Passes only: a core that failed or was unsupported spent its time waiting for something
    that never came, which says nothing about how long the core itself takes.
    """
    ran = sorted((r for r in results if r.outcome == "pass"), key=lambda r: -r.seconds)
    rows = [("core", "version", "outcome", "secs", "steps")]
    for r in ran[:count]:
        rows.append((r.name, r.version, r.outcome.upper(), f"{r.seconds:.1f}",
                     ", ".join(f"{k} {v:.1f}" for k, v in r.steps.items())))
    widths = [max(len(row[i]) for row in rows) for i in range(4)]
    return "\n".join("  ".join(cell.ljust(widths[i]) if i < 4 else cell
                               for i, cell in enumerate(row)) for row in rows)


def _summary(results: list[CoreResult], leftovers: list[str], exits: list[str]) -> str:
    counts = {k: sum(r.outcome == k for r in results)
              for k in ("pass", "fail", "unlicensed", "unsupported", "duplicate", "skipped")}
    downloaded = sum(r.downloaded for r in results)
    parts = [f"{len(results)} catalog rows: {counts['pass']} passed, {counts['fail']} failed, "
             f"{counts['unlicensed']} unlicensed, {counts['unsupported']} unsupported, "
             f"{counts['duplicate']} duplicate listings, {counts['skipped']} not in the vault "
             f"(skipped); {downloaded} downloaded on the way"]
    for title, outcome, width in (("FAILED", "fail", None),
                                  ("UNLICENSED (not a failure)", "unlicensed", None),
                                  ("UNSUPPORTED (not a failure)", "unsupported", None),
                                  ("PASSED", "pass", 120)):
        chosen = [r for r in results if r.outcome == outcome]
        if chosen:
            parts += ["", title, _table(chosen, width)]
    skipped = [f"{r.name} {r.version}" for r in results if r.outcome == "skipped"]
    if skipped:
        parts += ["", f"NOT IN THE VAULT, SKIPPED ({DOWNLOAD_ENV}=1 downloads them)",
                  "  " + ", ".join(skipped)]
    noted = [f"  {r.name} {r.version}: {r.notes}" for r in results if r.notes]
    if noted:
        parts += ["", "NOTES"] + noted
    if any(r.outcome == "pass" for r in results):
        parts += ["", "SLOWEST THAT PASSED (seconds per step)", _slow_table(results)]
    if exits:
        parts += ["", "LIBERO EXITED, AND WAS RELAUNCHED (the core it was on was then retried)"]
        parts += [f"  {line}" for line in exits]
    if leftovers:
        parts += ["", "LEFT RUNNING (killed): " + ", ".join(leftovers)]
    return "\n".join(parts)


def _save(path: Path, results: list[CoreResult], leftovers: list[str],
          exits: list[str]) -> None:
    payload = {"project": PROJECT_NAME, "part": PART, "cores": [asdict(r) for r in results],
               "libero_exits": exits, "leftover_processes": leftovers}
    path.write_text(json.dumps(payload, indent=1), encoding="utf-8")


def _cleanup(libero: LiberoApp, design, baseline: set[int], result: CoreResult):
    """Leave Libero as the next core expects it: nothing running, nothing open, an empty canvas.

    Anything left behind by a core that otherwise passed is that core's failure. A canvas that
    cannot be cleared is abandoned for a fresh SmartDesign, because whatever stays on it breaks
    every core after it: a leftover port can share a later pin's name.

    Returns:
        The SmartDesign the next core goes into.
    """
    def blame(step: str, reason: str) -> None:
        if result.outcome == "pass":
            result.outcome, result.step, result.reason = "fail", step, reason

    spawned = libero.reap(baseline)
    if spawned:
        blame("cleanup", f"still running afterwards, killed: {', '.join(spawned.values())}")
    for window in libero.stray_dialogs():
        blame("cleanup", f"left open: {libero.dismiss(window)}")
    try:
        design.clear()
    except (LiberoStepError, LiberaQtError) as exc:
        why = exc.reason if isinstance(exc, LiberoStepError) else say(exc)
        blame("cleanup", f"{why}; the next core gets a fresh SmartDesign")
        number = 2 if design.name == SMARTDESIGN else int(design.name.rpartition("_")[2]) + 1
        design = design.project.new_smartdesign(f"{SMARTDESIGN}_{number}")
    view = libero.catalog().view
    # Libero disables the Catalog while a configurator is open, and re-enables it once that
    # process is gone.
    deadline = time.monotonic() + 30.0
    while not view.is_enabled:
        if time.monotonic() > deadline:
            blame("cleanup", "the Catalog stayed disabled after the core")
            break
        time.sleep(0.25)
    return design


# ------------------------------------------------------------------ the test


def _session(lq: LiberaQt, number: int):
    """Libero, a new project and an empty SmartDesign: what every core starts from."""
    libero = LiberoApp.launch(lq)
    project = libero.new_project(PROJECT_DIR, f"{PROJECT_NAME}_{number}", PART)
    return libero, project.new_smartdesign(SMARTDESIGN)


def _where(exc: BaseException) -> str:
    """The line of the page objects an error nobody expected came from.

    One census reported a handle that had gone, from a step that asks for dozens, and nothing to
    tell which.
    """
    ours = [f for f in traceback.extract_tb(exc.__traceback__) if f.filename.endswith("_ui.py")]
    return f"{ours[-1].name}, line {ours[-1].lineno}: {ours[-1].line}" if ours else "in the test"


def _run_core(libero: LiberoApp, design, core, result: CoreResult, download: bool) -> None:
    """Download if allowed, instantiate, promote every pin, generate; fills in ``result``.

    A core that is not in the vault is skipped unless ``download`` is set.
    """
    catalog = libero.catalog()
    current, began = "", time.monotonic()

    def enter(step: str) -> None:
        nonlocal current, began
        now = time.monotonic()
        if current:
            result.steps[current] = round(now - began, 1)
        current, began, result.step = step, now, step

    try:
        enter("download")
        if not catalog.is_installed(core, design.name):
            if not download:
                result.outcome = "skipped"
                result.reason = f"not in the vault; {DOWNLOAD_ENV}=1 downloads it"
                return
            core = catalog.download(core, design.name)
            result.downloaded = True
        enter("instantiate")
        instance = design.instantiate(core)
        result.instance = instance
        enter("promote")
        result.pins = len(design.promote_all_pins(instance))
        enter("generate")
        design.generate()
        enter("")
    except (UnsupportedCore, Unlicensed) as limit:
        result.outcome = "unsupported" if isinstance(limit, UnsupportedCore) else "unlicensed"
        result.step, result.reason = limit.step, limit.reason
    except LiberoStepError as failed:
        result.outcome, result.step, result.reason = "fail", failed.step, failed.reason
    except (LiberaQtError, AssertionError) as exc:
        result.outcome, result.reason = "fail", f"{say(exc)} ({_where(exc)})"
    finally:
        if current:
            result.steps[current] = round(time.monotonic() - began, 1)
        result.notes = "; ".join(design.notes)


def test_every_core_downloads_instantiates_promotes_and_generates():
    """Every core the Catalog lists goes through a SmartDesign that then generates cleanly."""
    LiberoApp.executable()      # skips now, before anything is written, when Libero is absent
    clear_projects(PROJECT_DIR)
    report = PROJECT_DIR / f"{PROJECT_NAME}_cores.json"
    wanted = [p.strip().lower() for p in os.environ.get(CORES_ENV, "").split(",") if p.strip()]
    download = os.environ.get(DOWNLOAD_ENV, "") == "1"

    results: list[CoreResult] = []
    leftovers: list[str] = []
    exits: list[str] = []
    pids: list[int] = []
    began = time.monotonic()
    try:
        with LiberaQt(default_timeout=20.0) as lq:
            sessions = 1
            libero, design = _session(lq, sessions)
            pids.append(libero.pid)
            setup = time.monotonic() - began

            cores = libero.catalog().cores()
            assert cores, "the Catalog lists no cores at all"
            listed = len(cores)
            if wanted:
                cores = [c for c in cores if any(w in c.name.lower() for w in wanted)]
                assert cores, f"{CORES_ENV}={os.environ[CORES_ENV]!r} matches no Catalog core"
            print(f"\nsetup {setup:.0f}s; the Catalog lists {listed} cores; running {len(cores)}")

            ran: dict[tuple[str, str, str], str] = {}
            in_session = 0
            position, retried = 0, False
            while position < len(cores):
                core = cores[position]
                result = CoreResult(core.name, core.version, core.category_name, core.path)
                key = (core.category_name, core.name, core.version)
                if key in ran and not retried:
                    # Listed twice -- once per repository -- until a download merges the two.
                    result.outcome = "duplicate"
                    result.reason = f"the same core as row {ran[key]}, run once there"
                    results.append(result)
                    print(f"  dup   {core.name} {core.version}  {result.reason}")
                    position += 1
                    continue
                ran[key] = core.path
                started = time.monotonic()
                baseline = set(children(libero.pid))
                _run_core(libero, design, core, result, download)
                try:
                    if libero.is_alive():
                        cleaning = time.monotonic()
                        design = _cleanup(libero, design, baseline, result)
                        result.steps["cleanup"] = round(time.monotonic() - cleaning, 1)
                except (LiberoStepError, LiberaQtError, AssertionError) as exc:
                    if result.outcome == "pass":
                        result.outcome, result.step = "fail", "cleanup"
                        result.reason = say(exc)
                result.seconds = round(time.monotonic() - started, 1)
                in_session += 1

                if not libero.is_alive():
                    # Libero is a 32-bit process; record what it had used, start a fresh one,
                    # and give the core one more chance there before calling it a failure.
                    exits.append(f"during {core.name} {core.version} [{result.step}], core "
                                 f"{in_session} of session {sessions}; Libero last used "
                                 f"{results[-1].libero_mb if results else 0} MB; "
                                 f"{libero.ending()}")
                    print(f"  ----  Libero exited {exits[-1]}; relaunching")
                    libero.reap(set())
                    sessions += 1
                    libero, design = _session(lq, sessions)
                    pids.append(libero.pid)
                    in_session = 0
                    if not retried:
                        retried = True
                        continue
                    result.outcome, result.reason = "fail", (
                        f"Libero exited during [{result.step}] in two sessions running")

                result.libero_mb = memory_mb(libero.pid)
                results.append(result)
                _save(report, results, leftovers, exits)
                where = f"[{result.step}] " if result.step else ""
                print(f"  {result.outcome:4}  {result.seconds:5.1f}s  {core.name} "
                      f"{core.version}  {result.libero_mb} MB"
                      + (f"  {where}{result.reason}" if result.reason
                         else f"  ({result.pins} pins; slowest: {_slowest(result)})"))
                position, retried = position + 1, False
    finally:
        # Configurators outlive Libero. Anything a Libero started is reaped here, pass or fail.
        for pid in pids:
            for child, image in children(pid).items():
                if image.lower() == "conhost.exe":
                    continue
                leftovers.append(f"{image} (pid {child})")
                kill(child)
        _save(report, results, leftovers, exits)
        summary = _summary(results, leftovers, exits)
        print(f"\n{summary}\n\nresults: {report}\ntotal: {time.monotonic() - began:.0f}s")

    # pytest.fail rather than assert: assertion rewriting would print this whole function
    # above the table, and the table is the only part anyone needs.
    if any(r.outcome == "fail" for r in results) or leftovers:
        pytest.fail(summary, pytrace=False)


