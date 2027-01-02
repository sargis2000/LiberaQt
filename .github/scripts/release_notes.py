"""Print the text of a release's GitHub page, taken from ``docs/CHANGELOG.md``.

Usage::

    python .github/scripts/release_notes.py TAG

A final version (``v0.1.0``) needs a section of its own with the day it was released, and every page
that tells a reader which version to install has to name this one, as the agent has to by itself.
Otherwise this exits 1 and says what is missing. CI asks before anything is published, because PyPI
takes a version once: what was forgotten could only be followed by another release, never corrected.

A tag with a hyphen (``v0.2.0-dev.1``, ``v0.2.0-rc.1``) is a development version, for those who
want to try what comes next. It gets what the changelog has on the coming version so far, and the
pages stay as they are.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

SITE = "https://sargis2000.github.io/LiberaQt/"
CHANGELOG = Path("docs/CHANGELOG.md")

#: Where the agent's own version is, which ``app.agent_version`` answers.
AGENT = Path("agent/CMakeLists.txt")
_AGENT_VERSION = re.compile(r"^project\(liberaqt_agent .*VERSION ([\d.]+)\)", re.MULTILINE)

#: Where a version to install is written out. A folder means every page in it.
PAGES = ("README.md", "docs", "plugins")
_PIN = re.compile(r"liberaqt(?:\[[a-z,]+\])?==([0-9][0-9A-Za-z.]*)")

#: ``## 0.1.0 (2027-01-31)``, or ``## 0.2.0 (not released yet)`` while it is being written.
_HEADING = re.compile(r"^## (\d+\.\d+\.\d+) \(([^)]+)\)$", re.MULTILINE)
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")

#: What starts something of its own in Markdown, and what nothing can be joined to.
_STARTS = re.compile(r"\s*(?:[-*+] |\d+[.)] |#{1,6} |\||>|```|$)")
_COMPLETE = re.compile(r"\s*(?:#{1,6} |\||>|```|$)")

FINAL = """
## Install it

```
pip install "liberaqt[yaml]=={version}"
liberaqt agents install path/to/your-app
```

The files below are the agents, one for each combination of Qt version, system and compiler. The
second command downloads the one your application needs, so there is nothing to pick by hand.

Documentation: {site}
"""

EARLY = """**A development version, to try what comes next.** It has to be asked for by its number:

```
pip install "liberaqt[yaml]=={version}"
liberaqt agents install path/to/your-app
```
"""


def sections(text: str) -> dict[str, tuple[str, str]]:
    """What the changelog says of each version: its day, and the text beneath its heading."""
    found = list(_HEADING.finditer(text))
    ends = [match.start() for match in found[1:]] + [len(text)]
    return {match[1]: (match[2], text[match.end():end].strip())
            for match, end in zip(found, ends, strict=True)}


def unwrap(text: str) -> str:
    """The same Markdown with every paragraph and every entry of a list on one line.

    The changelog is wrapped like every file here, and the site joins its lines. On the page of a
    release GitHub does not: a line ends there wherever it ends in the text, within a sentence too.
    """
    lines: list[str] = []
    code = False
    for line in text.splitlines():
        if code or _STARTS.match(line) or not lines or _COMPLETE.match(lines[-1]):
            lines.append(line)
        else:
            lines[-1] += f" {line.strip()}"
        if line.lstrip().startswith("```"):
            code = not code
    return "\n".join(lines)


def pins() -> dict[str, set[str]]:
    """Every version that a page tells its reader to install, with the pages that do."""
    found: dict[str, set[str]] = {}
    for start in map(Path, PAGES):
        for page in sorted(start.rglob("*.md")) if start.is_dir() else [start]:
            if page != CHANGELOG:
                for version in _PIN.findall(page.read_text(encoding="utf-8")):
                    found.setdefault(version, set()).add(page.as_posix())
    return found


def main() -> int:
    """Print the notes, or what keeps this tag from being released."""
    tag = sys.argv[1]
    match = re.fullmatch(r"v(\d+\.\d+\.\d+)(?:-([a-z]+)\.(\d+))?", tag)
    if match is None:
        print(f"{tag} is no release tag: v0.1.0, or v0.2.0-dev.1 before it", file=sys.stderr)
        return 1
    number, stage, count = match.groups()
    day, text = sections(CHANGELOG.read_text(encoding="utf-8")).get(number, ("", ""))
    if stage:
        spelled = {"dev": ".dev", "alpha": "a", "beta": "b", "rc": "rc"}[stage]
        print(unwrap(EARLY.format(version=f"{number}{spelled}{count}") + "\n" + text))
        return 0

    problems = []
    if not text:
        problems.append(f"{CHANGELOG.as_posix()} has no section '## {number} (<day>)'")
    elif not _DAY.fullmatch(day):
        problems.append(f"{CHANGELOG.as_posix()} has '{day}' for {number}, not the day of its "
                        f"release")
    # A link relative to the page works on the site, and leads nowhere on GitHub.
    problems += [f"{CHANGELOG.as_posix()}: the link to {target} works on the site only: write the "
                 f"whole address"
                 for target in re.findall(r"\]\((?!https://)([^)]+)\)", text)]
    problems += [f"{', '.join(sorted(where))}: still says to install {version}"
                 for version, where in sorted(pins().items()) if version != number]
    problems += [f"{AGENT.as_posix()}: the agent calls itself {version}"
                 for version in _AGENT_VERSION.findall(AGENT.read_text(encoding="utf-8"))
                 if version != number]
    for problem in problems:
        print(problem, file=sys.stderr)
    if not problems:
        print(unwrap(text + "\n" + FINAL.format(version=number, site=SITE)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
