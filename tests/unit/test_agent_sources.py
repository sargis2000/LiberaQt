# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Sargis Khachatryan
"""Rules for the agent's C++ that a compiler accepts breaking and a live test cannot notice."""

import re
from pathlib import Path

SOURCES = Path(__file__).resolve().parents[2] / "agent" / "src"


def test_nothing_in_the_agent_is_timed_by_the_calendar():
    """The date and time are no stopwatch, least of all on Windows.

    There they move in steps of up to 15.6 ms, unless some running program has asked for finer
    ones, as browsers do and as nothing does on many a build machine. The wait for idle took each
    step for 15 ms of work, so there it could never end. They can also be set, forwards and back.
    """
    calendar = re.compile(r"QDateTime::current|QTime::current|std::time\(|system_clock")
    users = [path.name for path in sorted(SOURCES.glob("*.*")) if calendar.search(
        path.read_text("utf-8"))]
    assert not users, f"measure with QElapsedTimer in {', '.join(users)}"
