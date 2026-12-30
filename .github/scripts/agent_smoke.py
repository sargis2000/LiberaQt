"""Prove a freshly built agent loads into a real Qt application and answers.

CI used to stop at "it compiled and the archive installs". That says nothing about whether Qt
will load the plugin -- the failure mode here is silent: wrong compiler, wrong bitness or a
missing plugin key all end with no agent, no port file and no error. So every leg launches the
Qt Assistant that ships in the very kit it built against, with the agent it just installed, and
checks that the agent:

* attached at all (the launch itself waits for its port file),
* is loaded under the plugin key this tag is meant to advertise,
* registers a full command table,
* resolves a selector against the live widget tree, and
* clicks a menu open and types, which on Linux finds Qt's private functions by name.

A build holds two plugins, and both are driven: the one for QML, and the one without Qt Quick that
an application shipped without it needs.

On Linux it also reads what the plugins ask of the system, because they are built against Qt's
own installer kit and have to load wherever that Qt version runs, a distribution's included. They
may ask for no newer glibc than the kit's Qt, and take nothing from Qt but its public functions.

Usage: python agent_smoke.py <tag>     (QT_ROOT_DIR names the kit, as install-qt-action sets it)

QT_ROOT_DIR may also be where a Linux distribution keeps its own Qt's programs, /usr/lib/qt5 on
Ubuntu: its Assistant is another application to drive, with a Qt built differently.

On failure it reports *why* as GitHub annotations, because annotations are readable without
signing in while job logs are not: the launch error and its log, `liberaqt doctor`, unresolved
shared libraries of the agent (Linux), and Qt's own plugin-loader narration.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from liberaqt import Application, agent_registry, liberaqt
from liberaqt.agent_registry import WIDGETS_KEY_SUFFIX, AgentBuild, plugin_key_for
from liberaqt.errors import LiberaQtError
from liberaqt.launcher import build_environment


def annotate(title: str, text: str) -> None:
    """Print a block, as a GitHub error annotation when running in Actions."""
    if os.environ.get("GITHUB_ACTIONS"):
        body = text.replace("%", "%25").replace("\r", "").replace("\n", "%0A")
        print(f"::error title={title}::{body[:8000]}")
    else:
        print(f"== {title}\n{text}")


def diagnose(exe: Path, headless: bool) -> None:
    """Explain a launch that produced no agent, in the order the causes are likely."""
    doctor = subprocess.run([sys.executable, "-m", "liberaqt.cli", "doctor", str(exe)],
                            capture_output=True, text=True)
    annotate("liberaqt doctor", (doctor.stdout + doctor.stderr)[-6000:])

    try:
        agent = agent_registry.resolve(str(exe))
    except LiberaQtError as exc:
        annotate("resolve() refused", f"{exc}\n{exc.hint or ''}")
        return
    if sys.platform.startswith("linux"):
        ldd = subprocess.run(["ldd", str(agent.library)], capture_output=True, text=True)
        annotate(f"ldd {agent.library.name}", ldd.stdout + ldd.stderr)

    # Run the application ourselves with the launcher's own environment plus Qt's plugin-loader
    # narration, and keep every line that concerns generic plugins or the agent.
    env = build_environment(agent, "smoke", Path(tempfile.mkdtemp()), dict(os.environ))
    env["QT_DEBUG_PLUGINS"] = "1"
    if headless:
        env["QT_QPA_PLATFORM"] = "offscreen"
    proc = subprocess.Popen([str(exe)], env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, errors="replace")
    time.sleep(25)
    proc.kill()
    out = proc.communicate()[0]
    wanted = [ln for ln in out.splitlines()
              if re.search(r"liberaqt|generic|cannot|failed|error|not found", ln, re.I)]
    annotate("Qt plugin loader (filtered)", "\n".join(wanted[-120:]) or out[-6000:])


def use(app: Application) -> list[str]:
    """Click a menu open, close the dialog it leads to, and type into a field of Assistant's."""
    try:
        main = app.wait_for_window(title="Qt Assistant", timeout=60.0)
        with app.expect_opened(timeout=30.0) as opened:
            main.menu("Help > About...").trigger()
        opened.value.window.close()
        for bar in main.locator("QTabBar:visible").all():
            if "Index" in bar.tabs():
                bar.select_tab(text="Index")
        field = main.locator("QDockWidget#IndexWindow QLineEdit")
        field.click()
        field.type("smoke")
        return [] if field.text == "smoke" else [f"typing 'smoke' left {field.text!r} in the field"]
    except LiberaQtError as exc:
        return [f"input does not work: {exc}"]


def drive(tag: str, exe: Path, expected_key: str, headless: bool) -> list[str]:
    """Launch Assistant and say what is wrong with the agent that answers, if one does."""
    with liberaqt(default_timeout=30.0) as lq:
        try:
            app = lq.launch(str(exe), timeout=120.0, headless=headless)
        except LiberaQtError as exc:
            log = "\n".join((getattr(exc, "data", None) or {}).get("log", []))
            annotate(f"{tag}: launch failed", f"{exc}\n{exc.hint or ''}\n--- log ---\n{log}")
            diagnose(exe, headless)
            return [f"no agent answered as {expected_key}"]
        caps = app.capabilities
        key = caps.get("abi_key")
        commands = caps.get("commands", [])
        windows = app.windows
        widgets = windows[0].locator("QWidget").count if windows else 0
        print(f"{tag}: abi_key={key} commands={len(commands)} windows={len(windows)} "
              f"widgets={widgets}")
        problems = use(app)
        print(f"{tag}: input {'fails' if problems else 'arrives'}")

    if key != expected_key:
        problems.append(f"loaded under {key!r}, expected {expected_key!r}")
    if len(commands) < 30:
        problems.append(f"only {len(commands)} commands registered as {key}")
    if not windows:
        problems.append(f"no window reported by {key}")
    if widgets < 5:
        problems.append(f"the selector engine of {key} found only {widgets} widgets")
    return problems


@contextmanager
def without_qt_quick(agent: AgentBuild) -> Iterator[None]:
    """Install only a copy of ``agent`` whose plugin for QML cannot be loaded.

    That is what an application shipped without Qt Quick leaves of it.
    """
    names = ("LIBERAQT_CACHE", "LIBERAQT_AGENT_PATH")
    before = {name: os.environ.pop(name) for name in names if name in os.environ}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as cache:
        copy = Path(cache) / "agents" / str(agent)
        shutil.copytree(agent.root, copy)
        agent_registry.build_for(str(agent), copy).library.write_bytes(b"")
        os.environ["LIBERAQT_CACHE"] = cache
        try:
            yield
        finally:
            del os.environ["LIBERAQT_CACHE"]
            os.environ.update(before)


def newest_glibc(library: Path) -> tuple[int, ...]:
    """The newest glibc a library asks for, from the version names its file holds."""
    names = re.findall(rb"\0GLIBC_([\d.]+)(?=\0)", library.read_bytes())
    return max((tuple(int(n) for n in name.split(b".")) for name in names), default=(0,))


def ties(library: Path, kit: Path) -> list[str]:
    """What keeps a Linux plugin from loading beside another Qt than the kit it was built with.

    A function belongs to a version of a library there, and the loader wants the one the plugin was
    linked with. Three things have tied agents down: a glibc newer than Qt needs, C++'s own
    ``operator delete``, which the QtCore of the 5.15 kit exports and no distribution's does, and
    Qt's private functions, whose version differs between distributions.
    """
    needed = newest_glibc(library)
    allowed = max(newest_glibc(qt) for qt in (kit / "lib").glob("libQt?*.so.?"))
    found = subprocess.run(["nm", "-D", "--undefined-only", str(library)], capture_output=True,
                           text=True, check=True).stdout
    from_qt = re.findall(r"U (\S+)@(Qt_\S+)", found)
    # Whatever is Qt's own has a q in its name: QString, qgetenv, qt_version_tag.
    foreign = [name for name, version in from_qt if "PRIVATE" in version or "q" not in name.lower()]
    print(f"{library.name}: glibc {'.'.join(map(str, needed))} (its Qt: "
          f"{'.'.join(map(str, allowed))}), {len(from_qt)} functions of Qt's, {foreign or 'all'} "
          f"{'should not be' if foreign else 'public'}")
    problems = []
    if needed > allowed:
        problems.append(f"{library.name} asks for glibc {'.'.join(map(str, needed))}: see "
                        "__libc_single_threaded in agent_plugin.cpp")
    if foreign:
        problems.append(f"{library.name} takes {', '.join(foreign)} from the kit's Qt: see "
                        "stdc++ in CMakeLists.txt and PlatformInput in compat.h")
    return problems


def main(tag: str) -> int:
    """Run the smoke test for one build tag, returning a process exit code."""
    match = re.fullmatch(r"qt(\d+\.\d+)-(\w+-\w+)-(\w+)", tag)
    if not match:
        print(f"not a build tag: {tag}")
        return 2
    key = plugin_key_for(*match.groups())

    root = Path(os.environ["QT_ROOT_DIR"])
    exe = root / "bin" / ("assistant.exe" if sys.platform == "win32" else "assistant")
    if not exe.is_file():
        listing = "\n".join(sorted(p.name for p in exe.parent.iterdir())) if exe.parent.is_dir() \
            else f"{exe.parent} does not exist"
        annotate(f"{tag}: no Qt Assistant in the kit", f"{exe} is missing. bin/ holds:\n{listing}")
        return 2

    # Offscreen on Linux, where the runner has no display; Windows runners have a desktop, and
    # the launcher refuses headless there.
    linux = sys.platform.startswith("linux")
    problems = drive(tag, exe, key, headless=linux)
    agent = agent_registry.resolve(str(exe))
    if agent.widgets_library.is_file():
        with without_qt_quick(agent):
            problems += drive(tag, exe, key + WIDGETS_KEY_SUFFIX, headless=linux)
        if linux and (root / "lib").is_dir():     # a kit, and not a distribution's Qt
            for library in (agent.library, agent.widgets_library):
                problems += ties(library, root)
    else:
        problems.append(f"there is no {agent.widgets_library.name}: the kit has no Qt Quick, so "
                        "this agent could not drive QML")
    if problems:
        annotate(f"{tag}: checks failed", "\n".join(problems))
    else:
        print(f"{tag}: both plugins load and answer")
    return 1 if problems else 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1]))
    except Exception:  # noqa: BLE001 - whatever broke, say so where it can be read
        import traceback
        annotate(f"{sys.argv[1]}: smoke test crashed", traceback.format_exc())
        sys.exit(1)
