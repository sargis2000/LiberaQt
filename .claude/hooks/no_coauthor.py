"""PreToolUse hook: refuse a `git commit` whose message carries a Co-Authored-By trailer.

Commits in this repository carry no Co-Authored-By trailer (CLAUDE.md, Coding style). The rule
used to hold only as long as a session noticed that its own harness asked for the trailer. This
makes it mechanical: the commit is refused with the reason, and Claude retries without it.

Reads the hook's JSON on stdin. Looks at the command text (which holds `-m` messages and
heredocs) and at any message file given with `-F` / `--file`. Anything else passes untouched.
"""

from __future__ import annotations

import json
import re
import shlex
import sys
from pathlib import Path

COMMIT = re.compile(r"\bgit\b(?:\s+-[cC]\s+\S+)*[^\n;&|]*?\bcommit\b")
TRAILER = re.compile(r"co-authored-by\s*:", re.IGNORECASE)


def _message_files(command: str, cwd: str) -> list[Path]:
    try:
        words = shlex.split(command, posix=True)
    except ValueError:
        return []
    files = []
    for i, word in enumerate(words):
        if word in ("-F", "--file") and i + 1 < len(words):
            files.append(words[i + 1])
        elif word.startswith("--file="):
            files.append(word.split("=", 1)[1])
        elif word.startswith("-F") and len(word) > 2:
            files.append(word[2:])
    return [p if p.is_absolute() else Path(cwd) / p for p in map(Path, files) if str(p) != "-"]


def main() -> int:
    """Deny the call when it commits a message with the trailer; otherwise say nothing."""
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    command = str((payload.get("tool_input") or {}).get("command") or "")
    if not COMMIT.search(command):
        return 0
    texts = [command]
    for path in _message_files(command, payload.get("cwd") or "."):
        try:
            texts.append(path.read_text("utf-8", errors="replace"))
        except OSError:
            pass
    if not any(TRAILER.search(text) for text in texts):
        return 0
    json.dump({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": (
            "Commits in this repository carry no Co-Authored-By trailer (CLAUDE.md, Coding "
            "style). Remove the Co-Authored-By line from the message and commit again."
        ),
    }}, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
