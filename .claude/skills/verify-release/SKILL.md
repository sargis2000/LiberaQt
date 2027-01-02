---
name: verify-release
description: Verify a LiberaQT release after a v* tag has been pushed - wait for the tag's CI run and the branch run of the same commit, check every agent leg and the publish job, check that the release carries one zip per agent, that a final version is the latest and a development version is a pre-release, and that PyPI has the package, then install the client from PyPI into a clean environment and agents from that release into a throwaway LIBERAQT_CACHE for Libero SoC and a Qt tool, confirm their revision is the tag, and run live suites against the downloaded client and agents rather than local builds. Use whenever the user says they pushed a tag, asks whether a release worked, or asks to check what users will download.
---

# Verifying a release

A release is what other machines get from `pip install liberaqt` and `liberaqt agents update`, so
"CI is green" is not the end of it: the package and the agents have to be the right ones and have
to work. This is the procedure run after every tag, as one script and a short checklist. Below,
`TAG` is the tag (`v0.1.0`, `v0.2.0-dev.1`) and `VERSION` how PyPI spells it (`0.1.0`, `0.2.0.dev1`).

**Never push or tag yourself** unless the user asks; they push tags. The procedure starts when
they say they have. `agent-release` has how publishing works and what each update state means.

## 1. Wait for CI and check the release

```bash
python .claude/skills/verify-release/scripts/wait_ci.py TAG      # run_in_background
```

It polls until every workflow run for the tag's commit has finished (the tag run, the branch run,
and the `Release` run that the tag run starts), prints each job's conclusion with its failing
steps, then checks that the release exists, has a text and carries one zip per `Agent ...` job of
the tag run, and that PyPI has the wheel and the source archive of that version. A final version
must also be GitHub's latest release; a tag with a hyphen must be marked as a pre-release, leave
"latest" alone and start no update of the site (`agent-release` has the two kinds). Exit 0 and
`VERIFIED` mean all of that holds. The branch run's publish, pypi and docs jobs are always
`skipped`; only the tag run publishes. For a final version its docs job starts the separate `Docs`
workflow, which the script also waits for when the tag is at the head of `main`. Then check that the
site moved to this release (a count above 0, since `docs/guide/ci.md` pins the version):

```bash
curl -s https://sargis2000.github.io/LiberaQt/guide/ci/ | grep -c "liberaqt\[yaml\]==VERSION"
```

CI takes about 20 minutes; let the script tell you when it is done rather than polling yourself.

When a leg fails, read its log before anything else: `gh run view <id> --log-failed`, or the job's
page. A new compile error on MSVC or Linux is common, since this machine builds only some ABIs
(`add-agent-command` lists the MSVC traps that have bitten).

When only the `Release` run failed, the agents are out and the package is not. Read its log: a
step before the upload names the problem, and `invalid-publisher` or `invalid-pending-publisher`
means the publisher's settings on PyPI do not match (`agent-release`, "The package on PyPI"). Then
start `release.yml` again on the tag. Nothing has to be tagged again.

## 2. Install from the release into a clean environment and cache

Use an environment and a cache of their own, so that neither this checkout, the user's agents nor a
local build can answer for the release. For a final version leave `==VERSION` out, as users do, and
see that pip picks this one:

```bash
PYPI="<scratchpad>/pypi-TAG"; CACHE="<scratchpad>/release-cache-TAG"
python -m venv "$PYPI" && "$PYPI/Scripts/python" -m pip install "liberaqt[yaml]==VERSION" pytest
LIBERO=$(ls -d C:/Microchip/Libero_SoC_*/Libero_SoC/Designer/bin/libero.exe | tail -1)
release() { env -u LIBERAQT_AGENT_PATH LIBERAQT_CACHE="$CACHE" "$PYPI/Scripts/$@"; }
release liberaqt --version
release liberaqt agents install "$LIBERO"
release liberaqt agents install C:/Qt/6.7.3/mingw_64/bin/linguist.exe
release liberaqt agents list
```

`agents install <exe>` reads the tag from the binary, which is itself under test here: Libero must
get `qt5.15-windows-x86-msvc2019`, Linguist `qt6.7-windows-x86_64-mingw`. In `agents list`, each
**REVISION must be the tag** (not `-dirty`, not an older tag) and each ORIGIN this release's own
address, `releases/download/TAG`, since a client downloads the agents it was released with.
`LIBERAQT_AGENT_PATH` is unset because it shadows the cache.

## 3. Run live suites against the downloaded client and agents

In the same shell. The environment's Python imports the package from PyPI, not this checkout's
`src/`, so run it from a checkout of the tag:

```bash
release python -m pytest tests/e2e/qt/test_help_live.py --liberaqt-qt-bin "C:/Qt/6.7.3/mingw_64/bin" -q
release python -m pytest tests/e2e/libero/test_libero_selectors.py -q
```

Runs for several Qt versions may go side by side, once each version's Assistant has been started by
itself: several first starts at once fight over its help collection (`pytest-internals`).

Pick modules that exercise what the release changed (the commit messages since the last tag say
what that is), plus one Libero module, since its ABI is the one CI only builds and never runs. A
read-only module keeps it to minutes; the Libero one prompts (`libero-testing`).

## 4. Report

One line per step: CI (runs and jobs, any failure verbatim), the release (latest or pre-release, zip
count), the package on PyPI, the installed tags and revisions, and the test results with counts. Say plainly
which steps were not run. Leave the scratch cache in place; tell the user its path if they may want it.
