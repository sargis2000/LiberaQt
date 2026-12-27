"""Check what is in the wheel and the source archive in ``dist/`` before anything publishes them.

Usage::

    python .github/scripts/check_dist.py [TAG]

PyPI accepts a version once and never again, so a package that is wrong there cannot be corrected,
only followed by another release. ``twine check`` reads the metadata; this reads the contents, and
each check is something that would otherwise go wrong in silence:

* every tracked file of the package and of the documentation is in both archives. ``liberaqt docs``
  serves the copy in the wheel, and degrades to an error message without it;
* the source archive holds nothing but what builds the wheel and the agent;
* with a TAG, the version is that tag's (``v0.1.0-dev.8`` is ``0.1.0.dev8``).

Run it from the root of a checkout. Exits 1 and says what is wrong, if anything is.
"""

from __future__ import annotations

import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

from packaging.utils import parse_sdist_filename, parse_wheel_filename
from packaging.version import Version

#: Where ``pyproject.toml`` puts each tracked path in the wheel. The agent is a separate download.
WHEEL_PATHS = {"src/liberaqt/": "liberaqt/", "docs/": "liberaqt/_docs/docs/",
               "mkdocs.yml": "liberaqt/_docs/mkdocs.yml"}

#: Everything the source archive may have at its top level.
SDIST_ENTRIES = {"src", "agent", "docs", "mkdocs.yml", "pyproject.toml", "README.md", "LICENSE",
                 "NOTICE", "PKG-INFO", ".gitignore"}


def tracked(*paths: str) -> list[str]:
    """The files git tracks beneath some paths, with forward slashes."""
    listed = subprocess.run(["git", "ls-files", "-z", "--", *paths], check=True,
                            capture_output=True, encoding="utf-8").stdout
    return [name for name in listed.split("\0") if name]


def main() -> int:
    """Check both archives, and return the exit status."""
    wheels = sorted(Path("dist").glob("*.whl"))
    sdists = sorted(Path("dist").glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        print(f"expected one wheel and one source archive in dist/, found "
              f"{[p.name for p in [*wheels, *sdists]]}")
        return 1
    problems = []

    versions = {parse_wheel_filename(wheels[0].name)[1], parse_sdist_filename(sdists[0].name)[1]}
    wanted = Version(sys.argv[1]) if len(sys.argv) > 1 else min(versions)
    if versions != {wanted}:
        problems.append(f"built {sorted(map(str, versions))}, wanted {wanted}")

    in_wheel = set(zipfile.ZipFile(wheels[0]).namelist())
    for name in tracked(*WHEEL_PATHS):
        prefix = next(p for p in WHEEL_PATHS if name.startswith(p))
        if name.replace(prefix, WHEEL_PATHS[prefix], 1) not in in_wheel:
            problems.append(f"{wheels[0].name} lacks {name}")

    with tarfile.open(sdists[0]) as archive:
        # Each name begins with the archive's own folder, liberaqt-<version>/.
        in_sdist = {name.partition("/")[2] for name in archive.getnames()} - {""}
    for name in tracked("src/liberaqt", "agent", "docs", "mkdocs.yml"):
        if name not in in_sdist:
            problems.append(f"{sdists[0].name} lacks {name}")
    unexpected = {name.partition("/")[0] for name in in_sdist} - SDIST_ENTRIES
    if unexpected:
        problems.append(f"{sdists[0].name} also holds {sorted(unexpected)}")

    for problem in problems:
        print(problem)
    if not problems:
        print(f"{wheels[0].name}: {len(in_wheel)} files\n{sdists[0].name}: {len(in_sdist)} files")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
