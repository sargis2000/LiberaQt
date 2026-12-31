# Running in CI

A LiberaQT suite needs four things on the machine that runs it: the `liberaqt` package, the
application, an agent that matches the application, and somewhere for the application's windows
to exist. On a laptop all four are usually there already. A CI runner has none of them until a
step provides them, and when one is missing the result is often a run that looks like it passed.

## 1. Install the package and an agent from the same release

Pin both to one release, so the client and the agent it talks to come from the same code. The
package and the release tag spell the same version differently: `0.1.0.dev10` is `v0.1.0-dev.10`.

```bash
pip install "liberaqt[yaml]==0.1.0.dev10"
liberaqt agents install "path/to/your-app" \
    --base-url https://github.com/sargis2000/LiberaQt/releases/download/v0.1.0-dev.10
```

Given the application, `agents install` reads its Qt version, compiler and architecture from the
binary, so the job does not have to know which of the published agents it needs. Without
`--base-url` the newest release is used, which is convenient on a desk and means a CI run can
change from one day to the next. To keep agents inside your network, host the archives yourself
and set `LIBERAQT_AGENT_BASE_URL` ([Command line](cli.md#agents)).

Agents install into a per-user cache. Point `LIBERAQT_CACHE` at a directory in the workspace to
make that directory cacheable between runs, and run `liberaqt agents update --check` in a job
that should notice a newer agent: it downloads nothing and exits 1 when something is behind. A
runner provisioned with agents already can use `LIBERAQT_AGENT_PATH` instead, which is searched
first and never written to ([Where agents live](../getting-started/install.md#3-where-agents-live)).

## 2. Check that the application can be driven

```bash
liberaqt doctor "path/to/your-app"
```

`doctor` exits non-zero when no installed agent matches the application, or when the agent needs a
library that the application does not bring, so as a step of its own it stops the job before a
single test runs, with the reason in the log. Without it the same problem surfaces later as a
`LaunchError` from every test. On Linux it also reports whether a display is present.

## 3. Give the windows somewhere to exist

=== "Linux"

    Runners have no display. Use a virtual X server, or Qt's offscreen platform:

    ```bash
    xvfb-run -a pytest tests/ui                   # a real X server, in memory
    pytest tests/ui --liberaqt-headless           # QT_QPA_PLATFORM=offscreen
    ```

    Prefer `xvfb-run` for an application as it is shipped to its users, which often lacks Qt's
    offscreen plugin, and for a test that depends on a real screen. [Linux](linux.md) has the
    rest of the difference. `--liberaqt-headless` (or `headless = true` in `liberaqt.toml`) sets
    `QT_QPA_PLATFORM` to `offscreen` unless the environment already sets it.

    Either way Qt loads libraries that a container or a minimal image lacks. On an Ubuntu 24.04
    with nothing else installed, these were enough for Qt 5.15 and for Qt 6.5 to 6.13:

    ```bash
    sudo apt-get install -y libegl1 libgl1 libxkbcommon0 libfontconfig1 libglib2.0-0 \
        libdbus-1-3 libgssapi-krb5-2
    # and for xvfb-run
    sudo apt-get install -y xvfb xauth libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 \
        libxcb-shape0 libxcb-xinerama0 libxkbcommon-x11-0
    ```

=== "Windows"

    There is no headless mode: `--liberaqt-headless` is refused on Windows. The tests need a
    desktop session. GitHub's hosted Windows runners have one. A self-hosted runner installed
    as a Windows service usually does not, so run it in a logged-in session instead (a VM with
    automatic logon, or the runner started from that user's login).

What has been measured: every agent this project publishes is launched in its own CI into Qt
Assistant, offscreen on Linux and on a hosted Windows runner. It must attach under the right
plugin key, resolve selectors, click a menu open and type into a field there. That is a smoke
test, and your application is not Assistant: run a few of your own interaction tests on the runner
before you trust a green job.

## 4. Make a missing application fail, not skip

The `app`, `app_session` and `win` fixtures **skip** a test when no application is configured
(no `--liberaqt-exe`, no `executable` in `liberaqt.toml`, no `LIBERAQT_EXE`). On a desk that is
what you want. In CI a whole suite of skips exits 0 and reads as a pass. Two habits prevent it:

- Pass the application explicitly, `--liberaqt-exe=path/to/your-app`, with the `=`
  ([Running under pytest](pytest.md#command-line-options) explains why it must be joined).
- Add `-rs`, so every skip and its reason is printed in the job log.

A typo in `liberaqt.toml` is reported as a warning, not silently ignored, so read the warnings
summary of a run that skipped more than you expected.

## 5. Keep the evidence

When a test fails, the plugin writes a screenshot and the last protocol messages to
`liberaqt-trace/` under the pytest rootdir ([Failure diagnostics](pytest.md#failure-diagnostics)).
Upload that folder as an artifact. The authentication token is redacted from it, so it is safe
to keep. Every window is grabbed by itself, so an application that is not in the foreground still
gets its pictures; a window that cannot be grabbed (a Qt Quick window, for one, when the agent
was built without Qt Quick or is 0.1.0-dev.6 or older) is named in a
`liberaqt: no screenshot of window N ...` warning, and the protocol log is still there.

CI machines are slower than desks. Raise the action timeout from the command line, which wins
over a checked-in `liberaqt.toml`: `--liberaqt-timeout 15`.

## 6. Catch a vendor upgrade early

When the application comes from someone else, its next version can rename the objects your
selectors rely on. An [object map](object-maps.md) can be checked against the live application
without running a test:

```bash
liberaqt inspect "path/to/your-app" --validate objects.yaml
```

It exits non-zero when an entry is missing or ambiguous, so a job that runs it after installing
a new build of the application fails with a list of what moved.

## A complete GitHub Actions job

```yaml title=".github/workflows/ui-tests.yml"
name: UI tests
on: [push]

jobs:
  ui:
    strategy:
      fail-fast: false
      matrix:
        os: [ubuntu-22.04, windows-2022]
    runs-on: ${{ matrix.os }}
    env:
      LIBERAQT_CACHE: ${{ github.workspace }}/.liberaqt-cache
      APP: ${{ matrix.os == 'windows-2022' && 'build/app/myapp.exe' || 'build/app/myapp' }}
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      # Build or download your application here, so that $APP exists. An artifact loses its
      # permission to be executed: on Linux, chmod +x "$APP" after downloading one.

      - name: Install LiberaQT and the agent the application needs
        shell: bash
        run: |
          pip install "liberaqt[yaml]==0.1.0.dev10"
          liberaqt agents install "$APP" \
            --base-url https://github.com/sargis2000/LiberaQt/releases/download/v0.1.0-dev.10
          liberaqt doctor "$APP"

      - name: Libraries Qt's offscreen platform loads
        if: runner.os == 'Linux'
        run: |
          sudo apt-get update -q
          sudo apt-get install -y -q libegl1 libgl1 libxkbcommon0 libfontconfig1 libglib2.0-0 \
            libdbus-1-3 libgssapi-krb5-2

      - name: Run the UI tests
        shell: bash
        run: |
          HEADLESS=$([ "$RUNNER_OS" = Linux ] && echo --liberaqt-headless || echo --no-liberaqt-headless)
          pytest tests/ui -rs "$HEADLESS" --liberaqt-exe="$APP" --liberaqt-timeout 15

      - uses: actions/upload-artifact@v4
        if: failure()
        with:
          name: liberaqt-trace-${{ matrix.os }}
          path: liberaqt-trace/
```

The agent brings no Qt of its own: it uses the application's QtCore, QtGui and QtWidgets, and Qt
Quick only where the application has it. An application with widgets always brings all of that. A
program written purely in QML may be shipped without QtWidgets: `liberaqt doctor` and the
`LaunchError` both name the library that is missing.

!!! note "Agents from 0.1.0-dev.8 or older need more"
    They need QtNetwork as well, and those with QML support need Qt Quick, in every application.
    Qt drops an agent whose libraries are missing without an error, so an application shipped with
    only the modules it uses itself could not be driven, and nothing said why.
    `liberaqt agents update` replaces them.
