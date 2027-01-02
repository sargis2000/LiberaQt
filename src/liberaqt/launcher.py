# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""Start the AUT with the agent injected, and wait for it to call home.

Primary injection path is the Qt generic-plugin mechanism (see docs/INJECTION.md), which needs no
source changes, no ptrace and no elevated privileges -- only a handful of environment variables, set
by ``build_environment()``. It is also the *only* mode implemented: the LD_PRELOAD and Windows
DLL-injection fallbacks that INJECTION.md describes have a README each and no source.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import warnings
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

from . import agent_registry
from .errors import LaunchError
from .protocol import STARTUP_TIMEOUT


class AgentEndpoint(NamedTuple):
    """An agent listening somewhere in the launched process tree.

    Attributes:
        pid: Process the agent lives in.
        port: Loopback port it is listening on.
    """

    pid: int
    port: int


def read_endpoints(port_dir: Path) -> list[AgentEndpoint]:
    """Every agent that has published a port under ``port_dir``.

    One file per process, named ``<pid>.port``, so a child that loads the agent through inherited
    environment shows up here instead of overwriting its parent.

    Args:
        port_dir: Directory the agents write into.

    Returns:
        Endpoints, oldest file first, skipping anything half-written.
    """
    if not port_dir.is_dir():
        return []
    found = []
    for path in sorted(port_dir.glob("*.port"), key=lambda p: p.stat().st_mtime):
        try:
            text = path.read_text().strip()
        except OSError:
            continue    # being written right now; it will be there next poll
        if text.isdigit() and path.stem.isdigit():
            found.append(AgentEndpoint(pid=int(path.stem), port=int(text)))
    return found


def _linux_stat(pid: int) -> list[str] | None:
    """The fields of ``/proc/<pid>/stat`` from the state on, or None when there is no such process.

    Args:
        pid: The process id.

    Returns:
        The state first, and the start time at 19. The name before them may hold spaces and
        brackets, so they are counted from its last one.
    """
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return text[text.rindex(")") + 1:].split()


def pid_alive(pid: int) -> bool:
    """Whether a process with this id is running right now.

    Args:
        pid: The process id.

    Returns:
        False once the process has exited, even while a handle to it, or a parent that has not
        asked for its exit code, keeps its id reserved.
    """
    if sys.platform.startswith("linux"):
        stat = _linux_stat(pid)
        return stat is not None and stat[0] not in ("Z", "X")
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel32.OpenProcess(0x1000, False, pid)    # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5             # ERROR_ACCESS_DENIED: it exists
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == 259                        # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def started_at(pid: int) -> int | None:
    """When a running process started, which tells it from a later one that got the same id.

    Args:
        pid: The process id.

    Returns:
        A number to compare with another answer of this function, or None when the process has
        exited or the system does not say.
    """
    if not pid_alive(pid):
        return None
    if sys.platform.startswith("linux"):
        stat = _linux_stat(pid)
        return int(stat[19]) if stat else None
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.GetProcessTimes.argtypes = (wintypes.HANDLE,
                                             *[ctypes.POINTER(wintypes.FILETIME)] * 4)
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel32.OpenProcess(0x1000, False, pid)    # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            created, *others = (wintypes.FILETIME() for _ in range(4))
            if not kernel32.GetProcessTimes(handle, ctypes.byref(created),
                                            *(ctypes.byref(t) for t in others)):
                return None
            return (created.dwHighDateTime << 32) | created.dwLowDateTime
        finally:
            kernel32.CloseHandle(handle)
    return None


def _started_with(token: str) -> dict[int, dict[str, str]]:
    """The running processes of one launch, as Linux knows them.

    They are told by the token, which every one inherits. Their parents would not do: an
    application whose script has ended has none that leads back to the launch.

    One is missing here for a moment while Linux starts its program, because it shows no
    environment then: measured, about 1 ms. So one look that finds nothing proves nothing.

    Args:
        token: The launch's ``LIBERAQT_TOKEN``.

    Returns:
        The environment each was started with, by process id.
    """
    found = {}
    for folder in Path("/proc").glob("[0-9]*"):
        try:
            entries = os.fsdecode((folder / "environ").read_bytes()).split("\0")
        except OSError:
            continue            # another user's process, or one that has ended
        env = {name: value for name, _, value in (entry.partition("=") for entry in entries)}
        if env.get("LIBERAQT_TOKEN") == token:
            found[int(folder.name)] = env
    return found


class LaunchedProcess:
    """A running application we started, and the details needed to talk to its agent.

    Attributes:
        popen: The underlying process.
        port: Loopback port the agent bound.
        token: Shared secret the agent will require.
        log_lines: Captured stdout and stderr, trimmed as it grows.
    """

    def __init__(self, popen: subprocess.Popen[str], port: int, token: str,
                 log_lines: list[str], port_dir: Path, agent_pid: int | None = None,
                 reader: threading.Thread | None = None):
        self.popen = popen
        self.port = port
        self.token = token
        self.log_lines = log_lines
        self.port_dir = port_dir
        #: Process the agent we connected to actually runs in. Usually the process we spawned,
        #: but not necessarily: a script may have started it, and an application is free to
        #: re-exec itself on startup.
        self.agent_pid: int = agent_pid if agent_pid is not None else popen.pid
        self._agent_started = started_at(self.agent_pid) if self.agent_pid != popen.pid else None
        self._reader = reader       # the thread that collects log_lines

    def ended_early(self, timeout: float = 1.0) -> LaunchError | None:
        """The error for an application that ended while it was being connected to.

        Its agent reports a port while the application is still starting, so it can end between
        the two. Qt 5 does that to a Qt Quick application which finds no OpenGL for its window.

        Args:
            timeout: Seconds to allow it, since its connections close before it is gone.

        Returns:
            What became of it and what it said, or None when it is running.
        """
        deadline = time.monotonic() + timeout
        while self.is_running:
            if time.monotonic() > deadline:
                return None
            time.sleep(0.05)
        # Behind a script there is no exit code but the script's own.
        code = self.popen.poll() if self._agent_started is None else None
        return _ended_first("ended" if code is None else _describe_exit(code), self.log_lines,
                            self._reader)

    def agents(self) -> list[AgentEndpoint]:
        """Every agent running in this process tree, ours included.

        A port file outlives its process -- the agent never deletes it, and a process that is
        killed could not -- so the files alone would keep listing a child that has closed, and
        a wait for "a child" would return the dead one at once. An exited process's file is
        removed when it is seen, so a later process that reuses the id cannot inherit it.
        """
        running = []
        for endpoint in read_endpoints(self.port_dir):
            if pid_alive(endpoint.pid):
                running.append(endpoint)
            else:
                (self.port_dir / f"{endpoint.pid}.port").unlink(missing_ok=True)
        return running

    def child_agents(self) -> list[AgentEndpoint]:
        """Agents in processes the application spawned, rather than the one we launched.

        A Qt child inherits the injection environment and so loads the agent itself. That is how
        an out-of-process dialog becomes drivable -- Libero's core configurator is a separate
        ``coreconfig.exe``, and this is what makes it reachable.
        """
        return [e for e in self.agents() if e.pid != self.agent_pid]

    @property
    def pid(self) -> int:
        """Process id."""
        return self.popen.pid

    @property
    def is_running(self) -> bool:
        """Whether the application is running, whatever became of a script that started it."""
        if self._agent_started is None:
            return self.popen.poll() is None
        return started_at(self.agent_pid) == self._agent_started

    def wait(self, timeout: float) -> bool:
        """Wait for the application to end by itself, and for a script that started it.

        Args:
            timeout: Seconds to allow for it.

        Returns:
            Whether it has ended.
        """
        deadline = time.monotonic() + timeout
        while self.is_running or self.popen.poll() is None:
            if time.monotonic() > deadline:
                return False
            time.sleep(0.02)
        return True

    def terminate(self, timeout: float = 5.0) -> int:
        """Terminate the process, killing it if it does not go quietly.

        Args:
            timeout: Seconds to allow for a graceful exit before killing, and again after.

        Returns:
            The process exit code.
        """
        self._end_application(signal.SIGTERM, timeout)
        if self.popen.poll() is None:
            self.popen.terminate()
            try:
                self.popen.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self.popen.kill()
                self.popen.wait(timeout=timeout)
        try:
            shutil.rmtree(self.port_dir, ignore_errors=True)
        except OSError:
            pass
        return self.popen.returncode or 0

    def kill(self) -> int:
        """End the process at once, and the application with it when a script started that.

        Returns:
            The process exit code.
        """
        self._end_application(KILL, 5.0)
        self.popen.kill()
        code = self.popen.wait(timeout=5)
        shutil.rmtree(self.port_dir, ignore_errors=True)
        return code

    def _end_application(self, how: int, timeout: float) -> None:
        """End the application itself, when what was launched is a script that started it.

        Ending the script would leave it running, with nobody left to close it.

        Args:
            how: The signal to send first. ``KILL`` follows when it is not enough.
            timeout: Seconds to wait after each.
        """
        if self._agent_started is None:
            return
        for attempt in dict.fromkeys((how, KILL)):
            deadline = time.monotonic() + timeout
            while started_at(self.agent_pid) == self._agent_started:
                if attempt is not None:
                    try:
                        os.kill(self.agent_pid, attempt)
                    except OSError:
                        return
                    attempt = None
                if time.monotonic() > deadline:
                    break
                time.sleep(0.05)


#: Ends a process without asking it. Windows has the one way only.
KILL = getattr(signal, "SIGKILL", signal.SIGTERM)

#: Asked for last, so an agent built before per-ABI keys existed still loads. It collides across
#: ABIs by definition, which is the whole reason the specific keys exist.
LEGACY_PLUGIN_SPEC = "liberaqt"


def generic_plugin_specs(agent: agent_registry.AgentBuild) -> list[str]:
    """Plugin specs to name in ``QT_QPA_GENERIC_PLUGINS``, in the order Qt should try them.

    Every installed agent's own keys, so a child process of any ABI in the tree can ask for the
    plugin it is able to load, and each is refused the others harmlessly. The chosen agent goes
    first, and the bare ``liberaqt`` last for builds predating the keys. A build has a second key
    for the agent without Qt Quick, which an application that ships without it can load.

    Args:
        agent: The agent chosen for the process being launched.

    Returns:
        The specs, without duplicates.
    """
    specs = list(agent.plugin_keys)
    try:
        others = agent_registry.installed()
    except OSError:
        others = []
    for build in others:
        if build.exists():
            specs += [key for key in build.plugin_keys if key not in specs]
    specs.append(LEGACY_PLUGIN_SPEC)
    return specs


def sibling_plugin_dirs(agent: agent_registry.AgentBuild) -> list[str]:
    """Plugin directories of every *other* installed agent.

    An application tree is not one ABI. Libero SoC is 32-bit and spawns a 64-bit SmartTime; every
    Qt child inherits this environment, so a path carrying only the parent's plugin leaves the
    child with a binary it cannot load. Qt skips a plugin of the wrong architecture in silence,
    which yields a GUI process with no agent, no port file and no error -- indistinguishable at a
    glance from a process that never built a GUI at all.

    **Listing them is only half of it**, and the other half is why they are keyed by pointer
    size. Qt binds a plugin key to exactly one library -- ``qLoadPlugin`` takes the first match
    on the path and never tries a second::

        if (QObject *object = qLoadPlugin<QObject, QGenericPlugin>(loader(), driver, spec))
            return object;
        return nullptr;

    So while every build claimed only ``liberaqt``, the first directory listed owned that key and
    every other architecture was locked out. Measured, not inferred: with the 64-bit directory
    placed first, 32-bit Libero could no longer load its own agent and never reported a port.

    Pointer size alone does not settle it either, which cost a second round of the same bug: a
    64-bit MinGW plugin and a 64-bit MSVC plugin are equally unloadable in each other's process.
    Each build therefore advertises a key naming its Qt version, pointer size *and* compiler -- see
    ``plugin_key_for()`` -- and ``generic_plugin_specs()`` names every installed one, so each
    process can ask for the plugin it is able to load.

    Args:
        agent: The agent chosen for the process being launched, which the caller lists first.

    Returns:
        The other agents' plugin directories.
    """
    try:
        others = agent_registry.installed()
    except OSError:
        return []
    return [str(build.plugin_dir) for build in others
            if build.plugin_dir != agent.plugin_dir and build.exists()]


def build_environment(agent: agent_registry.AgentBuild, token: str, port_dir: Path,
                      base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Build the child environment that makes Qt load the agent.

    The whole injection mechanism is these few variables: Qt instantiates every plugin named in
    ``QT_QPA_GENERIC_PLUGINS`` during ``QGuiApplication`` construction, and the agent stays inert
    unless ``LIBERAQT_TOKEN`` is set. Existing values are prepended to rather than replaced, so
    an application that needs its own plugin path keeps working.

    Args:
        agent: The agent build to load.
        token: Per-launch secret the agent will require from clients.
        port_dir: Directory each agent writes its ``<pid>.port`` into.
        base_env: Environment to extend. Defaults to the current one.

    Returns:
        The environment for the child process.
    """
    env = dict(base_env or os.environ)

    existing = env.get("QT_PLUGIN_PATH", "")
    # The chosen agent first, then every other ABI installed: a child process of a different
    # bitness has to find a plugin it can actually load. See sibling_plugin_dirs.
    paths = [str(agent.plugin_dir), *sibling_plugin_dirs(agent)]
    if existing:
        paths.append(existing)
    env["QT_PLUGIN_PATH"] = os.pathsep.join(paths)

    # Ask for every ABI-specific key as well as the plain one. A process loads whichever it can
    # and refuses the rest harmlessly ("No such plugin for spec"), which is what lets a 32-bit
    # parent and a 64-bit child both find an agent on one shared path -- see sibling_plugin_dirs
    # for why a single key cannot do that. ``liberaqt`` stays last so agents installed before the
    # keys existed still load, and arming twice is safe: Agent::start() guards on m_started.
    specs = ",".join(generic_plugin_specs(agent))
    generic = env.get("QT_QPA_GENERIC_PLUGINS", "")
    env["QT_QPA_GENERIC_PLUGINS"] = f"{generic},{specs}" if generic else specs

    env["LIBERAQT_TOKEN"] = token
    env["LIBERAQT_PORT"] = "0"                     # 0 -> agent binds an ephemeral port
    # A directory rather than a file: children inherit this environment and publish their own
    # <pid>.port inside it, instead of overwriting a single shared path. See Agent::publishPort.
    env["LIBERAQT_PORT_DIR"] = str(port_dir)

    # The same UI whatever the screen is set to. Whoever wants the size a user sees sets it to 1.
    env.setdefault("QT_ENABLE_HIGHDPI_SCALING", "0")
    return env


def overlay_environment(env: dict[str, str] | None) -> dict[str, str] | None:
    """The environment a launch starts from: the current one, with ``env`` laid over it.

    ``env`` used to *replace* the environment, so following the launch error's own advice --
    ``env={"QT_DEBUG_PLUGINS": "1"}`` -- started the application with no ``PATH`` and, on
    Windows, no ``SystemRoot``, without which Winsock cannot start: the agent could not even
    listen, and the launch failed as "did not report a port".

    Args:
        env: Variables to set or override, or None for the current environment unchanged.

    Returns:
        The merged environment, or None to mean the current one.
    """
    return {**os.environ, **env} if env else None


def _note_another_release(agent: agent_registry.AgentBuild) -> None:
    """Warn of an agent that came with another release than this client.

    Upgrading the package leaves the agents as they are, and the two are only tested together. Only
    ``liberaqt doctor`` said so, and whoever upgrades runs the tests first: some then fail for
    reasons that have nothing to do with the application.
    """
    from . import __version__, agent_install  # not at the top: the package is being imported there

    release = agent_install.release_tag(__version__)
    if agent_install.from_another_release(agent, release):
        warnings.warn(
            f"the agent {agent} came with {agent.revision}, and this client with {release}. They "
            f"are only tested together: run `liberaqt agents update`",
            stacklevel=4)   # where LiberaQt.launch() was called


def launch(executable: str | os.PathLike[str],
           args: Sequence[str | os.PathLike[str]] | None = None, *,
           cwd: str | os.PathLike[str] | None = None, env: dict[str, str] | None = None,
           qt: str | None = None, timeout: float = STARTUP_TIMEOUT,
           headless: bool = False) -> LaunchedProcess:
    """Start an application with the agent injected and wait for it to report its port.

    Args:
        executable: Path to the binary, or a name on ``PATH``.
        args: Arguments for the application itself.
        cwd: Working directory for the new process.
        env: Variables to set for the application, on top of the current environment.
        qt: Force a Qt version instead of detecting it from the binary.
        timeout: Seconds to wait for the agent to report its port.
        headless: Use the offscreen QPA platform. Linux only.

    Returns:
        The running process, with the port and token needed to connect.

    Raises:
        LaunchError: The executable is missing, exited before the agent connected, the agent
            never reported a port, or headless was requested off Linux.
        AgentMismatchError: No installed agent matches the application's Qt build.
        TypeError: ``args`` is one text or has something else than texts and paths in it, or ``qt``
            is a number.
    """
    if isinstance(args, (str, os.PathLike)):
        raise TypeError(f"args is a list, with one entry for each argument: [{str(args)!r}]")
    for given in args or ():
        if not isinstance(given, (str, os.PathLike)):
            raise TypeError(f"an argument in args is a text, not {given!r}")
    if qt is not None and not isinstance(qt, str):
        raise TypeError(f"qt takes the version as text, such as '6.10', which as a number is 6.1; "
                        f"this is {qt!r}")
    if headless and not sys.platform.startswith("linux"):
        raise LaunchError("headless mode is only supported on Linux (offscreen QPA)")
    base_env = overlay_environment(env)
    exe = _find_program(os.fspath(executable), base_env or os.environ)

    agent = agent_registry.resolve(str(exe), qt=qt, env=base_env)
    _note_another_release(agent)
    token = secrets.token_hex(16)
    port_dir = Path(tempfile.mkdtemp(prefix="liberaqt-"))

    child_env = build_environment(agent, token, port_dir, base_env)
    qt_lib = agent_registry.qt_library_dir(str(exe), base_env)
    if qt_lib is not None:
        # The agent's own Qt dependencies (QtWidgets, QtQuick) resolve against the application's
        # Qt only through this: a dlopen'd plugin does not inherit the executable's RUNPATH.
        # Prepended, so the application's own resolution -- the same directory -- is unchanged.
        existing = child_env.get("LD_LIBRARY_PATH")
        child_env["LD_LIBRARY_PATH"] = (f"{qt_lib}{os.pathsep}{existing}" if existing
                                        else str(qt_lib))
    if sys.platform.startswith("linux"):
        _choose_platform(child_env, agent.qt, headless)

    cmd = [str(exe), *(args or [])]
    try:
        popen = subprocess.Popen(
            cmd, cwd=cwd, env=child_env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
        )
    except OSError as exc:
        shutil.rmtree(port_dir, ignore_errors=True)
        raise LaunchError(f"{exe} could not be started: {exc}",
                          hint="Run it by hand to check it starts at all.") from exc

    log_lines: list[str] = []
    reader = threading.Thread(target=_pump, args=(popen, log_lines), daemon=True)
    reader.start()

    try:
        endpoint = _await_port(popen, exe, token, port_dir, timeout, log_lines, reader)
        if endpoint is None:
            raise _no_answer(popen, exe, token, agent, child_env, timeout, log_lines)
    except BaseException:
        _end_launch(popen, token)
        shutil.rmtree(port_dir, ignore_errors=True)
        raise
    return LaunchedProcess(popen, endpoint.port, token, log_lines, port_dir,
                           agent_pid=endpoint.pid, reader=reader)


def _choose_platform(env: dict[str, str], qt: str, headless: bool) -> None:
    """Settle how Qt reaches the screen on Linux, as far as the environment leaves it open.

    A Wayland desktop offers X11 too, and the application is started on that. Qt 6 would take
    Wayland, where a window knows neither its place nor whether it is minimized, and it would take
    that under `xvfb-run` as well.

    Args:
        env: The application's environment, which is changed. What it settles itself is kept.
        qt: The Qt version its agent is for, such as ``"5.15"``.
        headless: Whether to draw on no screen at all.
    """
    if not env.get("QT_QPA_PLATFORM"):
        wayland = env.get("WAYLAND_DISPLAY") or env.get("XDG_SESSION_TYPE") == "wayland"
        if headless:
            env["QT_QPA_PLATFORM"] = "offscreen"
        elif wayland and env.get("DISPLAY"):
            env["QT_QPA_PLATFORM"] = "xcb;wayland"      # the first of them that Qt can load
    if (qt.startswith("5.") and env.get("QT_QPA_PLATFORM") == "offscreen"
            and not env.get("DISPLAY")):
        # Qt 5's offscreen platform has OpenGL from an X display only, and Qt Quick ends the
        # application without it. Qt 6 draws in software by itself then.
        env.setdefault("QT_QUICK_BACKEND", "software")


def _end_launch(popen: subprocess.Popen[str], token: str) -> None:
    """End everything a failed launch has started.

    Behind a script that is the application too, and nobody would be left to close it.

    Args:
        popen: The process that was started.
        token: The launch's ``LIBERAQT_TOKEN``.
    """
    if sys.platform.startswith("linux"):
        for _ in range(2):
            for pid in _started_with(token):
                try:
                    os.kill(pid, KILL)
                except OSError:
                    continue    # it has ended meanwhile
            time.sleep(0.05)    # one that was just being started shows itself by then
    elif sys.platform == "win32" and popen.poll() is None:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(popen.pid)], capture_output=True,
                       check=False)
    popen.kill()
    try:
        popen.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        pass


def _hands_over(popen: subprocess.Popen[str], exe: Path, token: str) -> bool:
    """Whether what was launched has ended and left the application running, as ``app &`` does.

    Args:
        popen: The process that was started, which has ended.
        exe: The program it ran.
        token: The launch's ``LIBERAQT_TOKEN``.

    Returns:
        False when it failed, or left nothing. Windows does not say what a script left, so any
        that ended well is waited for there.
    """
    if popen.returncode != 0:
        return False
    if sys.platform.startswith("linux"):
        for _ in range(10):
            if _started_with(token):
                return True
            time.sleep(0.05)    # it may be starting at this moment
        return False
    return agent_registry.is_script(exe)


def _find_program(executable: str, env: Mapping[str, str]) -> Path:
    """The file to run for what ``launch()`` was given.

    Args:
        executable: A path, or the name of a program on ``PATH``.
        env: The environment it will run in.

    Returns:
        Its path. A name has to be looked up here and not by the system, since the agent is
        chosen by reading the file.

    Raises:
        LaunchError: There is no such program, or it is not one that can be run.
    """
    path = Path(executable)
    if not path.exists():
        found = shutil.which(executable, path=env.get("PATH"))
        if found is None:
            raise LaunchError(f"executable not found: {executable}",
                              hint="Give the path of the application, or a name on PATH.")
        return Path(found)
    if path.is_dir():
        raise LaunchError(f"{path} is a folder, not an application",
                          hint="Give the path of the executable in it.")
    if not os.access(path, os.X_OK):
        raise LaunchError(f"{path} is not executable",
                          hint=f"A download or a CI artifact loses that permission. Give it "
                               f"back: chmod +x \"{path}\"")
    return path


def _pump(popen: subprocess.Popen[str], sink: list[str]) -> None:
    if popen.stdout is None:
        return
    try:
        for line in popen.stdout:
            sink.append(line.rstrip("\n"))
            if len(sink) > 2000:
                del sink[:1000]
    except (OSError, ValueError):
        pass
    finally:
        # The reader closes the pipe it reads, once it reaches EOF. Nothing else closed it at
        # all -- one handle leaked per launch -- and closing it from terminate() instead would
        # pull it out from under this loop mid-read.
        try:
            popen.stdout.close()
        except OSError:
            pass


def _await_port(popen: subprocess.Popen[str], exe: Path, token: str, port_dir: Path, timeout: float,
                log_lines: list[str], reader: threading.Thread) -> AgentEndpoint | None:
    """Wait until an agent reports its port.

    Args:
        popen: The process that was started.
        exe: The program it runs.
        token: The launch's ``LIBERAQT_TOKEN``.
        port_dir: Where agents report.
        timeout: Seconds to wait.
        log_lines: The output so far.
        reader: The thread that collects it.

    Returns:
        The first agent to report, or None when none did in time.

    Raises:
        LaunchError: The application ended first.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        # The first agent to publish is the application we launched; anything appearing later is
        # a child it spawned, and belongs to child_agents() rather than to this handshake.
        endpoints = read_endpoints(port_dir)
        if endpoints:
            return endpoints[0]
        if popen.poll() is not None and not _hands_over(popen, exe, token):
            raise _ended_first(_describe_exit(popen.returncode), log_lines, reader)
        time.sleep(0.05)
    return None


def _ended_first(how: str, log_lines: list[str], reader: threading.Thread | None) -> LaunchError:
    """The error for an application that ended before its agent could be used.

    Args:
        how: What became of it, as ``_describe_exit()`` puts it.
        log_lines: Its output.
        reader: The thread that collects it.

    Returns:
        The error. An application's last words are usually the reason, so it waits for them.
    """
    if reader is not None:
        reader.join(timeout=2.0)
    return LaunchError(f"the application {how} before the agent connected{_last_output(log_lines)}",
                       hint=_exit_hint(log_lines), data={"log": log_lines[-40:]})


def _no_answer(popen: subprocess.Popen[str], exe: Path, token: str,
               agent: agent_registry.AgentBuild, env: Mapping[str, str], timeout: float,
               log_lines: list[str]) -> LaunchError:
    """The error for an application that runs without an agent reporting from it.

    Args:
        popen: The process that was started.
        exe: The program it runs.
        token: The launch's ``LIBERAQT_TOKEN``.
        agent: The agent that was to load.
        env: The environment it was started in.
        timeout: How long it was waited for, in seconds.
        log_lines: Its output.

    Returns:
        The error, with the reason as far as it can be found.
    """
    behind = _application_behind(exe, token, env)
    application, env = behind or (str(exe), env)
    missing = agent_registry.load_problems(agent, application, env)
    if missing:
        return LaunchError(
            "the liberaqt agent could not load into the application:\n"
            + "\n".join(f"    {line}" for line in missing),
            hint=agent_registry.MISSING_LIBRARY_ADVICE,
            data={"log": log_lines[-40:], "missing": missing},
        )
    if behind:
        return LaunchError(
            f"{exe} started {application}, from which no agent reported a port within "
            f"{timeout:.0f}s",
            hint=(
                "Launch that application itself, and the agent and its libraries are found from "
                "it.\n"
                "  Or keep the script, and name what it does not say: the Qt version as qt=, and "
                "the folder\n"
                "  of the application's Qt libraries, which the agent needs too:\n"
                f"    env={{'LD_LIBRARY_PATH': "
                f"'{agent_registry.qt_library_dir(application, env)}'}}\n"
                f"  liberaqt doctor {application} says whether it can be driven at all."),
            data={"log": log_lines[-40:]},
        )
    ended = (f"{exe} {_describe_exit(popen.returncode)}, and what it started did not report a port"
             if popen.poll() is not None else "the liberaqt agent did not report a port")
    return LaunchError(
        f"{ended} within {timeout:.0f}s",
        hint=(
            "Most likely causes, in order:\n"
            "    1. Agent/Qt ABI mismatch, or a STALE agent  -> liberaqt doctor <exe>\n"
            "    2. Statically linked Qt                     -> liberaqt doctor says so; "
            "not drivable\n"
            "    3. A bundled qt.conf overrides QT_PLUGIN_PATH\n"
            "    4. The app never constructs a QGuiApplication (QCoreApplication only)\n"
            "  Re-run with env={'QT_DEBUG_PLUGINS': '1'}: Qt then explains every plugin it\n"
            "  refuses, and the last 40 lines of output are in this error's data['log']."
        ),
        data={"log": log_lines[-40:]},
    )


def _application_behind(exe: Path, token: str,
                        env: Mapping[str, str]) -> tuple[str, dict[str, str]] | None:
    """The Qt application that a script has started, as far as Linux can tell.

    Args:
        exe: What was launched.
        token: The launch's ``LIBERAQT_TOKEN``.
        env: The environment it was started in.

    Returns:
        Its path and environment. None when what was launched is the application, and when no
        process of the launch uses Qt.
    """
    if (not sys.platform.startswith("linux")
            or agent_registry.qt_library_dir(str(exe), env) is not None):
        return None
    for pid, its_env in _started_with(token).items():
        try:
            program = os.readlink(f"/proc/{pid}/exe")
        except OSError:
            continue
        if agent_registry.qt_library_dir(program, its_env) is not None:
            return program, its_env
    return None


def _describe_exit(code: int) -> str:
    """How a process ended, naming the signal that killed it on Linux.

    Args:
        code: ``Popen.returncode``, negative for a signal.

    Returns:
        ``"exited with code 1"``, ``"was ended by SIGABRT"``.
    """
    if code < 0:
        try:
            return f"was ended by {signal.Signals(-code).name}"
        except ValueError:
            pass
    return f"exited with code {code}"


def _last_output(log_lines: list[str], count: int = 6) -> str:
    """The end of what an application printed, to follow an error message.

    Args:
        log_lines: Its output so far.
        count: How many lines to quote.

    Returns:
        The lines, introduced and indented, or an empty string when it printed nothing.
    """
    said = [line.rstrip() for line in log_lines if line.strip()][-count:]
    return "; it said:\n" + "\n".join(f"    {line[:300]}" for line in said) if said else ""


def _exit_hint(log_lines: list[str]) -> str:
    """What to do about an application that ended before its agent connected.

    Args:
        log_lines: Its output.

    Returns:
        Advice, about the display, a platform plugin or OpenGL when Qt complained of one.
    """
    said = "\n".join(log_lines)
    plugin = re.search(r'Could not (find|load) the Qt platform plugin "([^"]+)"', said)
    if "could not connect to display" in said:
        return ("Qt found no display to open its windows on. Launch with headless=True (pytest: "
                "--liberaqt-headless), or run under a virtual display: xvfb-run -a pytest ...")
    if plugin and plugin.group(1) == "find":
        name = plugin.group(2)
        return (f"The application does not ship Qt's {name} platform plugin. "
                + ("Run it under a virtual display instead: xvfb-run -a pytest ..."
                   if name == "offscreen" else "Set QT_QPA_PLATFORM to one that it has."))
    if plugin:
        return (f"Most likely a library that Qt's {plugin.group(2)} platform plugin needs is "
                "missing here. Launch with env={'QT_DEBUG_PLUGINS': '1'}, and Qt names it.")
    if "Failed to create OpenGL context" in said or "Failed to initialize graphics backend" in said:
        return ("Qt Quick found no OpenGL to draw with here, and it can draw without. Set "
                "QT_QUICK_BACKEND=software in the environment, or launch with "
                "env={'QT_QUICK_BACKEND': 'software'}.")
    return "Run the executable by hand to check it starts at all."
