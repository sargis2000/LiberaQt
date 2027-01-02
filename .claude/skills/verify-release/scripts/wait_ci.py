"""Wait for every CI run of a release tag's commit, then check what the release published.

Usage::

    python .claude/skills/verify-release/scripts/wait_ci.py v0.1.0

Polls GitHub's API (unauthenticated unless GITHUB_TOKEN or GH_TOKEN is set; the token is only
ever sent, never printed) until every workflow run for the tag's commit has finished -- the tag's
own run, the branch run of the same commit, and the upload to PyPI that the tag's run starts -- then
prints each job's conclusion and the steps that failed. Then it checks what came out: that the
GitHub release exists, has a text and carries one zip per agent job of the tag run, and that PyPI
has the wheel and the source archive of the same version.

A final version (``v0.1.0``) must also be the latest release, and start the documentation site's
update. A development version (``v0.2.0-dev.1``, ``v0.2.0-rc.1``) must be marked as a pre-release,
and leave the latest release and the site alone.

Exit status 0 means all of that holds; 1 means something did not, and the output says what.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

from packaging.version import Version

API = "https://api.github.com"
PYPI = "https://pypi.org/pypi/liberaqt"


def get(path: str):
    """GET an API path as JSON; None for a 404 or 422, waiting out a rate limit."""
    request = urllib.request.Request(API + path, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "liberaqt-verify-release",
    })
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    while True:
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if error.code in (404, 422):        # 422: a ref that names no commit
                return None
            if error.code == 403 and error.headers.get("X-RateLimit-Remaining") == "0":
                reset = int(error.headers.get("X-RateLimit-Reset", time.time() + 60))
                wait = max(5, reset - int(time.time()) + 5)
                print(f"rate-limited by the GitHub API; waiting {wait}s", flush=True)
                time.sleep(wait)
                continue
            raise


def on_pypi(version: Version, patience: int) -> list[str]:
    """The files PyPI has for a version, waiting up to ``patience`` seconds for the first of them.

    An upload that has succeeded can take a few minutes to be served.
    """
    deadline = time.time() + patience
    while True:
        try:
            with urllib.request.urlopen(f"{PYPI}/{version}/json", timeout=30) as response:
                return sorted(entry["filename"] for entry in json.load(response)["urls"])
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
        if time.time() > deadline:
            return []
        time.sleep(20)


def main() -> int:
    """Wait, report, and return the exit status."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("tag", help="the release tag, e.g. v0.1.0 or v0.2.0-dev.1")
    parser.add_argument("--repo", default="sargis2000/LiberaQt")
    parser.add_argument("--interval", type=int, default=60, help="seconds between polls")
    parser.add_argument("--timeout", type=int, default=5400, help="give up after this many s")
    args = parser.parse_args()
    repo, tag = args.repo, args.tag
    final = "-" not in tag

    commit = get(f"/repos/{repo}/commits/{tag}")
    if commit is None:
        print(f"{tag}: no such tag on {repo} -- has it been pushed?")
        return 1
    sha = commit["sha"]
    print(f"{tag} is {sha[:7]}", flush=True)

    deadline = time.time() + args.timeout
    quiet_polls = 0
    while True:
        runs = {}
        for run in get(f"/repos/{repo}/actions/runs?head_sha={sha}&per_page=30")["workflow_runs"]:
            # Newest first, so an upload repeated by hand replaces the one that failed.
            runs.setdefault((run["name"], run["head_branch"]), run)
        runs = list(runs.values())
        tag_runs = {r["name"]: r for r in runs if r["head_branch"] == tag}
        pending = [r for r in runs if r["status"] != "completed"]
        if tag_runs and not pending:
            # A green run starts the upload in its last seconds, so give that run time to appear.
            ci = tag_runs.get("CI")
            if "Release" in tag_runs or not ci or ci["conclusion"] != "success" or quiet_polls > 2:
                break
            quiet_polls += 1
        if time.time() > deadline:
            print(f"gave up after {args.timeout}s: {len(pending)} run(s) still going, "
                  f"{len(tag_runs)} for the tag")
            return 1
        time.sleep(args.interval)

    problems = []
    agent_jobs = 0
    for run in runs:
        print(f"\nrun {run['id']} {run['head_branch']}: {run['conclusion']}")
        jobs = get(f"/repos/{repo}/actions/runs/{run['id']}/jobs?per_page=50")["jobs"]
        for job in sorted(jobs, key=lambda j: j["name"]):
            failed = [s["name"] for s in job.get("steps") or [] if s["conclusion"] == "failure"]
            print(f"  {job['conclusion'] or job['status']:<10} {job['name']}"
                  + (f"   failed: {failed}" if failed else ""))
            if run["head_branch"] == tag and job["name"].startswith("Agent "):
                agent_jobs += 1
            if run["head_branch"] == tag and job["name"].startswith("Publish") \
                    and job["conclusion"] != "success":
                problems.append(f"the publish job ended {job['conclusion']}")
            site = "success" if final else "skipped"
            if run["head_branch"] == tag and job["name"].startswith("Start the documentation") \
                    and job["conclusion"] != site:
                problems.append(f"the documentation job ended {job['conclusion']}, not {site}")
        if run["conclusion"] != "success":
            problems.append(f"run {run['id']} ({run['head_branch']}) ended {run['conclusion']}")

    release = get(f"/repos/{repo}/releases/tags/{tag}")
    if release is None:
        problems.append(f"there is no release for {tag}")
    else:
        zips = sorted(a["name"] for a in release["assets"] if a["name"].endswith(".zip"))
        print(f"\nrelease {tag}: {len(zips)} zips, published {release['published_at']}")
        if len(zips) != agent_jobs:
            problems.append(f"{len(zips)} zips for {agent_jobs} agent jobs")
        if not (release["body"] or "").strip():
            problems.append("the release's page has no text")
        if release["prerelease"] == final:
            problems.append(f"the release is {'' if final else 'not '}marked as a pre-release")
        latest = get(f"/repos/{repo}/releases/latest")
        latest_tag = latest["tag_name"] if latest else None
        print(f"latest release: {latest_tag}")
        if final and latest_tag != tag:
            problems.append(f"the latest release is {latest_tag}, not {tag}")
        if not final and latest_tag == tag:
            problems.append("a development version became the latest release")

    version = Version(tag)
    upload = tag_runs.get("Release")
    if upload is None:
        problems.append("no Release run was started, so nothing was uploaded to PyPI")
    uploaded = upload is not None and upload["conclusion"] == "success"
    files = on_pypi(version, patience=300 if uploaded else 0)
    print(f"PyPI: liberaqt {version}: {', '.join(files) or 'not there'}")
    if len(files) != 2:
        problems.append(f"PyPI has {len(files)} of the 2 files of liberaqt {version}")

    if problems:
        print("\nNOT VERIFIED:\n  " + "\n  ".join(problems))
        return 1
    kind = "is the latest" if final else "is a pre-release"
    print(f"\nVERIFIED: every run green, {agent_jobs} agents published, {tag} {kind}, "
          f"liberaqt {version} is on PyPI")
    return 0


if __name__ == "__main__":
    sys.exit(main())
