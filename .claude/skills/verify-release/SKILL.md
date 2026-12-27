---
name: verify-release
description: Verify a LiberaQT release after a v* tag has been pushed - wait for the tag's CI run and the branch run of the same commit, check every agent leg and the publish job, check that the release is the latest and carries one zip per agent, then install agents from that release into a throwaway LIBERAQT_CACHE for Libero SoC and a Qt tool, confirm their revision is the tag, and run live suites against the downloaded agents rather than local builds. Use whenever the user says they pushed a tag, asks whether a release worked, or asks to check what users will download.
---

# Verifying a release

A release is what other machines get from `liberaqt agents update`, so "CI is green" is not the
end of it: the agents in the release have to be the right ones and have to work. This is the
procedure run after `v0.1.0-dev.4` and `dev.5`, as one script and a short checklist.

**Never push or tag yourself** unless the user asks; they push tags. The procedure starts when
they say they have. `agent-release` has how publishing works and what each update state means.

## 1. Wait for CI and check the release

```bash
python .claude/skills/verify-release/scripts/wait_ci.py v0.1.0-dev.N      # run_in_background
```

It polls until every workflow run for the tag's commit has finished (the tag run and the branch
run), prints each job's conclusion with its failing steps, then checks that the release exists,
is the latest, and carries one zip per `Agent ...` job of the tag run. Exit 0 and `VERIFIED` mean
all of that holds. The branch run's publish and docs jobs are always `skipped`; only the tag run
publishes. Its docs job starts the separate `Docs` workflow, which the script also waits for when
the tag is at the head of `main`. Then check that the site moved to this release (a count above 0;
`docs/guide/ci.md` pins the tag, so 0 can also mean nobody updated the pins):

```bash
curl -s https://sargis2000.github.io/LiberaQt/guide/ci/ | grep -c "v0.1.0-dev.N"
```

CI takes about 20 minutes; let the script tell you when it is done rather than polling yourself.

When a leg fails, read its log before anything else: `gh run view <id> --log-failed`, or the job's
page. A new compile error on MSVC or Linux is common, since this machine builds only some ABIs
(`add-agent-command` lists the MSVC traps that have bitten).

## 2. Install from the release into a clean cache

Use a throwaway cache, so neither the user's agents nor a local build can answer for the release:

```bash
CACHE="<scratchpad>/release-cache-v0.1.0-dev.N"
LIBERO=$(ls -d C:/Microchip/Libero_SoC_*/Libero_SoC/Designer/bin/libero.exe | tail -1)
env -u LIBERAQT_AGENT_PATH LIBERAQT_CACHE="$CACHE" liberaqt agents install "$LIBERO"
env -u LIBERAQT_AGENT_PATH LIBERAQT_CACHE="$CACHE" liberaqt agents install C:/Qt/6.7.3/mingw_64/bin/linguist.exe
env -u LIBERAQT_AGENT_PATH LIBERAQT_CACHE="$CACHE" liberaqt agents list
```

`agents install <exe>` reads the tag from the binary, which is itself under test here: Libero must
get `qt5.15-windows-x86-msvc2019`, Linguist `qt6.7-windows-x86_64-mingw`. In `agents list`, each
**REVISION must be the tag** (not `-dirty`, not an older tag) and each ORIGIN the release URL.
`LIBERAQT_AGENT_PATH` is unset because it shadows the cache.

## 3. Run live suites against the downloaded agents

```bash
env -u LIBERAQT_AGENT_PATH LIBERAQT_CACHE="$CACHE" python -m pytest tests/e2e/qt/test_help_live.py --liberaqt-qt-bin "C:/Qt/6.7.3/mingw_64/bin" -q
env -u LIBERAQT_AGENT_PATH LIBERAQT_CACHE="$CACHE" python -m pytest tests/e2e/libero/test_libero_selectors.py -q
```

Pick modules that exercise what the release changed (the commit messages since the last tag say
what that is), plus one Libero module, since its ABI is the one CI only builds and never runs. A
read-only module keeps it to minutes; the Libero one prompts (`libero-testing`).

## 4. Report

One line per step: CI (runs and jobs, any failure verbatim), the release (latest, zip count), the
installed tags and revisions, and the test results with counts. Say plainly which steps were not
run. Leave the scratch cache in place; tell the user its path if they may want it.
