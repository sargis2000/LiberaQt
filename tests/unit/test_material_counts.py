"""Numbers that CLAUDE.md, the skills and the agents quote, checked against what they count.

A session plans from these: how many live tests a command collects, how many commands the client
names and the agent registers. Each was right when written, and nothing noticed when it drifted --
the QA agent said the agent registered 39 commands long after it registered 43, and the live-suite
counts were corrected by hand after every round. A stale number now fails CI instead.

Nothing here needs Qt or an agent: the command table is read from ``dispatcher.cpp``'s source,
and the live suites are only *collected*, which runs none of them.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from liberaqt.protocol import Cmd

ROOT = Path(__file__).resolve().parents[2]
CLAUDE_MD = ROOT / "CLAUDE.md"
MATERIAL = sorted([CLAUDE_MD, *(ROOT / ".claude").rglob("*.md"), *(ROOT / "plugins").rglob("*.md")])

WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
         "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}

#: Every phrasing the material uses for "the commands the client names and no agent registers".
UNREGISTERED = re.compile(
    r"\b(\w+) (?:unregistered commands|commands no agent registers"
    r"|that protocol\.Cmd names and no agent registers)",
    re.IGNORECASE,
)


def _number(word: str) -> int:
    return int(word) if word.isdigit() else WORDS[word.lower()]


def _client_commands() -> set[str]:
    return {v for k, v in vars(Cmd).items() if k.isupper() and isinstance(v, str)}


def _registered_commands() -> set[str]:
    source = (ROOT / "agent" / "src" / "dispatcher.cpp").read_text("utf-8")
    return set(re.findall(r'register(?:Async|Input)?Command\(\s*QStringLiteral\("([^"]+)"\)',
                          source))


def test_the_agent_registers_only_commands_the_client_names():
    assert _registered_commands() <= _client_commands()


def test_claude_md_states_both_command_counts():
    text = CLAUDE_MD.read_text("utf-8")
    named = re.search(r"`protocol\.Cmd` lists \*\*(\d+)\*\* commands", text)
    registered = re.search(r"`agent/src/dispatcher\.cpp` registers \*\*(\d+)\*\*", text)
    assert named and registered, "CLAUDE.md no longer states the two counts this test checks"
    assert int(named.group(1)) == len(_client_commands())
    assert int(registered.group(1)) == len(_registered_commands())


def test_every_count_of_unregistered_commands_is_right():
    missing = len(_client_commands() - _registered_commands())
    found = []
    for path in MATERIAL:
        for match in UNREGISTERED.finditer(path.read_text("utf-8")):
            if match.group(1).lower() in WORDS or match.group(1).isdigit():
                found.append((path.relative_to(ROOT).as_posix(), _number(match.group(1))))
    assert found, "no file states how many commands are unregistered; update this test's pattern"
    wrong = [(where, said) for where, said in found if said != missing]
    assert not wrong, f"{missing} commands are unregistered, but these say otherwise: {wrong}"


def test_add_agent_command_lists_exactly_the_unregistered_commands():
    text = (ROOT / ".claude" / "skills" / "add-agent-command" / "SKILL.md").read_text("utf-8")
    listed = re.search(r"no agent registers \(([^)]*)\)", text)
    assert listed, "add-agent-command's description no longer lists the unregistered commands"
    names = {n.strip() for n in listed.group(1).split(",")}
    assert names == _client_commands() - _registered_commands()


def _live_counts() -> list[tuple[str, str | None, int]]:
    """``(path, marker expression, count)`` for every count CLAUDE.md's Commands section gives."""
    text = CLAUDE_MD.read_text("utf-8")
    rows = [(path, expr or None, int(count)) for path, expr, count in re.findall(
        r'^pytest (tests/e2e\S*)(?: -m "([^"]+)")?\s+#\s*(\d+)\b', text, re.MULTILINE)]
    everything = re.search(r"collects and deselects all (\d+)", text)
    if everything:
        rows.append(("tests/e2e", None, int(everything.group(1))))
    return rows


def test_claude_md_gives_live_counts():
    assert len(_live_counts()) >= 5, "CLAUDE.md's live-suite counts moved; update this test"


def test_every_live_count_matches_collection():
    rows = _live_counts()
    runs = {}
    for path, expr, _ in rows:
        if (path, expr) in runs:
            continue
        command = [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider",
                   path, *(["-m", expr] if expr else [])]
        runs[(path, expr)] = subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE,
                                              stderr=subprocess.STDOUT, text=True)
    collected = {}
    for key, process in runs.items():
        output, _ = process.communicate(timeout=120)
        match = re.search(r"(\d+)(?:/\d+)? tests? collected", output)
        if match is None:
            pytest.fail(f"could not collect {key}:\n{output[-2000:]}")
        collected[key] = int(match.group(1))
    wrong = [f"pytest {path}{f' -m {expr!r}' if expr else ''}: CLAUDE.md says {said}, "
             f"collection finds {collected[(path, expr)]}"
             for path, expr, said in rows if collected[(path, expr)] != said]
    assert not wrong, "\n".join(wrong)
